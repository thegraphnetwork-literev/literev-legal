# projet12.py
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
from literev.models import Cluster, Document # Assuming this is your Django app and models

logger = logging.getLogger(__name__)

# --- Configuration ---
MODEL_SPECS = getattr(settings, "LLM_MODEL_SPECS", {
    "mistral-small3.1:24b": {"context_size": 128000, "encoding": "cl100k_base"},
    "llama3.3:latest": {"context_size": 128000, "encoding": "cl100k_base"},
    "qwen2.5:32b": {"context_size": 128000, "encoding": "cl100k_base"},
    "phi3:latest": {"context_size": 128000, "encoding": "cl100k_base"},
})
DEFAULT_MAX_RESPONSE_TOKENS = getattr(settings, "LLM_DEFAULT_MAX_RESPONSE_TOKENS", 250)
RANDOM_K_WORDS_FOR_PROMPT = getattr(settings, "LLM_RANDOM_K_WORDS_FOR_PROMPT", 27)
PROMPT_SAFETY_MARGIN = getattr(settings, "LLM_PROMPT_SAFETY_MARGIN", 200)
# RAGAS_AVAILABLE is no longer needed as the RAGAS metric has been removed.

# --- Summary Data Class ---
class SummaryData:
    """
    Stores data and metrics for a generated summary.

    Attributes
    ----------
    cluster_id : int
        ID of the cluster.
    model_name : str
        Name of the LLM used.
    summary : str
        The generated summary text (expected in French).
    length : int
        Number of words in the summary.
    readability_score : Optional[float]
        Readability score for French text.
    execution_time_sec : Optional[float]
        Time taken for summary generation (seconds).
    peak_memory_mb : Optional[float]
        Peak memory usage during generation (MB).
    """
    def __init__(self, cluster_id: int, model_name: str, summary_text: str):
        self.cluster_id: int = cluster_id
        self.model_name: str = model_name
        self.summary: str = summary_text
        self.length: int = len(summary_text.split())
        self.readability_score: Optional[float] = None # For French text
        self.execution_time_sec: Optional[float] = None
        self.peak_memory_mb: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        """Converts the SummaryData object to a dictionary."""
        return {
            "cluster_id": self.cluster_id,
            "model_name": self.model_name,
            "summary": self.summary,
            "length": self.length,
            "execution_time_sec": self.execution_time_sec,
            "peak_memory_mb": self.peak_memory_mb,
            "readability_score": self.readability_score,
        }

# --- Performance Measurement Decorator ---
def measure_performance(func):
    """
    Decorator to measure execution time and peak memory usage of a function.

    Parameters
    ----------
    func : Callable
        The function to measure.

    Returns
    -------
    Callable
        The wrapper function with performance measurement.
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

# --- Utility Functions ---
def get_prompt_token_limit(model_name: str) -> int:
    """
    Calculates the token limit for the prompt based on model's context size.

    Parameters
    ----------
    model_name : str
        The LLM name (key in `MODEL_SPECS`).

    Returns
    -------
    int
        Calculated token limit for the prompt.
    """
    spec = MODEL_SPECS.get(model_name)
    if not spec:
        logger.warning(f"No specifications for model {model_name}. Using default context size.")
        context_size = getattr(settings, "LLM_DEFAULT_CONTEXT_SIZE", 128000)
    else:
        context_size = spec["context_size"]
    return context_size - DEFAULT_MAX_RESPONSE_TOKENS - PROMPT_SAFETY_MARGIN

# --- Core Module Functions ---
def call_llm_api(prompt: str, model_name: str) -> str:
    """
    Calls the specified LLM API with a given prompt.

    Parameters
    ----------
    prompt : str
        The prompt to send to the LLM.
    model_name : str
        The model name to use.

    Returns
    -------
    str
        The LLM's response, or an error message.
    """
    api_key = getattr(settings, "HACTAR_API_KEY", None)
    if not api_key:
        logger.error(f"[{model_name}] HACTAR_API_KEY not configured.")
        return "[Error: API Key missing]"

    url = getattr(settings, "LLM_API_URL", "https://hactar.unige.ch/api/chat/completions")
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    data = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": DEFAULT_MAX_RESPONSE_TOKENS,
        "temperature": 0.0,
    }

    try:
        response = requests.post(url, headers=headers, json=data, timeout=getattr(settings, "LLM_API_TIMEOUT", 60))
        response.raise_for_status()
        result = response.json()
        if "choices" in result and result["choices"] and \
           "message" in result["choices"][0] and "content" in result["choices"][0]["message"]:
            return result["choices"][0]["message"]["content"].strip()
        logger.error(f"[{model_name}] Unexpected API response: {result}")
        return "[Error: Unexpected API response format]"
    except requests.exceptions.Timeout:
        logger.error(f"[{model_name}] API call timed out to {url}.")
        return "[Error: API Timeout]"
    except requests.exceptions.RequestException as e:
        logger.error(f"[{model_name}] API request failed: {e}")
        return "[Error: API call failed]"
    except json.JSONDecodeError:
        logger.error(f"[{model_name}] Failed to decode JSON response from API.")
        return "[Error: JSON Decode Error]"

def build_prompt_for_cluster_summary(cluster: Cluster, model_name: str) -> str:
    """
    Builds a prompt for summarizing a cluster of documents, requesting a French summary.

    Parameters
    ----------
    cluster : Cluster
        A `Cluster` object with topic and associated documents.
    model_name : str
        The LLM name, for encoding and token limits.

    Returns
    -------
    str
        A complete prompt for LLM consumption.

    Notes
    -----
    - Uses `RANDOM_K_WORDS_FOR_PROMPT` from documents.
    - Stops adding context if token limit is near.
    - Prompts request a summary in French.
    """
    model_spec = MODEL_SPECS.get(model_name, {})
    encoding_name = model_spec.get("encoding", "cl100k_base")
    try:
        enc = tiktoken.get_encoding(encoding_name)
    except Exception as e:
        logger.warning(f"Encoding {encoding_name} for {model_name} not found. Using cl100k_base. Error: {e}")
        enc = tiktoken.get_encoding("cl100k_base")

    prompt_token_limit = get_prompt_token_limit(model_name)

    # Prompt template requesting French output
    prompt_template = (
        "Fournissez une description générale claire et concise basée sur les "
        "mots-clés les plus importants suivants : {keywords} provenant d'un cluster contenant "
        "des affaires juridiques. Le résumé doit représenter l'ensemble des affaires "
        "de manière collective et ne pas se baser sur une seule. "
        "En plus des mots-clés les plus importants, utilisez "
        "le contexte supplémentaire suivant provenant des affaires contenues dans ce cluster :\n"
    )
    prompt_constraints = (
        "Assurez-vous que la réponse conserve une voix narrative adaptée à une description générale "
        "tout en minimisant l'utilisation de pronoms. "
        "Évitez : les introductions et redondances inutiles, l'utilisation de citations, d'apostrophes inversées (backticks), "
        "des mots-clés du cluster et des noms de personnes, ainsi que des mots tels que sujet, cas, "
        "nous proposons, proposant, nous, ce rapport. Résumez en exactement "
        "deux phrases, en veillant à l'absence de redondance entre les phrases. "
        "Rédigez la réponse en français." # Explicitly asking for French
    )
    document_context_template = "{context}.\n" # Context remains in its original language (presumably English or mixed)

    keywords_for_prompt = cluster.topic if cluster.topic else "sujets variés" # "various topics" if topic is None
    prompt_start = prompt_template.format(keywords=keywords_for_prompt)

    documents_in_cluster = Document.objects.filter(clusterelement__cluster=cluster)
    if not documents_in_cluster.exists():
        logger.warning(f"No documents for Cluster ID: {cluster.id}. Prompt based on keywords only.")
        return prompt_start + "\n" + prompt_constraints

    contexts_from_docs = []
    current_prompt_tokens = len(enc.encode(prompt_start))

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
        doc_context_str = document_context_template.format(context=selected_segment)
        doc_context_tokens = len(enc.encode(doc_context_str))

        if current_prompt_tokens + doc_context_tokens < prompt_token_limit:
            contexts_from_docs.append(doc_context_str)
            current_prompt_tokens += doc_context_tokens
        else:
            logger.warning(f"Token limit reached for cluster {cluster.id}, model {model_name}. Not all docs included.")
            break

    full_prompt = prompt_start + "".join(contexts_from_docs) + "\n" + prompt_constraints
    final_token_count = len(enc.encode(full_prompt))
    logger.info(f"Final prompt for cluster {cluster.id} (model: {model_name}): {final_token_count} tokens "
                f"(limit: {prompt_token_limit}).")
    if final_token_count > prompt_token_limit + PROMPT_SAFETY_MARGIN:
         logger.error(f"TOKEN LIMIT EXCEEDED for cluster {cluster.id}, model {model_name}. Tokens: {final_token_count}")
    return full_prompt

@measure_performance
def generate_summary_with_model(cluster: Cluster, model_name: str) -> SummaryData:
    """
    Generates a summary for a cluster using a specific LLM.

    Parameters
    ----------
    cluster : Cluster
        The cluster object.
    model_name : str
        The LLM name to use.

    Returns
    -------
    SummaryData
        Object with the summary and initial metadata.
    """
    prompt = build_prompt_for_cluster_summary(cluster, model_name)
    summary_text = call_llm_api(prompt, model_name=model_name)
    return SummaryData(cluster.id, model_name, summary_text)

def calculate_readability_score_fr(text: str) -> Optional[float]:
    """
    Calculates an approximate readability score for French text.
    Based on a simplification of Kandel & Moles adaptation of Flesch.
    Higher score means easier readability.

    Parameters
    ----------
    text : str
        Text (in French) to calculate readability for.

    Returns
    -------
    Optional[float]
        Readability score, or 0.0 for empty input, None on error.

    Notes
    -----
    - Sentence/syllable counts are approximations.
    - Formula: 207 - 1.015 * ASL - 73.6 * ASW
      (ASL = Average Sentence Length, ASW = Average Syllables per Word)
    """
    if not text or not isinstance(text, str):
        return 0.0
    try:
        import re
        sentences = re.split(r'[.!?]+', text)
        sentences = [s for s in sentences if s.strip()]
        num_sentences = len(sentences)
        if num_sentences == 0: return 0.0

        words = text.split()
        num_words = len(words)
        if num_words == 0: return 0.0

        def count_syllables_fr(word: str) -> int:
            word = word.lower()
            # Simplification: counts vowel groups.
            # Can be improved with rules for 'e' muet, diphthongs, etc.
            syllable_groups = re.findall(r'[aeiouyàâæçéèêëîïôœùûüÿ]+', word)
            count = len(syllable_groups)
            # Handle words ending with 'e' not preceded by a vowel, often mute
            if word.endswith('e') and len(word) > 1 and word[-2] not in 'aeiouyàâæçéèêëîïôœùûüÿ':
                 if count > 1 : # Avoid reducing single syllable words like 'le' to 0
                    count -=1
            return max(1, count) # Each word has at least one syllable

        num_syllables = sum(count_syllables_fr(w) for w in words)
        if num_syllables == 0: return 0.0

        avg_sentence_length = num_words / num_sentences
        avg_syllables_per_word = num_syllables / num_words

        # Kandel & Moles (1958) for French-adapted Flesch: 207 - 1.015 * ASL - 73.6 * ASW
        readability = 207 - (1.015 * avg_sentence_length) - (73.6 * avg_syllables_per_word)
        return round(readability, 2)
    except Exception as e:
        logger.error(f"Readability calculation error for French text: {e}")
        return None

def generate_and_evaluate_summaries(
        cluster: Cluster,
        models_to_test: List[str]
    ) -> List[SummaryData]:
    """
    Generates and evaluates summaries for a cluster with different LLMs.

    Parameters
    ----------
    cluster : Cluster
        The cluster object.
    models_to_test : List[str]
        List of LLM names to use.

    Returns
    -------
    List[SummaryData]
        List of `SummaryData` objects with summaries and metrics.
    """
    summary_objects: List[SummaryData] = []
    for model_name in models_to_test:
        logger.info(f"Generating summary for cluster {cluster.id} with model: {model_name}")
        summary_obj = generate_summary_with_model(cluster, model_name)
        summary_obj.readability_score = calculate_readability_score_fr(summary_obj.summary) # Use French readability
        summary_objects.append(summary_obj)
    return summary_objects

def save_summaries_to_csv(summary_data_list: List[SummaryData], output_csv_path: str):
    """
    Saves a list of SummaryData objects to a CSV file.

    Parameters
    ----------
    summary_data_list : List[SummaryData]
        A list of `SummaryData` objects to be saved.
    output_csv_path : str
        The full path to the output CSV file.
    """
    if not summary_data_list:
        logger.info("No summary data to save.")
        return
    try:
        os.makedirs(os.path.dirname(output_csv_path), exist_ok=True)
        file_exists = os.path.isfile(output_csv_path)
        with open(output_csv_path, mode='a', newline='', encoding='utf-8') as csvfile:
            fieldnames = [ # simulated_ragas_score removed
                "cluster_id", "model_name", "summary", "length",
                "execution_time_sec", "peak_memory_mb",
                "readability_score"
            ]
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            if not file_exists:
                writer.writeheader()
            for summary_obj in summary_data_list:
                writer.writerow(summary_obj.to_dict())
        logger.info(f"{len(summary_data_list)} summary/summaries saved to {output_csv_path}")
    except IOError as e:
        logger.error(f"IOError saving to CSV {output_csv_path}: {e}")
    except Exception as e:
        logger.error(f"Unexpected error saving to CSV {output_csv_path}: {e}")

def summarize_and_compare_models_for_cluster(
        cluster_id: int,
        models_to_test: Optional[List[str]] = None,
        output_csv_path: Optional[str] = None
    ) -> Dict[str, Any]:
    """
    Main entry point: tests LLMs on a cluster, generates French summaries,
    calculates metrics, and saves results.

    Parameters
    ----------
    cluster_id : int
        ID of the `Cluster` to process.
    models_to_test : Optional[List[str]], optional
        LLM names to test. If None, uses all in `MODEL_SPECS`.
    output_csv_path : Optional[str]], optional
        Path to CSV for detailed results. If None, not saved.

    Returns
    -------
    Dict[str, Any]
        Contains "performance_summary", "detailed_results", or "error".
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
    cluster_obj = Cluster.objects.get(id=cluster_id)

    # original_texts_for_ragas and RAGAS_AVAILABLE are no longer needed here
    # as the RAGAS-related metric has been removed.

    detailed_results_data = generate_and_evaluate_summaries(
        cluster_obj, models_to_test
    )

    if output_csv_path and getattr(settings, 'SAVE_SUMMARIES_TO_CSV', True):
        save_summaries_to_csv(detailed_results_data, output_csv_path)

    performance_summary = {
        "cluster_id": cluster_id,
        "models_compared_count": len(detailed_results_data),
        "best_by_metric": {},
    }
    # simulated_ragas_score removed from metrics_to_evaluate
    metrics_to_evaluate = [
        ("readability_score", True),  # Higher is better
        ("execution_time_sec", False), # Lower is better
        ("peak_memory_mb", False),
    ]

    for metric_name, higher_is_better in metrics_to_evaluate:
        valid_results = [res for res in detailed_results_data if getattr(res, metric_name, None) is not None]
        if not valid_results:
            performance_summary["best_by_metric"][metric_name] = {"model": None, "score": None}
            continue
        chosen_res = max(valid_results, key=lambda r: getattr(r, metric_name)) if higher_is_better \
                     else min(valid_results, key=lambda r: getattr(r, metric_name))
        performance_summary["best_by_metric"][metric_name] = {
            "model": chosen_res.model_name, "score": getattr(chosen_res, metric_name)
        }

    all_lengths = [res.length for res in detailed_results_data if res.length is not None]
    if all_lengths:
        performance_summary["average_length"] = round(sum(all_lengths) / len(all_lengths), 1)

    overall_end_time = time.perf_counter()
    final_process_memory_mb = process.memory_info().rss / (1024 * 1024)
    performance_summary["total_execution_time_sec"] = round(overall_end_time - overall_start_time, 3)
    performance_summary["overall_process_memory_increase_mb"] = round(final_process_memory_mb - initial_process_memory_mb, 2)

    logger.info(f"LLM comparison finished for cluster ID: {cluster_id}. Total time: {performance_summary['total_execution_time_sec']}s.")
    return {
        "performance_summary": performance_summary,
        "detailed_results": [res.to_dict() for res in detailed_results_data]
    }