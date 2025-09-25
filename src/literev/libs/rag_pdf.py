"""RAG workflow."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import textwrap

from functools import wraps
from hashlib import sha256
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Literal,
    Optional,
    Set,
    Tuple,
    Union,
    cast,
)

from django.conf import settings
from django.db.models.query import QuerySet
from langchain.text_splitter import RecursiveCharacterTextSplitter
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    create_model,
    field_validator,
    model_validator,
)
from rago import Rago
from rago.augmented import OpenAIAug
from rago.extensions.cache import CacheFile
from rago.generation import OpenAIGen
from rago.retrieval import StringRet

from literev.libs.parsing import extract_after_endroit
from literev.libs.rag_classes import HactarAug, HactarGen
from literev.libs.scoring import (
    get_faithfulness_score,
    sort_documents_by_es_score,
)
from literev.models import (
    Document,
    ProjectDocumentRAG,
    ProjectRAG,
    ProjectRAGStats,
)

logging.basicConfig(level=getattr(settings, "LOGGING_LEVEL", logging.INFO))
logger = logging.getLogger(__name__)

USE_HACTAR_LLM: bool = getattr(settings, "USE_HACTAR_LLM", False)
MIN_CONFIDENCE = getattr(settings, "RAG_MIN_CONFIDENCE", 0.0)

CACHE_DIR = (
    getattr(settings, "LITEREV_CACHE_DIR", Path("/tmp/literev/cache")) / "rago"
)
MODULE_NAME = "hactar" if USE_HACTAR_LLM else "openai"
RET_CACHE = CacheFile(target_dir=CACHE_DIR / f"ret_{MODULE_NAME}")
AUG_CACHE = CacheFile(target_dir=CACHE_DIR / f"aug_{MODULE_NAME}")
GEN_CACHE = CacheFile(target_dir=CACHE_DIR / f"gen_{MODULE_NAME}")
DOCUMENT_CACHE = CacheFile(target_dir=CACHE_DIR / "documents")
FAITH_CACHE = CacheFile(target_dir=CACHE_DIR / f"faith_{MODULE_NAME}")


def ret_cache(func: Callable[[str], list[str]]) -> Callable[[str], list[str]]:
    cache = RET_CACHE

    @wraps(func)
    def wrapper(text: str) -> list[str]:
        cached = cache.load(text)
        if cached is not None:
            return cast(list[str], cached)
        result = func(text)
        cache.save(text, result)
        return result

    return wrapper


def compute_document_cache_key(query: str, document_id: int) -> str:
    """Compute a stable cache key per document, tied to a specific query."""
    return sha256(f"{query.strip()}::{document_id}".encode()).hexdigest()


def compute_faithfulness_cache_key(
    query: str,
    document_id: int,
    answer: str,
    citation_context: list[str] | list[dict] | None,
) -> str:
    payload = {
        "query": query.strip(),
        "document_id": document_id,
        "answer": (answer or "").strip(),
        "citation_context": citation_context or [],
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return sha256(blob.encode("utf-8")).hexdigest()


class MinorMajorPair(BaseModel):
    """Structured output for Minor/Major classification.

    Accepts several key variants from LLMs and normalizes to:
    - majeure: List[str]
    - mineure: List[str]
    """

    model_config = ConfigDict(extra="ignore")

    majeure: List[str] = Field(
        default_factory=list,
    )
    mineure: List[str] = Field(
        default_factory=list,
    )

    @model_validator(mode="before")
    @classmethod
    def _coerce_aliases(cls, incoming: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(incoming, dict):
            return incoming

        maj = (
            incoming.get("majeure")
            or incoming.get("Majeure")
            or incoming.get("majeures")
            or incoming.get("Majeures")
        )
        minr = (
            incoming.get("mineure")
            or incoming.get("Mineure")
            or incoming.get("mineures")
            or incoming.get("Mineures")
        )

        if maj is not None:
            incoming["majeure"] = maj
        if minr is not None:
            incoming["mineure"] = minr
        return incoming


class RAGAnswer(BaseModel):
    """Model for RAG Answers."""

    answer: str = Field(
        ...,
        description="The answer",
    )
    highlight: str = Field(
        ...,
        description="The most relevant context.",
    )


class SummaryGeneralAnswer(BaseModel):
    summary: str = Field(
        ...,
        description="The answer",
    )

    considerations: list[str]


class ClosedAnswerClassification(BaseModel):
    answer: str = Field(..., description="Document answer")
    category: Literal["oui", "non", "peut_etre", "mixte"]

    @field_validator("category")
    def validate_category(cls, v):
        allowed = ["oui", "non", "peut_etre", "mixte"]
        if v not in allowed:
            raise ValueError(f"Invalid category: {v}")
        return v


def build_consideration_model(count: int):
    fields = {f"argument_{i + 1}": (bool, ...) for i in range(count)}
    return create_model("DynamicEvaluationModel", **fields)


class QuestionTypeClassification(BaseModel):
    question_type: Literal["open", "closed"]


@ret_cache
def prepare_chunks(text: str) -> list[str]:
    """Split input text into overlapping chunks for better retrieval."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
    )

    text_after_endroit = extract_after_endroit(text)

    return splitter.split_text(text_after_endroit)


def get_rag_generator(
    system_message: str,
    prompt_template: str,
    structured_output: type[BaseModel],
    output_max_length: int = 2048,
    model_name: str | None = None,
) -> HactarGen | OpenAIGen:
    """
    Returns an LLM generator (OpenAI or Hactar) for the given prompt and output schema.
    """
    common_params = dict(
        system_message=system_message,
        prompt_template=prompt_template,
        temperature=0,
        output_max_length=output_max_length,
        api_params={
            "top_p": 0.0,
            "frequency_penalty": 0.0,
            "presence_penalty": 0.0,
        },
        structured_output=structured_output,
    )

    if getattr(settings, "USE_HACTAR_LLM", False):
        return HactarGen(
            api_key=getattr(settings, "HACTAR_API_KEY", ""),
            model_name=model_name or "mistral-small3.1:latest",
            **common_params,  # type: ignore
        )
    else:
        return OpenAIGen(
            api_key=getattr(settings, "OPENAI_API_KEY", ""),
            model_name=model_name or "gpt-4o-mini",
            **common_params,  # type: ignore
        )


class OpenAIAnswerClient:
    def __init__(self, api_key):
        self.api_key = api_key
        self.document_answering_system_prompt = (
            "You are a factual legal assistant that answers questions in French using solely the provided context. "
            "First, determine if the question is OPEN or CLOSED. Then answer accordingly:\n"
            "- For CLOSED questions, start your answer with one of these labels exactly: 'oui', 'non', 'peut_etre', or 'mixte'. "
            "Follow the label immediately with a brief, factual justification strictly based on the context.\n"
            "- For OPEN questions, provide a concise, informative answer fully grounded in the context.\n"
            'If the context lacks relevant information, respond exactly: "Réponse non disponible".\n'
            "Always avoid adding information not found in the context."
        )

        self.document_answering_user_prompt = (
            'Question: "{query}"\n\n'
            "Context:\n{context}\n\n"
            "Please respond ONLY in the following valid JSON format:\n"
            "{{\n"
            '  "answer": "<label plus concise justification for CLOSED questions, or direct answer for OPEN questions>",\n'
            '  "highlight": "<up to 5 consecutive sentences from the context that fully support the answer>"\n'
            "}}\n\n"
            "Rules:\n"
            "- Do NOT infer or add information not explicitly in the context.\n"
            "- The 'answer' field must string together the label and factual support for CLOSED questions.\n"
            "- The 'answer' field for OPEN questions should be a precise summary from the context.\n"
            "- The 'highlight' field must contain contextual excerpts that fully justify the 'answer'."
        )

    def get_answer(self, query, chunks):
        answer_dict = {}

        if getattr(settings, "USE_HACTAR_LLM", False):
            augmented = HactarAug(
                api_key=settings.HACTAR_API_KEY,
                top_k=30,
                model_name="mxbai-embed-large:latest",  # model_name="nomic-embed-text", #Suggested change
                cache=AUG_CACHE,
            )
            generation = HactarGen(
                api_key=getattr(settings, "HACTAR_API_KEY", ""),
                model_name="mistral-small3.1:24b",
                system_message=self.document_answering_system_prompt,
                prompt_template=self.document_answering_user_prompt,
                temperature=0.0,
                output_max_length=16384,
                api_params={
                    "top_p": 0.0,
                    "frequency_penalty": 0.0,
                    "presence_penalty": 0.0,
                },
                structured_output=RAGAnswer,
                cache=GEN_CACHE,
            )

        else:
            augmented = OpenAIAug(
                api_key=self.api_key,
                top_k=30,
                model_name="text-embedding-ada-002",
                cache=AUG_CACHE,
            )
            generation = OpenAIGen(
                api_key=self.api_key,
                model_name="gpt-4o-mini",
                system_message=self.document_answering_system_prompt,
                prompt_template=self.document_answering_user_prompt,
                temperature=0.0,
                output_max_length=16384,
                api_params={
                    "top_p": 0.0,
                    "frequency_penalty": 0.0,
                    "presence_penalty": 0.0,
                },
                structured_output=RAGAnswer,
                cache=GEN_CACHE,
            )

        rag = Rago(
            retrieval=StringRet(chunks),
            augmented=augmented,
            generation=generation,
        )

        rag_answer = rag.prompt(query)

        citation_context = rag.logs.get("augmented", {}).get("result", [])

        if isinstance(rag_answer, RAGAnswer):
            answer_dict.update(
                {
                    "answer": rag_answer.answer.strip(),
                    "citation": rag_answer.highlight.strip(),
                    "citation_context": citation_context,
                }
            )
        else:
            answer_dict.update(
                {
                    "answer": "Error generating response",
                    "citation": "",
                    "citation_context": citation_context,
                }
            )

        return answer_dict


class OpenAISummaryGenerator:
    def __init__(self, api_key: str):
        self.api_key = api_key

        self.system_general_summary = (
            "You are a legal research assistant.\n\n"
            "Produce JSON with exactly two keys:\n"
            '- "summary": one concise sentence in French that reflects ONLY the legal points present in the provided answers.\n'
            '- "considerations": an array (0:5) of short legal conditions explicitly supported by the answers.\n\n'
            'Rules for "considerations":\n'
            '- Each item MUST be a substantive legal condition/fact (e.g., "conduite sans permis approprié"), not a meta statement about the summary, language, format, or instructions.\n'
            "- Use short noun phrases (≤ 12 words), no trailing punctuation, no quotes.\n"
            "- Extract directly from the provided answers; do not invent. If none exist, return [].\n"
            "- Do not mention names or individual cases.\n"
            "Output JSON only; no extra text.\n"
        )

        self.user_general_summary = (
            "Question:\n"
            "{query}\n\n"
            "Provided answers (source extracts, use ONLY these):\n"
            "{context}\n"
        )

    def get_summary(
        self, query: str, answers: list[str], create_considerations: bool
    ) -> dict[str, Any]:
        if not answers:
            logger.error(f"Empty valid answers list. for {query}")
            return {
                "summary": "Résumé non disponible",
                "considerations": [],
            }

        summary_gen = get_rag_generator(
            system_message=self.system_general_summary,
            prompt_template=self.user_general_summary,
            structured_output=SummaryGeneralAnswer,
        )

        try:
            summary_obj = cast(
                SummaryGeneralAnswer,
                summary_gen.generate(
                    query=query,
                    context=answers,
                ),
            )
            return {
                "summary": summary_obj.summary.strip(),
                "considerations": summary_obj.considerations
                if create_considerations
                else [],
            }
        except Exception as e:
            logger.error(f"Failed to generate summary: {e}")
            return {
                "summary": "Résumé non disponible",
                "considerations": [],
            }


class QuestionClassifier:
    def __init__(self, api_key):
        self.api_key = api_key
        self.prompt_check_question_type = (
            "You are a legal expert. Given the following query, classify it as either:\n"
            "- 'closed' if it requires a yes/no (polar) given answer\n"
            "- 'open' otherwise.\n\n"
            "Query:\n{context}"
        )

        self.system_question_classifier = (
            "You are a question-type classifier.\n"
            "Decide the label:\n"
            " - 'closed' if the input can be answered yes/no OR is a truth-apt claim.\n"
            " - 'open' otherwise.\n"
            "Treat declarative statements as 'closed' if they can be reframed as a yes/no question.\n"
            "Be language-agnostic. If ambiguous, choose 'open'.\n"
            'Output JSON only: {"question_type":"closed"} or {"question_type":"open"}.'
        )
        self.user_question_input = "Input:\n{context}"

    def get_question_type(self, query: str) -> str:
        """
        Determine whether the user query is open or closed.

        Returns
        -------
        str
            Either "open" or "closed", based on LLM classification.
        """

        logger.info("Classifying the question type...")

        question_type_gen = get_rag_generator(
            system_message=self.system_question_classifier,
            prompt_template=self.user_question_input,
            structured_output=QuestionTypeClassification,
            output_max_length=64,
        )

        result_obj: QuestionTypeClassification = cast(
            QuestionTypeClassification,
            question_type_gen.generate(query="", context=[query]),
        )

        result = result_obj.question_type

        logger.info("Completed question type classification.")

        return result


class StatsGenerator:
    def __init__(self, api_key):
        self.api_key = api_key

        self.system_classification_answer = (
            "You are a legal assistant. Classify the given answer to a closed-ended question "
            "into one of the following categories:\n\n"
            "- 'oui': Clear confirmation, either direct or indirect, including cases involving someone related to the subject.\n"
            "- 'non': Refusal, contradiction, or a clear absence of affirmation.\n"
            "- 'peut_etre': Ambiguous, conditional, or partial response.\n"
            "- 'mixte': Contradictory response or no clear stance.\n\n"
            "Respond ONLY with the exact label in French, in lowercase: "
            "'oui', 'non', 'peut_etre', or 'mixte'. No explanations or translations."
        )

        self.user_classification_answer = (
            "Question: {query}\nGiven Answer: {context}"
        )

        self.system_evaluate_consideration = (
            "You are a legal assistant reviewing a summarized legal answer.\n\n"
            "Based on the provided **excerpt** 'a one-sentence summary answer', and the list of legal **considerations**, "
            "determine whether each consideration is **explicitly supported** or **clearly contradicted** in the excerpt.\n\n"
            "Do not make assumptions beyond the excerpt. Focus only on what is directly stated.\n\n"
            "**Return Format:**\n"
            "argument_1: true\n"
            "argument_2: false\n"
            "... and so on."
        )

        self.user_evaluate_consideration = "{context}"

    def generate_closed_answer_statistics(
        self, query: str, answers: list[str]
    ) -> dict[str, Any]:
        """
        Generate classification stats for closed-ended answers.

        Notes
        -----
        Only valid answers from `self.documents_ids` are classified.
        Categories: 'yes', 'no', 'maybe', and 'mixed'.
        Stores results in ProjectRAGStats.
        """

        logger.info("Generating closed-ended statistics...")

        classified_labels = self.categorize_closed_answers(query, answers)
        stats = self.compute_polar_answer_stats(classified_labels)
        logger.info(f"Classification stats saved: {stats}")

        return stats

    def categorize_closed_answers(
        self, query: str, answers: list[str]
    ) -> list[str]:
        """
        Classify answers into closed categories using LLM.

        Parameters
        ----------
        answers : list of str
            Valid answer texts.

        Returns
        -------
        list of str
            Categories: 'oui', 'non', 'peut_etre', 'mixte', or 'error'.
        """

        logger.info("Classifying answers with LLM and structured output...")

        closed_answer_gen = get_rag_generator(
            system_message=self.system_classification_answer,
            prompt_template=self.user_classification_answer,
            structured_output=ClosedAnswerClassification,
            output_max_length=256,
        )

        categories = []

        for answer in answers:
            try:
                closed_answer_obj: ClosedAnswerClassification = cast(
                    ClosedAnswerClassification,
                    closed_answer_gen.generate(query=query, context=[answer]),
                )

                label = closed_answer_obj.category
                categories.append(label)
            except Exception as e:
                logger.error(
                    f"LLM classification failed for answer: {answer} | {e}"
                )
                categories.append("error")  # fallback category

        logger.info("Completed answer classification.")

        return categories

    def compute_polar_answer_stats(
        self,
        classified_labels: list[str],
    ) -> dict[str, Any]:
        """
        Compute statistics for closed classification labels.

        Parameters
        ----------
        classified_labels : list of str
            List of labels returned by LLM classification.

        Returns
        -------
        dict of str to Any
            Includes counts, percentages, and total size.
        """

        logger.info("Computing statistics...")

        error_count = 0
        total = len(classified_labels)
        counts = {"oui": 0, "non": 0, "peut_etre": 0, "mixte": 0}

        for label in classified_labels:
            label = label.strip().lower()
            if label in counts:
                counts[label] += 1
            else:
                logger.warning(
                    f"Unexpected label '{label}' found in classification results."
                )
                if label == "error":
                    error_count += 1

        if error_count > 0:
            logger.warning(
                f"{error_count} document answers failed classification and were marked as 'error'"
            )

        percentages = {
            k: round((v / total) * 100, 2) if total > 0 else 0
            for k, v in counts.items()
        }

        logger.info("Completed statistics computation.")

        return {
            "counts": counts,
            "percentages": percentages,
            "total": total,
        }

    # TODO: Check the reason for this function
    def clean_considerations_with_frequencies(self, summary_obj, frequencies):
        """
        Filter considerations with non-zero frequency values.

        Parameters
        ----------
        summary_obj : SummaryGeneralAnswer
            The parsed summary object.
        frequencies : dict
            Frequency data from RAG statistics.

        Returns
        -------
        list of str
            Considerations with frequency > 0.
        """

        return [
            c
            for c in summary_obj.considerations
            if frequencies.get(c.strip(), 0) > 0
        ]

    def generate_open_answer_statistics(
        self, query, valid_rags, considerations
    ) -> dict[str, Any]:
        """
        Evaluate support for considerations across valid RAG answers.

        Notes
        -----
        Uses structured output format to detect affirmed considerations.
        Results include frequencies and supporting document IDs.
        """

        logger.info("Generating open-ended answer statistics...")

        if not considerations:
            logger.warning("No considerations found in summary to evaluate.")
            return {}

        considerations = [c.strip() for c in considerations]
        results = {c: 0 for c in considerations}

        docs_affirmed: dict[str, Any] = {c: set() for c in considerations}

        EvaluationModel = build_consideration_model(len(considerations))

        for doc_rag in valid_rags:
            try:
                arguments_block = "\n".join(
                    f"* argument_{i + 1}: {c}"
                    for i, c in enumerate(considerations)
                )

                context_block = (
                    f"Excerpt:\n{doc_rag.answer}\n\n"
                    f"Considerations:\n{arguments_block}"
                )

                consideration_gen = get_rag_generator(
                    # prompt_template=self.evaluate_consideration_template_prompt,
                    system_message=self.system_evaluate_consideration,
                    prompt_template=self.user_evaluate_consideration,
                    structured_output=EvaluationModel,
                    output_max_length=1024,
                )

                consideration_obj = consideration_gen.generate(
                    query=query,
                    context=[context_block],
                )

                for idx, cons_text in enumerate(considerations):
                    if getattr(
                        consideration_obj, f"argument_{idx + 1}", False
                    ):
                        results[cons_text] += 1
                        docs_affirmed[cons_text].add(doc_rag.document.id)

            except Exception as e:
                logger.warning(
                    f"Evaluation failed for doc {doc_rag.document.id}: {e}"
                )

        stats = {
            "total_documents": len(valid_rags),
            "consideration_frequencies": results,
            "affirmed_docs_by_consideration": {
                k: list(v) for k, v in docs_affirmed.items()
            },
        }

        return stats

    def tag_answers_considerations(
        self,
        considerations: list[str],
        valid_rags: QuerySet[ProjectRAGStats],
        classification_stats: dict[str, Any],
    ) -> list[Any]:
        """
        Associate considerations with top procedure types.

        Notes
        -----
        Tags up to 3 procedure types from valid affirming documents.
        Updates `summary_answer` with enriched considerations.
        """

        logger.info("Tagging considerations based on affirmed documents...")

        if not considerations:
            logger.warning("No summary or considerations available.")
            return []

        tagged_data = {
            rag.document.id: {
                "procedure_type": rag.document.procedure_type or "Inconnu"
            }
            for rag in valid_rags
        }

        total_docs = len(tagged_data)

        frequencies = classification_stats.get("consideration_frequencies", {})
        affirmed_docs: dict[str, Any] = classification_stats.get(
            "affirmed_docs_by_consideration", {}
        )

        tagged_considerations = []

        for consideration in considerations:
            consideration_text = consideration.strip()
            doc_ids = affirmed_docs.get(consideration_text, [])

            procedure_types = [
                tagged_data[doc_id]["procedure_type"]
                for doc_id in doc_ids
                if doc_id in tagged_data
            ]

            top_procedure_types = procedure_types[:3] or ["Inconnu"]

            count = frequencies.get(consideration_text, 0)
            percent = (
                round((count / total_docs) * 100, 1) if total_docs else 0.0
            )

            tagged_considerations.append(
                {
                    "text": consideration_text,
                    "procedure_types": top_procedure_types,
                    "tagged": f"{consideration_text} ({', '.join(top_procedure_types)})",
                    "frequency": count,
                    "percent": percent,
                }
            )

        return tagged_considerations


class RagAnswersManager:
    def __init__(self, project_rag_id: int, documents_ids: list[int]) -> None:
        """Initialize the processor with project RAG ID and document IDs."""
        self.api_key: str = getattr(settings, "OPENAI_API_KEY", "")

        self.project_rag = ProjectRAG.objects.get(id=project_rag_id)
        self.project_rag.status = "in-progress"
        self.project_rag.save()

        self.documents_ids = documents_ids
        self.answer_generator = OpenAIAnswerClient(self.api_key)
        self.summary_generator = OpenAISummaryGenerator(self.api_key)
        self.loop = asyncio.get_event_loop()
        self.query_classifier = QuestionClassifier(self.api_key)
        self.stats_generator = StatsGenerator(self.api_key)

    def save_and_cache_rag_answer(
        self,
        cache_key: str,
        document: Document,
        answer_dict: dict[str, Any],
    ):
        ProjectDocumentRAG.objects.create(
            project_rag=self.project_rag,
            document=document,
            citation=answer_dict["citation"],
            answer=answer_dict["answer"],
            citation_context=answer_dict["citation_context"],
        )
        DOCUMENT_CACHE.save(
            cache_key,
            {
                "citation": answer_dict["citation"],
                "answer": answer_dict["answer"],
                "citation_context": answer_dict["citation_context"],
            },
        )
        logger.debug(f"[RAG] Saved result to cache for article #{document.id}")

    def _create_and_save_empty_response(
        self,
        cache_key: str,
        document: Document,
        answer_dict: dict[str, str],
        reason: str = "Réponse non disponible",
    ) -> None:
        ProjectDocumentRAG.objects.create(
            project_rag=self.project_rag,
            document=document,
            citation=answer_dict["citation_context"],
            answer=answer_dict["answer"],
        )
        DOCUMENT_CACHE.save(
            cache_key,
            {
                "citation": reason,
                "answer": answer_dict["answer"],
                "citation_context": answer_dict["citation_context"],
            },
        )
        logger.debug(f"[RAG] Saved result to cache for article #{document.id}")

    def get_and_save_answers_from_documents(
        self, documents: list[Document], max_doc_ans: int | None = None
    ) -> None:
        # Getting individual answers per document
        if max_doc_ans:
            self.project_rag.num_documents = max_doc_ans
        else:
            self.project_rag.num_documents = len(self.documents_ids)

        self.project_rag.save()

        documents_asked = 0
        ans_counter = 0

        for document in documents:
            documents_asked += 1
            cache_key = compute_document_cache_key(
                self.project_rag.query, document.id
            )
            cached_result = DOCUMENT_CACHE.load(cache_key)

            if cached_result:
                logger.info(
                    f"[RAG] Loaded cached result for doc #{document.id}"
                )
                ProjectDocumentRAG.objects.create(
                    project_rag=self.project_rag,
                    document=document,
                    citation=cached_result["citation"],
                    answer=cached_result["answer"],
                    citation_context=cached_result.get("citation_context", []),
                )

                cached_answer = cached_result["answer"].lower()
                not_valid_answers = [
                    "réponse non disponible",
                    "no content available",
                    "error generating response",
                    "no content available",
                ]

                if cached_answer and not any(
                    cached_answer.startswith(not_valid_answer)
                    for not_valid_answer in not_valid_answers
                ):
                    ans_counter += 1
                continue

            chunks = RAGClassificationBuilder().get_fragments_for_answering(
                document
            )

            if not chunks:
                logger.warning(
                    f"There is no chunks for document: {document.id}"
                )
                continue

            rag_answer_dict = self.answer_generator.get_answer(
                self.project_rag.query, chunks
            )

            ll_answer = rag_answer_dict["answer"].lower()

            not_valid_answers = [
                "réponse non disponible",
                "no content available",
                "error generating response",
                "no content available",
            ]

            if ll_answer and not any(
                ll_answer.startswith(not_valid_answer)
                for not_valid_answer in not_valid_answers
            ):
                self.save_and_cache_rag_answer(
                    cache_key, document, rag_answer_dict
                )
                ans_counter += 1
            else:
                logger.warning(
                    f"There is no answer for query: {self.project_rag.query}, document: {document.id}"
                )
                self._create_and_save_empty_response(
                    cache_key, document, rag_answer_dict
                )

            if max_doc_ans and documents_asked > max_doc_ans:
                self.project_rag.num_documents = documents_asked
                self.project_rag.save()

            if max_doc_ans and ans_counter >= max_doc_ans:
                logger.info("Max document answers reached.")
                break
        return

    def get_and_save_answers_scores(
        self, rag_documents_w_valid_answers: QuerySet[ProjectDocumentRAG]
    ) -> None:
        for rag_document in rag_documents_w_valid_answers:
            cache_key = compute_faithfulness_cache_key(
                self.project_rag.query,
                rag_document.document_id,
                rag_document.answer,
                rag_document.citation_context,
            )

            cached = FAITH_CACHE.load(cache_key)
            if cached is not None:
                score = float(cached.get("score", 0.0))
            else:
                # Always compute with a fresh loop per call in workers
                score = asyncio.run(
                    get_faithfulness_score(
                        self.project_rag.query,
                        rag_document.answer,
                        rag_document.citation_context,
                    )
                )
                FAITH_CACHE.save(cache_key, {"score": float(score)})

            # Persist to DB regardless of cache path
            rag_document.confidence_score = score
            rag_document.save(update_fields=["confidence_score"])

    def run_pipeline(
        self,
        max_doc_ans: int | None = None,
    ) -> None:
        """
        Run the complete RAG pipeline for a set of documents.

        This includes:
        - RAG answer generation
        - Faithfulness scoring
        - General summary generation
        - Answer classification
        - Consideration tagging

        Notes
        -----
        Only documents from self.documents_ids are processed.
        project_rag.num_documents reflects total answered documents.
        project_rag.valid_answer_count counts valid and confident responses.
        """

        logger.info("Starting RAG processing for documents.")

        # Getting documents queryset
        queryset = Document.objects.filter(id__in=self.documents_ids).order_by(
            "id"
        )
        if max_doc_ans:
            queryset = sort_documents_by_es_score(
                self.project_rag.project, queryset
            )
        else:
            queryset = list(queryset)

        self.project_rag.status = "questioning_documents"
        self.project_rag.save()

        self.get_and_save_answers_from_documents(queryset, max_doc_ans)

        # Generating confidence score for answers
        self.project_rag.status = "generating_scores"
        self.project_rag.save()

        # Retrieve documents_rag
        rag_documents_w_valid_answers = (
            ProjectDocumentRAG.objects.filter(
                project_rag=self.project_rag,
                document_id__in=self.documents_ids,
            )
            .exclude(
                answer__in=[
                    "",
                    "No content available.",
                    "No content available",
                    "Error generating response.",
                    "Error generating response",
                    "Réponse non disponible",
                    "No content available",
                ]
            )
            .select_related("document")
        )

        self.get_and_save_answers_scores(rag_documents_w_valid_answers)

        # Generating a general answer summary
        self.project_rag.status = "generating_summary"
        self.project_rag.save(update_fields=["status"])

        self.question_type = self.query_classifier.get_question_type(
            self.project_rag.query
        )
        create_considerations = self.question_type != "closed"

        documents_rag_w_scores = rag_documents_w_valid_answers.filter(
            confidence_score__gte=MIN_CONFIDENCE
        )

        self.project_rag.valid_answer_count = (
            rag_documents_w_valid_answers.filter(
                confidence_score__isnull=False
            )
            .exclude(confidence_score=0.0)
            .count()
        )
        self.project_rag.save(update_fields=["valid_answer_count"])

        if not documents_rag_w_scores.exists():
            logger.warning("No valid documents available for evaluation.")

            empty_summary = {
                "summary": "Résumé non disponible",
                "considerations": [],
            }
            self.project_rag.summary_answer = json.dumps(empty_summary)
            self.project_rag.status = "completed"
            self.project_rag.save(update_fields=["summary_answer", "status"])
            return

        answers = [
            doc_rag.answer.strip() for doc_rag in documents_rag_w_scores
        ]

        summary_dict = self.summary_generator.get_summary(
            self.project_rag.query, answers, create_considerations
        )

        self.project_rag.summary_answer = json.dumps(summary_dict)
        self.project_rag.save()

        self.project_rag.status = "generating_statistics"
        self.project_rag.save()

        if self.question_type == "closed":
            stats = self.stats_generator.generate_closed_answer_statistics(
                self.project_rag.query, answers
            )
            ProjectRAGStats.objects.create(
                project_rag=self.project_rag,
                classification_stats=stats,
                user=self.project_rag.project.user,
            )
        else:
            stats = self.stats_generator.generate_open_answer_statistics(
                query=self.project_rag.query,
                valid_rags=documents_rag_w_scores,
                considerations=summary_dict["considerations"],
            )

            # TODO: Check what happens when stats are empty
            ProjectRAGStats.objects.create(
                project_rag=self.project_rag,
                classification_stats=stats,
                user=self.project_rag.project.user,
            )
            logger.info(f"Open-ended statistics generated: {stats}")

            self.project_rag.status = "tagging_considerations"
            self.project_rag.save()

            tagged_considerations = (
                self.stats_generator.tag_answers_considerations(
                    considerations=summary_dict["considerations"],
                    valid_rags=documents_rag_w_scores,
                    classification_stats=stats,
                )
            )

            # TODO: Check what happens when tagged_considerations are empty
            summary_dict["considerations"] = tagged_considerations
            self.project_rag.summary_answer = json.dumps(summary_dict)
            self.project_rag.save()
            logger.info("Completed tagging considerations.")

        self.project_rag.status = "completed"
        self.project_rag.save()

        logger.debug("RAG pipeline completed for documents.")


class DocumentCache:
    """Cache for classification artifacts under /tmp/rago, keyed by
    raw_document_id + engine.
    """

    def __init__(self) -> None:
        self.cache_dir: Path = CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _document_cache(self) -> CacheFile:
        return CacheFile(target_dir=self.cache_dir / "documents")

    def load(
        self, raw_document_key: str, engine: str
    ) -> Optional[Dict[str, Any]]:
        """Load aggregated classification by raw key + engine, with logging."""
        key = f"classify_doc_{raw_document_key}_{engine}"
        dir_path = self.cache_dir / "documents"
        data = self._document_cache().load(key)
        if data is not None:
            logger.debug(
                f"[CLASSIFY][CACHE-HIT]: key={key} engine={engine} dir={dir_path}"
            )
        else:
            logger.debug(
                f"[CLASSIFY][CACHE-MISS]: key={key} engine={engine} dir={dir_path}"
            )
        return data

    def save(
        self, raw_document_key: str, engine: str, aggregated: Dict[str, Any]
    ) -> None:
        """Save aggregated classification by raw key + engine, with logging."""
        key = f"classify_doc_{raw_document_key}_{engine}"
        dir_path = self.cache_dir / "documents"
        self._document_cache().save(key, aggregated)
        logger.debug(
            f"[CLASSIFY][CACHE-SAVE]: key={key} engine={engine} dir={dir_path} "
            f"items={len(aggregated.get('results', []))}"
        )


JuridicField = Literal["majeures", "mineures"]


class RAGClassificationBuilder:
    """Minor/Major classification with line-aware slicing to avoid max_tokens."""

    def __init__(self) -> None:
        self.cache_dir: Path = CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache = DocumentCache()

        self.model_config: Dict[str, Dict[str, str]] = {
            "openai": {"provider": "openai", "chat": "gpt-4o-mini"},
            "hactar": {"provider": "hactar", "chat": "mistral-small3.1:24b"},
        }

        self.invalid_answers: Set[str] = {
            "",
            "réponse non disponible",
            "reponse non disponible",
            "no content available.",
            "no content available",
            "error generating response.",
        }

        self.classification_system_prompt = (
            "Tu es un expert en droit. Je te donne un texte de jurisprudence "
            "et les définitions suivantes :\n\n"
            "Majeure : C'est la règle de droit applicable au cas d'espèce. "
            "Elle peut être une loi, un règlement, un contrat, ou même une "
            "jurisprudence. La majeure énonce une règle générale et "
            "abstraite.\n"
            "Mineure : C'est la description des faits pertinents de l'affaire. "
            "Il s'agit de qualifier les faits de l'espèce et de les faire "
            "rentrer dans une catégorie juridique définie. C'est également le "
            "résultat de l'application de la règle de droit aux faits.\n\n"
            "Ta tâche :\n"
            "- Découpe le texte en segments de phrases si nécessaire.\n"
            "- Si une phrase contient à la fois des éléments de majeure et de "
            "  mineure, sépare-la en segments distincts pour que chaque "
            "  segment corresponde uniquement à l'une ou l'autre catégorie.\n"
            "- Ne modifie jamais le texte original : conserve les "
            "  formulations exactes.\n"
            "- Pour chaque segment, indique clairement s'il relève de la "
            "  majeure ou de la mineure.\n"
        )

        self.classification_user_prompt = 'Texte: "{context}"\n\n{query}\n'

    @staticmethod
    def _safe_raw_key(raw_id: Optional[str], doc_id: Optional[int]) -> str:
        raw_id = (raw_id or "").strip()
        return raw_id if raw_id else f"doc_{int(doc_id or 0)}"

    @staticmethod
    def _clean_ws(text: str) -> str:
        """Clean and normalize whitespace in a string."""
        text = (text or "").replace("\xa0", " ").replace("\u202f", " ")
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def normalize_field_to_list(value: Any) -> List[str]:
        """Normalize input value to a list of non-empty, stripped strings."""
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            out: List[str] = []
            for item in value:
                if isinstance(item, str):
                    s = item.strip()
                    if s:
                        out.append(s)
            return out
        return []

    def is_invalid_list(self, texts: List[str]) -> bool:
        """Checks if a list of texts is invalid based on predefined invalid answers."""
        if not texts:
            return True
        lowered = [t.strip().lower() for t in texts if isinstance(t, str)]
        return all((not t) or (t in self.invalid_answers) for t in lowered)

    @staticmethod
    def slice_text_by_lines(text: str, max_chars: int = 1600) -> List[str]:
        """
        Line-aware slicer:
        - Accumulates whole lines until adding the next line would exceed max_chars.
        - If a single line exceeds max_chars, hard-wrap that line.
        - Returns contiguous, non-overlapping slices.
        """
        normalized = (text or "").replace("\xa0", " ").replace("\u202f", " ")
        normalized = (
            normalized.replace("\r\n", "\n").replace("\r", "\n").strip()
        )
        if not normalized:
            return []

        slices: List[str] = []
        current_buffer_lines: List[str] = []
        current_length: int = 0

        def flush_current_buffer() -> None:
            nonlocal current_buffer_lines, current_length
            if current_buffer_lines:
                slices.append("\n".join(current_buffer_lines).strip())
                current_buffer_lines = []
                current_length = 0

        for raw_line in normalized.split("\n"):
            line_text = raw_line.rstrip()

            if not line_text:
                added_length = 1 if current_buffer_lines else 0
                if current_length + added_length <= max_chars:
                    current_buffer_lines.append(
                        ""
                    )  # keep a blank boundary line
                    current_length += added_length
                else:
                    flush_current_buffer()
                    current_buffer_lines.append("")
                    current_length = 0
                continue

            # Hard-wrap lines that individually exceed max_chars
            if len(line_text) > max_chars:
                flush_current_buffer()
                start_index = 0
                while start_index < len(line_text):
                    end_index = min(len(line_text), start_index + max_chars)
                    chunk = line_text[start_index:end_index].strip()
                    if chunk:
                        slices.append(chunk)
                    start_index = end_index
                continue

            # Normal case: try to add the whole line to the current buffer
            added_length = (1 if current_buffer_lines else 0) + len(line_text)
            if current_length + added_length > max_chars:
                flush_current_buffer()
                current_buffer_lines.append(line_text)
                current_length = len(line_text)
            else:
                current_buffer_lines.append(line_text)
                current_length += added_length

        flush_current_buffer()
        return [s for s in slices if s]

    def _build_generator(
        self,
        output_max_length: int = 2048,
        engine: str = "openai",
    ) -> Union[OpenAIGen, HactarGen]:
        """Builds and returns a generator instance for the specified engine."""
        if engine not in self.model_config:
            raise ValueError(f"Unknown engine: {engine}")
        conf = self.model_config[engine]
        model_name = conf["chat"]

        # Critical: keep output small to leave room for input
        common = dict(
            system_message=self.classification_system_prompt,
            prompt_template=self.classification_user_prompt,
            temperature=0.0,
            output_max_length=output_max_length,
            api_params={
                "top_p": 0.0,
                "frequency_penalty": 0.0,
                "presence_penalty": 0.0,
            },
            structured_output=MinorMajorPair,
            cache=CacheFile(target_dir=self.cache_dir / f"gen_{engine}"),
        )

        if conf["provider"] == "hactar":
            return HactarGen(
                api_key=getattr(settings, "HACTAR_API_KEY", ""),
                model_name=model_name,
                **common,  # type: ignore[arg-type]
            )
        return OpenAIGen(
            api_key=getattr(settings, "OPENAI_API_KEY", ""),
            model_name=model_name,
            **common,  # type: ignore[arg-type]
        )

    def _classify_whole_section(
        self,
        engine: str,
        raw_key: str,
        endroit_clean: str,
    ) -> List[Dict[str, List[str]]]:
        """Return classification rows for the whole EN DROIT section.

        Returns a list of rows like:
        [{"majeures": [...], "mineures": [...]}]
        or an empty list on failure/no usable output.
        """
        logger.debug(
            f"[CLASSIFY]: start raw_id={raw_key} engine={engine} whole_section"
        )

        generator = self._build_generator(
            output_max_length=16384, engine=engine
        )

        try:
            structured = generator.generate(
                query=(
                    "Retourne un fichier JSON pur avec les deux listes "
                    "'mineures' et 'majeures' comme décrit ci-dessus."
                ),
                context=[endroit_clean],
            )
        except Exception as exc:
            logger.warning(
                f"[CLASSIFY]: raw_id={raw_key} whole_section skipped: {exc}"
            )
            return []

        if not isinstance(structured, BaseModel):
            logger.warning(
                f"[CLASSIFY]: raw_id={raw_key} whole_section non-Model: "
                f"{type(structured)!r}"
            )
            return []

        majeures = self.normalize_field_to_list(
            getattr(structured, "majeure", [])
        )
        mineures = self.normalize_field_to_list(
            getattr(structured, "mineure", [])
        )

        if self.is_invalid_list(majeures) and self.is_invalid_list(mineures):
            return []

        rows = [{"majeures": majeures, "mineures": mineures}]
        logger.debug(
            f"[CLASSIFY]: done by whole section raw_id={raw_key} results={len(rows)}"
        )
        return rows

    def _classify_by_slices(
        self,
        engine: str,
        raw_key: str,
        endroit_clean: str,
    ) -> List[Dict[str, List[str]]]:
        """Return classification rows using line-aware slices."""
        slices = self.slice_text_by_lines(endroit_clean, max_chars=1600)
        logger.debug(
            f"[CLASSIFY]: start raw_id={raw_key} engine={engine} "
            f"len_chars={len(endroit_clean)} slices={len(slices)}"
        )

        generator = self._build_generator(
            output_max_length=2048, engine=engine
        )
        results: List[Dict[str, List[str]]] = []

        for idx, slice_text in enumerate(slices):
            try:
                structured = generator.generate(
                    query=(
                        "Retourne un fichier JSON pur avec les deux listes "
                        "'mineures' et 'majeures' comme décrit ci-dessus."
                    ),
                    context=[slice_text],
                )
                if structured:
                    logger.debug(f"[CLASSIFY]: raw_id={raw_key} slice={idx}")
            except Exception as exc:
                logger.warning(
                    f"[CLASSIFY]: raw_id={raw_key} slice={idx} skipped: {exc}"
                )
                continue

            if not isinstance(structured, BaseModel):
                logger.warning(
                    f"[CLASSIFY]: raw_id={raw_key} slice={idx} non-Model: "
                    f"{type(structured)!r}"
                )
                continue

            majeures = self.normalize_field_to_list(
                getattr(structured, "majeure", [])
            )
            mineures = self.normalize_field_to_list(
                getattr(structured, "mineure", [])
            )

            if self.is_invalid_list(majeures) and self.is_invalid_list(
                mineures
            ):
                continue

            results.append({"majeures": majeures, "mineures": mineures})

        logger.debug(
            f"[CLASSIFY]: done by slice raw_id={raw_key} results={len(results)}"
        )
        return results

    def classify_document_minor_major(
        self,
        document,
        *,
        engine: str = "openai",
    ) -> Dict[str, Any]:
        """Classify a document with whole-first, then slice fallback."""
        raw_key = self._safe_raw_key(
            getattr(document, "raw_document_id", None),
            getattr(document, "id", None),
        )

        after_endroit = extract_after_endroit(document.raw_document_text)
        endroit_clean = self._clean_ws(after_endroit)

        # Whole-section attempt
        rows = self._classify_whole_section(
            engine=engine, raw_key=raw_key, endroit_clean=endroit_clean
        )
        if rows:
            aggregated = {"raw_document_id": raw_key, "results": rows}

            self.cache.save(raw_key, engine, aggregated)

            logger.debug(
                f"[CLASSIFY]: finish whole section raw_id={raw_key} results={len(rows)}"
            )
            return aggregated

        # Fallback to slices
        rows = self._classify_by_slices(
            engine=engine, raw_key=raw_key, endroit_clean=endroit_clean
        )

        aggregated = {"raw_document_id": raw_key, "results": rows}

        self.cache.save(raw_key, engine, aggregated)

        logger.debug(
            f"[CLASSIFY]: finish slicing raw_id={raw_key} results={len(rows)}"
        )

        return aggregated

    def load_or_classify_document(
        self,
        document,
        *,
        engine: str = "openai",
    ) -> Dict[str, Any]:
        """Loads a cached document or classifies it if not cached."""
        raw_key = self._safe_raw_key(
            getattr(document, "raw_document_id", None),
            getattr(document, "id", None),
        )
        cached = self.cache.load(raw_key, engine)
        if cached:
            logger.debug(
                f"[CLASSIFY]: using cached classification raw_id={raw_key} engine={engine} "
                f"results={len(cached.get('results', []))}"
            )
            return cached

        logger.debug(
            f"[CLASSIFY]: cache miss, running classification raw_id={raw_key} engine={engine}"
        )
        return self.classify_document_minor_major(document, engine=engine)

    def build_corpus_from_lists(
        self,
        results_by_document: Dict[str, Dict[str, Any]],
        field: JuridicField,
    ) -> List[Tuple[str, str, int]]:
        """
        Flatten classification for a single field (plural payload key).
        Returns a list of (text, raw_document_id, item_index).
        """
        corpus: List[Tuple[str, str, int]] = []
        for raw_id, aggregated in results_by_document.items():
            rows = aggregated.get("results", []) or []
            for i, row in enumerate(rows):
                for item_index, text in enumerate(row.get(field) or []):
                    cleaned = self._clean_ws(text)
                    if cleaned:
                        corpus.append((cleaned, raw_id, item_index))
        return corpus

    def get_fragments_for_answering(
        self,
        document,
        *,
        engine: str = "openai",
        field: JuridicField = "mineures",
        max_chars_per_chunk: int = 1600,
    ) -> List[str]:
        """Return cleaned fragments for answering from cached classification."""
        aggregated = self.load_or_classify_document(document, engine=engine)

        rows = aggregated.get("results") or ()
        raw_items = (t for row in rows for t in (row.get(field) or ()))

        seen: Set[str] = set()
        chunks: List[str] = []

        for frag in raw_items:
            frag_cleaned = self._clean_ws(frag)
            if not frag_cleaned or frag_cleaned in seen:
                continue
            seen.add(frag_cleaned)

            # textwrap.wrap returns [s] if len(s) <= width
            for piece in textwrap.wrap(
                frag_cleaned,
                width=max_chars_per_chunk,
                break_long_words=False,
                break_on_hyphens=False,
            ):
                if piece:
                    chunks.append(piece)

        return chunks
