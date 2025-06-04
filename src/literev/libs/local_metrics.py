import csv
import json
import logging
import os
import random
import time
import tracemalloc
from typing import Any, Dict, List, Optional

import psutil
import requests
import tiktoken
from django.conf import settings

from ragas import evaluate as ragas_evaluate
from ragas.metrics import (
    faithfulness,
    answer_relevancy,
    context_precision,
)
from ragas.dataset_schema import SingleTurnSample
from datasets import Dataset

from literev.models import Cluster, Document
from literev.libs.nlp import(
    build_prompt as external_build_prompt,
    retrieve_context,
    call_model as call_llm_api,
)

logger = logging.getLogger(__name__)

MODEL_SPECS = getattr(settings, "LLM_MODEL_SPECS", {
    "mistral-small3.1:24b": {"context_size": 128000, "encoding": "cl100k_base"},
    "llama3.3:latest": {"context_size": 128000, "encoding": "cl100k_base"},
    "qwen2.5:32b": {"context_size": 128000, "encoding": "cl100k_base"},
    "phi3:latest": {"context_size": 128000, "encoding": "cl100k_base"},
})
DEFAULT_MAX_RESPONSE_TOKENS = getattr(settings, "LLM_DEFAULT_MAX_RESPONSE_TOKENS", 250)
RANDOM_K_WORDS_FOR_PROMPT = getattr(settings, "LLM_RANDOM_K_WORDS_FOR_PROMPT", 27)
PROMPT_SAFETY_MARGIN = getattr(settings, "LLM_PROMPT_SAFETY_MARGIN", 200)
RELEVANT_K = 10
USE_HACTAR_LLM = settings.USE_HACTAR_LLM

PROMPT_TEMPLATE_TEXT = (
    "Provide a clear and concise general description based on the following "
    "most important keywords: {keywords} from a cluster containing "
    "law cases from the canton of Geneva in Switzerland. The summary must "
    "represent all law cases collectively and not be based only on a single one. "
    "In addition to the most important keywords, use "
    "the following additional context coming from the law cases contained in this cluster:"
    "\n"
)
PROMPT_CONSTRAINTS_TEXT = (
    "Ensure the response maintains a narrative voice suitable for a general "
    "description while minimizing the use of pronouns. "
    "Avoid: unnecessary introductions and redundancies, using quotes, backticks, "
    "cluster's keywords and names of individuals, and words such as topic, case, "
    "we propose, proposing, we, this report. Summarize in exactly "
    "two sentences, ensuring no redundancy between sentences. "
    "Write the response in French."
)
DOCUMENT_CONTEXT_TEMPLATE_FORMAT = "{context}.\n"

class SummaryData:
    def __init__(self, cluster_id: int, cluster_topic: str,
            model_name: str, summary_text: str, prompt_text: str,
            prompt_strategy: str):
        
        self.cluster_id: int = cluster_id
        self.model_name: str = model_name
        self.cluster_topic: str = cluster_topic
        self.summary: str = summary_text
        self.prompt_text: str = prompt_text
        self.prompt_strategy: str = prompt_strategy
        self.length: int = len(summary_text.split())
        self.readability_score: Optional[float] = None
        self.execution_time_sec: Optional[float] = None
        self.peak_memory_mb: Optional[float] = None
        self.ragas_faithfulness: Optional[float] = None
        self.ragas_answer_relevancy: Optional[float] = None
        self.ragas_context_precision: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "model_name": self.model_name,
            "cluster_topic": self.cluster_topic,
            "prompt_strategy": self.prompt_strategy,
            "prompt_text": self.prompt_text,
            "summary": self.summary,
            "length": self.length,
            "execution_time_sec": self.execution_time_sec,
            "peak_memory_mb": self.peak_memory_mb,
            "readability_score": self.readability_score,
            "ragas_faithfulness": self.ragas_faithfulness,
            "ragas_answer_relevancy": self.ragas_answer_relevancy,
            "ragas_context_precision": self.ragas_context_precision,
        }

#-----------------HELPER_FUNCTIONS-----------------#

def measure_performance(func):
    """
    A decorator that measures the performance metrics of a function execution.
    """
    def wrapper(*args, **kwargs) -> Any:
        tracemalloc.start()
        start_time = time.perf_counter()
        result = func(*args, **kwargs)
        end_time = time.perf_counter()
        _, peak_memory = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        execution_time = round(end_time - start_time, 3)
        peak_memory_mb = round(peak_memory / (1024 * 1024), 2)

        if isinstance(result, SummaryData):
            result.execution_time_sec = execution_time
            result.peak_memory_mb = peak_memory_mb

        logger.debug(f"Function {func.__name__} executed in {execution_time}s. "
                     f"Peak memory (tracemalloc): {peak_memory_mb}MB.")
        
        return result
    
    return wrapper

def get_prompt_token_limit(model_name: str) -> int:
    spec = MODEL_SPECS.get(model_name)
    if not spec:
        logger.warning(f"No specifications for model {model_name}. Using default context size.")
        context_size = getattr(settings, "LLM_DEFAULT_CONTEXT_SIZE", 128000)
    else:
        context_size = spec["context_size"]
    return context_size - DEFAULT_MAX_RESPONSE_TOKENS - PROMPT_SAFETY_MARGIN

def get_tokenizer_for_model(model_name: str):
    model_spec = MODEL_SPECS.get(model_name, {})
    encoding_name = model_spec.get("encoding", "cl100k_base")
    try:
        return tiktoken.get_encoding(encoding_name)
    except Exception as e:
        logger.warning(f"Encoding {encoding_name} for {model_name} not found. Using cl100k_base. Error: {e}")
        return tiktoken.get_encoding("cl100k_base")

def calculate_readability_score_fr(text: str) -> Optional[float]:
    if not text or not isinstance(text, str): return 0.0
    try:
        import re
        sentences = re.split(r'[.!?]+', text); sentences = [s for s in sentences if s.strip()]
        num_sentences = len(sentences); words = text.split(); num_words = len(words)
        if num_sentences == 0 or num_words == 0: return 0.0
        def count_syllables_fr(word: str) -> int:
            word = word.lower(); syllable_groups = re.findall(r'[aeiouyàâæçéèêëîïôœùûüÿ]+', word)
            count = len(syllable_groups)
            if word.endswith('e') and len(word) > 1 and word[-2] not in 'aeiouyàâæçéèêëîïôœùûüÿ':
                 if count > 1 : count -=1
            return max(1, count)
        num_syllables = sum(count_syllables_fr(w) for w in words)
        if num_syllables == 0: return 0.0
        avg_sentence_length = num_words / num_sentences; avg_syllables_per_word = num_syllables / num_words
        readability = 207 - (1.015 * avg_sentence_length) - (73.6 * avg_syllables_per_word)
        return round(readability, 2)
    except Exception as e: logger.error(f"Readability calculation error for French text: {e}"); return None

def _calculate_average_summary_length(results_data: List) -> float:
    """
    Calculate the average length of successful summaries.
    """
    valid_lengths = [
        res.length for res in results_data 
        if (res.length is not None and 
            not res.summary.startswith("[Error:"))
    ]
    if valid_lengths:
        return round(sum(valid_lengths) / len(valid_lengths), 1)
    else:
        return 0

def _find_best_model_for_metric(
        results_data: List, 
        metric_name: str, 
        higher_is_better: bool
    ) -> Dict[str, Any]:
    """
    Find the best performing model for a specific metric.
    """

    # Filter out results without the metric
    valid_results = [
        res for res in results_data 
        if getattr(res, metric_name, None) is not None
    ]
    if not valid_results:
        return {"model": None, "score": None}
    
    # Filter out error results
    valid_results = [
        r for r in valid_results 
        if not (isinstance(r.summary, str) and r.summary.startswith("[Error:"))
    ]
    
    if not valid_results:
        return {"model": None, "score": None}
    
    # Filter out results with None scores
    valid_results_with_scores = [
        r for r in valid_results 
        if getattr(r, metric_name) is not None
    ]
    
    if not valid_results_with_scores:
        return {"model": None, "score": None}
    
    # Find the best result
    if higher_is_better:
        chosen_result = max(
            valid_results_with_scores, 
            key=lambda r: getattr(r, metric_name)
        )
    else:
        chosen_result = min(
            valid_results_with_scores, 
            key=lambda r: getattr(r, metric_name)
        )
    
    return {
        "model": chosen_result.model_name,
        "prompt_strategy": chosen_result.prompt_strategy,
        "score": getattr(chosen_result, metric_name)
    }

def _create_performance_summary(cluster_id: int, detailed_results_data: List) -> Dict[str, Any]:
    """
    Create a performance summary from detailed results data.
    """
    performance_summary = {
        "cluster_id": cluster_id,
        "models_compared_count": len(detailed_results_data),
        "best_by_metric": {}
    }
    
    metrics_to_evaluate = [
        ("readability_score", True),
        ("ragas_faithfulness", True), 
        ("ragas_answer_relevancy", True),
        ("execution_time_sec", False),
        ("peak_memory_mb", False),
    ]
    
    # Find best model for each metric
    for metric_name, higher_is_better in metrics_to_evaluate:
        best_model_info = _find_best_model_for_metric(
            detailed_results_data, metric_name, higher_is_better
        )
        performance_summary["best_by_metric"][metric_name] = best_model_info
    
    # Calculate average summary length
    performance_summary["average_length"] = _calculate_average_summary_length(
        detailed_results_data
    )
    
    return performance_summary

def build_prompt_for_cluster_summary_internal(
        cluster: Cluster, model_name: str, enc) -> tuple[str, List[str]]:
    """
    Internal prompt builder. Returns the full prompt string
    This approach is similar to the previous prompt in nlp.py
    """
    prompt_token_limit = get_prompt_token_limit(model_name)
    keywords_for_prompt = cluster.topic if cluster.topic else "sujets variés"
    prompt_start_text = PROMPT_TEMPLATE_TEXT.format(keywords=keywords_for_prompt)

    contexts_formatted_for_prompt_list = []
    current_tokens_count = len(enc.encode(prompt_start_text + "\n" + PROMPT_CONSTRAINTS_TEXT))
    documents_in_cluster = Document.objects.filter(clusterelement__cluster=cluster)

    if not documents_in_cluster.exists():
        logger.warning(f"No documents for Cluster ID: {cluster.id} (internal prompt). Prompt based on keywords only.")
        full_prompt_str = prompt_start_text + "\n" + PROMPT_CONSTRAINTS_TEXT
        return full_prompt_str

    for doc in documents_in_cluster:
        if not doc.preprocessed_document:
            continue
        abstract_words = doc.preprocessed_document.split()
        num_words = len(abstract_words)
        if num_words == 0:
            continue
        if num_words > RANDOM_K_WORDS_FOR_PROMPT:
            start_index = random.randrange(num_words - RANDOM_K_WORDS_FOR_PROMPT + 1)
            selected_segment = " ".join(abstract_words[start_index : start_index + RANDOM_K_WORDS_FOR_PROMPT])
        else:
            selected_segment = " ".join(abstract_words)
        
        context_formatted_for_prompt = DOCUMENT_CONTEXT_TEMPLATE_FORMAT.format(context=selected_segment)
        context_tokens = len(enc.encode(context_formatted_for_prompt))
        if context_tokens + current_tokens_count > prompt_token_limit:
            break

    full_prompt_str = prompt_start_text + "".join(contexts_formatted_for_prompt_list) + "\n" + PROMPT_CONSTRAINTS_TEXT
    final_token_count = len(enc.encode(full_prompt_str))
    logger.info(f"Internal prompt for cluster {cluster.id} (model: {model_name}): {final_token_count} tokens.")

    if final_token_count > prompt_token_limit + PROMPT_SAFETY_MARGIN:
         logger.error(f"TOKEN LIMIT EXCEEDED (INTERNAL PROMPT) for cluster {cluster.id}, model {model_name}. Tokens: {final_token_count}")

    return full_prompt_str

def calculate_ragas_eval_metrics(
        question_prompt: str, summary_text: str, contexts_list: List[str]
        ) -> Dict[str, Optional[float]]:
    """
    Uses Ragas metrics given the prompt, contexts and generated summary.
    
    References:
    https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/
    """
    
    scores = {"faithfulness": None, "answer_relevancy": None, "context_precision": None}
    if not summary_text or not question_prompt:
        logger.warning("RAGAS Metrics: summary_text or question_prompt is empty." \
                    " Returning None for all scores.")
        return scores
 
    dataset_contexts = [contexts_list if contexts_list else [""]]
    try:
        reference = " ".join(contexts_list) if contexts_list else ""
        
        dataset_dict = {
            "question": [question_prompt],
            "answer": [summary_text],
            "contexts": dataset_contexts,
            "reference": [reference]
        }
        dataset = Dataset.from_dict(dataset_dict)
        metrics_to_run = [faithfulness, answer_relevancy, context_precision]
        results = ragas_evaluate(dataset, metrics=metrics_to_run)

        logger.info(f"RAGAS evaluation results: {results}")

        scores["faithfulness"] = round(results["faithfulness"][0], 4) if results["faithfulness"] is not None else None
        scores["answer_relevancy"] = round(results["answer_relevancy"][0], 4) if results["answer_relevancy"] is not None else None
        scores["context_precision"] = round(results["context_precision"][0], 4) if results["context_precision"] is not None else None

    except Exception as e:
        logger.error(f"RAGAS Metrics calculation failed. Error type: {type(e)}, Error: {e}")

    return scores

def prepare_csv_file() -> str:
    """
    Prepares a CSV file for storing cluster summaries.
    """
    default_data_dir_in_container = '/opt/data/literev'
    data_dir_in_container = os.environ.get(
        'CONTAINER_VOLUME_DATA_DIR',
        getattr(settings, 'CONTAINER_VOLUME_DATA_DIR', default_data_dir_in_container)
    )

    csv_filename = getattr(settings, 'SUMMARIES_CSV_FILENAME', "cluster_summaries.csv")
    summaries_csv_file_path = os.path.join(data_dir_in_container, csv_filename)
    try:
        os.makedirs(os.path.dirname(summaries_csv_file_path), exist_ok=True)
    except OSError as e:
        logger.error(f"Could not create directory for CSV file {os.path.dirname(summaries_csv_file_path)}: {e}")
    if os.path.exists(summaries_csv_file_path):
        try:
            os.remove(summaries_csv_file_path)
            logger.info(f"Old summaries file {summaries_csv_file_path} deleted (in container).")
        except OSError as e:
            logger.error(f"Error deleting old file {summaries_csv_file_path}: {e}")
    return summaries_csv_file_path

def save_summaries_to_csv(summary_data_list: List[SummaryData], output_csv_path: str):
    if not summary_data_list: logger.info("No summary data to save."); return
    try:
        os.makedirs(os.path.dirname(output_csv_path), exist_ok=True)
        file_exists = os.path.isfile(output_csv_path)
        with open(output_csv_path, mode='a', newline='', encoding='utf-8') as csvfile:
            fieldnames = [
                "cluster_id", "model_name", "cluster_topic", "prompt_strategy", "prompt_text", 
                "summary", "length", "execution_time_sec", "peak_memory_mb", 
                "readability_score", "ragas_faithfulness", "ragas_answer_relevancy",
                "ragas_context_precision"
            ]
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            if not file_exists: writer.writeheader()
            for summary_obj in summary_data_list: writer.writerow(summary_obj.to_dict())

        logger.info(f"{len(summary_data_list)} summary/summaries saved to {output_csv_path}")

    except Exception as e: logger.error(f"Unexpected error saving to CSV {output_csv_path}: {e}")

#-------------------MAIN_FUNCTIONS-------------------#

@measure_performance
def generate_summary_with_model(cluster: Cluster, model_name: str, prompt_strategy: str) -> SummaryData:
    """
    Calls `model_name` with specified `prompt_strategy` to generate the summmary of `cluster`.
    """
    prompt_text = ""
    contexts = []
    enc = get_tokenizer_for_model(model_name)

    if prompt_strategy == "internal":
        prompt_text = build_prompt_for_cluster_summary_internal(cluster, model_name, enc)
    elif prompt_strategy == "external":
        prompt_text = external_build_prompt(cluster)
    else:
        logger.error(f"Unknown prompt_strategy: {prompt_strategy}. Skipping summary generation.")
        return SummaryData(
            cluster.id,
            cluster.topic,
            model_name,
            f"[Error: Unknown prompt strategy '{prompt_strategy}']",
            "",
            prompt_strategy
        )

    keywords = cluster.topic if cluster.topic else "sujets variés"
    cluster_documents = Document.objects.filter(
        clusterelement__cluster=cluster
    )
    external_prompt_start = PROMPT_TEMPLATE_TEXT.format(keywords=keywords)
        
    api_key = getattr(settings, "HACTAR_API_KEY", None)
    summary_text = call_llm_api(prompt_text, api_key, model_name=model_name)
    summary_obj = SummaryData(
        cluster.id,
        cluster.topic,
        model_name,
        summary_text,
        prompt_text,
        prompt_strategy
    )
    contexts = retrieve_context(
        cluster,
        min(RELEVANT_K, len(cluster_documents)),
        external_prompt_start,
        USE_HACTAR_LLM
    )
    if not summary_text.startswith("[Error:"):
        ragas_scores = calculate_ragas_eval_metrics(
            question_prompt=prompt_text,
            summary_text=summary_obj.summary,
            contexts_list=contexts
        )
        summary_obj.ragas_faithfulness = ragas_scores["faithfulness"]
        summary_obj.ragas_answer_relevancy = ragas_scores["answer_relevancy"]
        summary_obj.ragas_context_precision = ragas_scores["context_precision"]
    else:
        summary_obj.ragas_faithfulness = None
        summary_obj.ragas_answer_relevancy = None
        summary_obj.ragas_context_precision = None
        
    return summary_obj

def generate_and_evaluate_summaries(
        cluster: Cluster,
        models_to_test: List[str]
    ) -> List[SummaryData]:
    """
    Loop through all the selected models and prompt strategies and generate summaries
    """
    summary_objects: List[SummaryData] = []
    prompt_strategies = ["internal", "external"]

    for model_name in models_to_test:
        for strategy in prompt_strategies:
            logger.info(f"Generating summary for cluster {cluster.id}, model: {model_name}, strategy: {strategy}")
            summary_obj = generate_summary_with_model(cluster, model_name, strategy)
            
            if not summary_obj.summary.startswith("[Error:"):
                summary_obj.readability_score = calculate_readability_score_fr(summary_obj.summary)
            else:
                summary_obj.readability_score = None
            summary_objects.append(summary_obj)
    return summary_objects

def summarize_and_compare_models_for_cluster(
        cluster_id: int,
        models_to_test: Optional[List[str]] = None,
        output_csv_path: Optional[str] = None
    ) -> Dict[str, Any]:
    """
    Compare multiple LLM models for summarizing a specific cluster.
    """
    overall_start_time = time.perf_counter()
    process = psutil.Process(os.getpid())
    initial_process_memory_mb = process.memory_info().rss / (1024 * 1024)
    
    if models_to_test is None:
        models_to_test = list(MODEL_SPECS.keys())
    
    if not models_to_test:
        logger.error("No LLM models configured in MODEL_SPECS.")
        return {"error": "No LLM models configured."}
    
    logger.info(f"Starting LLM comparison for cluster ID: {cluster_id}. Models: {models_to_test}")
    
    try:
        cluster_obj = Cluster.objects.get(id=cluster_id)
    except Cluster.DoesNotExist:
        error_msg = f"Cluster with ID {cluster_id} does not exist."
        logger.error(error_msg)
        return {"error": error_msg}
    
    detailed_results_data = generate_and_evaluate_summaries(cluster_obj, models_to_test)
    
    if output_csv_path and getattr(settings, 'SAVE_SUMMARIES_TO_CSV', True):
        save_summaries_to_csv(detailed_results_data, output_csv_path)
    

    performance_summary = _create_performance_summary(cluster_id, detailed_results_data)

    overall_end_time = time.perf_counter()
    final_process_memory_mb = process.memory_info().rss / (1024 * 1024)
    performance_summary["total_execution_time_sec"] = round(
        overall_end_time - overall_start_time, 3
    )
    performance_summary["overall_process_memory_increase_mb"] = round(
        final_process_memory_mb - initial_process_memory_mb, 2
    )
    logger.info(
        f"LLM comparison finished for cluster ID: {cluster_id}. "
        f"Total time: {performance_summary['total_execution_time_sec']}s."
    )
    return {
        "performance_summary": performance_summary,
        "detailed_results": [res.to_dict() for res in detailed_results_data]
    }
