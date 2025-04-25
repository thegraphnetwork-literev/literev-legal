"""RAG workflow."""

from __future__ import annotations

import asyncio
import json
import logging

from functools import wraps
from pathlib import Path
from typing import Any, Callable, Literal, cast

from django.conf import settings
from langchain.text_splitter import RecursiveCharacterTextSplitter
from pydantic import BaseModel, Field, create_model, field_validator
from rago import Rago
from rago.augmented import OpenAIAug
from rago.extensions.cache import CacheFile
from rago.generation import OpenAIGen
from rago.retrieval import StringRet

from literev.libs.scoring import (
    assign_faithfulnesswithHHEM_scores,
    get_faithfulnesswithHHEM_score,
    sort_documents_by_es_score,
)
from literev.models import (
    Document,
    ProjectDocumentRAG,
    ProjectRAG,
    ProjectRAGStats,
)

TMP_DIR = Path("/tmp") / "rago"

RET_CACHE = CacheFile(target_dir=TMP_DIR / "ret")
AUG_CACHE = CacheFile(target_dir=TMP_DIR / "aug")
GEN_CACHE = CacheFile(target_dir=TMP_DIR / "gen")

# TODO:update for contenttext instead fo pdf document
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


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


@wraps
def ret_cache(func: Callable[[str], list[str]]) -> Callable[[str], list[str]]:
    cache = RET_CACHE

    def wrapper(text: str) -> list[str]:
        cached = cache.load(text)
        if cached is not None:
            return cast(list[str], cached)
        result = func(text)
        cache.save(text, result)
        return result

    return wrapper


class PDFRAG:
    """Run RAG on documents and generate summaries & statistics."""

    evaluate_consideration_template_prompt = (
        "You are a legal assistant. Analyze the following context, which includes "
        "a highlighted excerpt from a legal document "
        "and a list of legal considerations.\n\n"
        "Determine whether each consideration is clearly supported by the content.\n\n"
        "Return a boolean (true/false) for each argument label.\n\n"
        "Context:\n"
        "\n{context}\n\n"
        "**Return Format:**\n"
        "argument_1: true\n"
        "argument_2: false\n"
        "... and so on."
    )

    summary_template_prompt = (
        "Based on ALL of the given answers extracted from the documents, "
        "write a concise and coherent summary as a single sentence, in French. "
        "Summarize only the legal perspectives that are directly mentioned or clearly supported by the answers. "
        "Do not invent or infer arguments that are not explicitly stated. "
        "Avoid vague or emotional expressions. Focus on legal arguments and facts. "
        "If there is absolutely no relevant information, return exactly: `Résumé non disponible`. "
        "\n\n"
        "**Instructions:**\n"
        "1. Do NOT mention specific names or individual cases.\n"
        "2. If all answers agree on one idea, return a single-sentence summary.\n"
        "3. If there are multiple legal arguments or points of view:\n"
        "   - Provide a short summary sentence.\n"
        "The original question is: `{query}`\n\n"
        "Given Answers:\n"
        "{context}"
    )

    template_prompt = (
        "Based on the given context, answer the following question: `{query}`. "
        "If no relevant information is found in the context, return exactly: `Réponse non disponible`. "
        "Otherwise, provide a single, concise answer in French that is directly supported by the context.\n\n"
        "In addition to the answer, extract and return the portion of the context — approximately 5 consecutive sentences — "
        "from which the answer was derived. This highlight **must** explicitly contain all elements of the answer.\n\n"
        "**Important:**\n"
        "- Do not infer or imagine details.\n"
        "- Do not include information that is not explicitly stated in the context.\n"
        "- The highlight must fully justify the answer.\n\n"
        "Context:\n`{context}`"
    )

    classification_template_prompt = (
        "You are a legal assistant. Classify the given answer to a closed-ended question "
        "into one of the following categories:\n\n"
        "- 'oui': Clear confirmation, either direct or indirect, including cases involving someone related to the subject.\n"
        "- 'non': Refusal, contradiction, or a clear absence of affirmation.\n"
        "- 'peut_etre': Ambiguous, conditional, or partial response.\n"
        "- 'mixte': Contradictory response or no clear stance.\n\n"
        "Respond ONLY with the exact label in French, in lowercase: "
        "'oui', 'non', 'peut_etre', or 'mixte'. No explanations or translations.\n\n"
        "Question: {query}\n"
        "Given Answer: {context}"
    )

    prompt_check_question_type = (
        "You are a legal expert. Given the following query, classify it as either:\n"
        "- 'closed' if it requires a yes/no (polar) given answer\n"
        "- 'open' otherwise.\n\n"
        "Query:\n{context}"
    )

    def __init__(self, project_rag_id: int, document_ids: list[int]) -> None:
        """Initialize PDFRAG with project_rag_id and document_ids."""
        self.api_key: str = getattr(settings, "OPENAI_API_KEY", "")

        self.project_rag: ProjectRAG = ProjectRAG.objects.get(
            id=project_rag_id
        )
        self.project_rag.status = "in-progress"
        self.project_rag.save()

        self.document_ids: list[int] = document_ids
        self.question_type: str | None = None

    @ret_cache
    def split_text_into_chunks(self, text: str) -> list[str]:
        """Split input text into overlapping chunks for better retrieval."""
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000, chunk_overlap=200
        )
        return splitter.split_text(text)

    def run(
        self, max_doc_ans: int | None = None, batch_size: int = 10
    ) -> None:
        """
        Run the complete RAG pipeline for a set of documents.

        This method processes documents using (RAG),
        which generates answers, and updates the project status.
        """
        logger.info("Starting RAG processing for documents.")

        documents = list(Document.objects.filter(id__in=self.document_ids))

        if max_doc_ans:
            documents = sort_documents_by_es_score(
                self.project_rag.project, documents
            )

        counter = 0

        for batch_start in range(0, len(documents), batch_size):
            batch = documents[batch_start : batch_start + batch_size]

            for document in batch:
                try:
                    chunks = self.split_text_into_chunks(
                        document.raw_document_text
                    )

                    if not chunks:
                        self._create_empty_response(
                            document, "No content available."
                        )
                        continue

                    rag = Rago(
                        retrieval=StringRet(chunks),
                        augmented=OpenAIAug(
                            api_key=self.api_key,
                            top_k=5,
                            model_name="text-embedding-ada-002",
                            cache=AUG_CACHE,
                        ),
                        generation=OpenAIGen(
                            api_key=self.api_key,
                            model_name="gpt-4o-mini",
                            prompt_template=self.template_prompt,
                            temperature=0,
                            output_max_length=16384,
                            api_params={
                                "top_p": 0.0,
                                "frequency_penalty": 0.0,
                                "presence_penalty": 0.0,
                            },
                            structured_output=RAGAnswer,
                            cache=GEN_CACHE,
                        ),
                    )

                    result = rag.prompt(self.project_rag.query)
                    citation_context = rag.logs.get("augmented", {}).get(
                        "result", []
                    )

                    ProjectDocumentRAG.objects.create(
                        project_rag=self.project_rag,
                        document=document,
                        citation=result.highlight.strip(),
                        answer=result.answer.strip(),
                        citation_context=citation_context,
                    )

                    if "réponse non disponible" not in result.answer.lower():
                        counter += 1

                    if max_doc_ans and counter >= max_doc_ans:
                        logger.info("Max document answers reached.")
                        return

                except Exception as e:
                    logger.error(
                        f"Error processing document {document.id}: {e}"
                    )
                    self._create_empty_response(
                        document, "Error generating response."
                    )

        self.question_type = self.check_question_type()

        if self.question_type == "closed":
            self.generate_general_summary(summary_only=True)
            self.generate_closed_answer_statistics()
        else:
            self.generate_general_summary(summary_only=False)
            self.generate_open_answer_statistics()
            self.tag_answers_considerations()

        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            assign_faithfulnesswithHHEM_scores(self.project_rag)
        )

        self.project_rag.status = "completed"
        self.project_rag.save()

    def _create_empty_response(self, document, message: str) -> None:
        """Create a fallback response for a document when processing fails."""
        ProjectDocumentRAG.objects.create(
            project_rag=self.project_rag,
            document=document,
            citation=message,
            answer=message,
        )

    def generate_general_summary(self, summary_only: bool = False) -> None:
        """
        Generate a general summary from all document-level RAG answers.

        This method combines the answers from all documents and generates a
        summary using the OpenAI GPT-4o-mini model. The summary is stored in the
        `ProjectRAG` model.
        """
        logger.info("Generating general summary...")

        valid_rags = self.get_valid_document_rags()
        answers: list[str] = [
            f"- {doc_rag.answer.strip()}" for doc_rag in valid_rags
        ]

        if not answers:
            summary_data = {
                "summary": "Résumé non disponible",
                "considerations": [],
            }
            logger.info("No valid answers found. Using default summary.")
        else:
            logger.info(f"Combining {len(answers)} answers for summarization.")
            try:
                summary_gen = OpenAIGen(
                    api_key=self.api_key,
                    model_name="gpt-4o-mini",
                    prompt_template=self.summary_template_prompt,
                    temperature=0,
                    output_max_length=2048,
                    api_params={
                        "top_p": 0.0,
                        "frequency_penalty": 0.0,
                        "presence_penalty": 0.0,
                    },
                    structured_output=SummaryGeneralAnswer,
                )

                self.summary_obj: SummaryGeneralAnswer = summary_gen.generate(
                    query=self.project_rag.query,
                    context=["\n".join(answers)],
                )

                summary_data = {
                    "summary": self.summary_obj.summary.strip(),
                    "considerations": self.summary_obj.considerations
                    if not summary_only
                    else [],
                }
            except Exception as e:
                logger.error(f"Failed to generate general summary: {e}")
                summary_data = {
                    "summary": "Résumé non disponible",
                    "considerations": [],
                }

        self.project_rag.summary_answer = json.dumps(summary_data)
        self.project_rag.save()
        logger.info(f"Summary saved: {summary_data}")

    def check_question_type(self) -> str:
        """Classify whether the question is closed (yes/no) or open-ended."""
        logger.info("Classifying the question type...")

        classification_gen = OpenAIGen(
            api_key=self.api_key,
            model_name="gpt-4o-mini",
            prompt_template=self.prompt_check_question_type,
            temperature=0,
            output_max_length=64,
            cache=GEN_CACHE,
            structured_output=QuestionTypeClassification,
        )

        result_obj: QuestionTypeClassification = classification_gen.generate(
            query="", context=[self.project_rag.query]
        )

        result = result_obj.question_type

        logger.info(f"Question classified as: {result}")

        return result

    def generate_closed_answer_statistics(self) -> None:
        """
        Generate classification statistics for closed-ended questions.

        This computes counts and percentages of 'oui', 'non', 'peut_etre', and 'mixte' labels,
        and stores them in the `ProjectRAGStats` model.
        """
        logger.info("Generating closed-ended statistics...")

        answers = self._fetch_valid_document_answers()

        if not answers:
            logger.warning("No valid answers for classification.")
            return

        classified_labels = self.categorize_closed_answers(answers)
        stats = self.compute_polar_answer_stats(classified_labels)

        ProjectRAGStats.objects.update_or_create(
            project_rag=self.project_rag,
            defaults={"classification_stats": stats},
        )

        logger.info(f"Classification stats saved: {stats}")

    def generate_open_answer_statistics(self):
        """
        Generate evaluation statistics for open-ended answers.

        This method runs evaluation using OpenAI's GPT-4o-mini model for each document
        answer, and stores the results in the `ProjectRAGStats` model.
        """
        if (
            not hasattr(self, "summary_obj")
            or not self.summary_obj.considerations
        ):
            logger.warning("No considerations found in summary to evaluate.")
            return

        valid_docs = self.get_valid_document_rags()

        if not valid_docs:
            logger.warning("No valid documents for evaluation.")
            return

        results: dict[str, int] = {}
        docs_affirmed: dict[str, set[int]] = {}
        for c in self.summary_obj.considerations:
            clean_text = c.strip()
            results[clean_text] = 0
            docs_affirmed[clean_text] = set()

        EvaluationModel = build_consideration_model(
            len(self.summary_obj.considerations)
        )

        for doc_rag in valid_docs:
            try:
                arguments_block = "\n".join(
                    f"* argument_{i + 1}: {c.strip()}"
                    for i, c in enumerate(self.summary_obj.considerations)
                )

                prompt = OpenAIGen(
                    api_key=self.api_key,
                    model_name="gpt-4o-mini",
                    prompt_template=self.evaluate_consideration_template_prompt,
                    temperature=0,
                    output_max_length=1024,
                    api_params={
                        "top_p": 0.0,
                        "frequency_penalty": 0.0,
                        "presence_penalty": 0.0,
                    },
                    structured_output=EvaluationModel,
                )

                evaluation = prompt.generate(
                    query=self.project_rag.query,
                    context=[
                        f"highlight: {doc_rag.citation}",
                        f"arguments: {arguments_block}",
                    ],
                )

                for arg_id, cons in enumerate(self.summary_obj.considerations):
                    consideration_clean = cons.strip()
                    result = getattr(
                        evaluation, f"argument_{arg_id + 1}", False
                    )

                    if result:
                        results[consideration_clean] += 1
                        docs_affirmed[consideration_clean].add(
                            doc_rag.document.id
                        )

            except Exception as e:
                logger.warning(f"Evaluation failed for doc {doc_rag.id}: {e}")

        stats = {
            "total_documents": len(valid_docs),
            "consideration_frequencies": results,
            "affirmed_docs_by_consideration": {
                k: list(v) for k, v in docs_affirmed.items()
            },
        }

        logger.info(f"Consideration stats: {stats}")
        ProjectRAGStats.objects.update_or_create(
            project_rag=self.project_rag,
            defaults={"classification_stats": stats},
        )

    def tag_answers_considerations(self) -> None:
        """
        Tag RAG answers with consideration texts and associated procedure types
        using faithfulness-based scores comparing considerations and citation contexts.
        Includes debug logs for untagged but scored documents.
        """
        logger.info(
            "Tagging considerations using faithfulness-based scores..."
        )

        if (
            not getattr(self, "summary_obj", None)
            or not self.summary_obj.considerations
        ):
            logger.warning("No summary or considerations available.")
            return

        valid_rags = (
            ProjectDocumentRAG.objects.filter(project_rag=self.project_rag)
            .select_related("document")
            .exclude(
                answer__in=(
                    "no content available.",
                    "réponse non disponible",
                    "error generating response.",
                )
            )
        )

        tagged_data = [
            {
                "document_id": rag.document.id,
                "answer": rag.answer.strip(),
                "citation_context": rag.citation_context
                or [rag.citation.strip()],
                "procedure_type": rag.document.procedure_type or "Inconnu",
            }
            for rag in valid_rags
        ]

        total_docs = len(tagged_data)

        stats_obj = ProjectRAGStats.objects.filter(
            project_rag=self.project_rag
        ).first()
        classification_stats = (
            stats_obj.classification_stats if stats_obj else {}
        )

        frequencies = classification_stats.get("consideration_frequencies", {})
        affirmed_docs = classification_stats.get(
            "affirmed_docs_by_consideration", {}
        )

        tagged_considerations = []
        all_doc_ids = {d["document_id"] for d in tagged_data}
        all_tagged_ids = set()

        async def score_docs_for_consideration(
            consideration_text: str, docs: list[dict]
        ) -> list[tuple[float, str, int]]:
            return [
                (
                    await get_faithfulnesswithHHEM_score(
                        query=consideration_text,
                        response=doc["answer"],
                        citation=doc["citation_context"],
                    ),
                    doc["procedure_type"],
                    doc["document_id"],
                )
                for doc in docs
            ]

        async def tag_all():
            for consideration in self.summary_obj.considerations:
                consideration_text = consideration.strip()
                doc_ids = set(affirmed_docs.get(consideration_text, []))

                filtered_docs = [
                    {
                        "document_id": d["document_id"],
                        "answer": d["answer"].strip(),
                        "citation_context": d["citation_context"],
                        "procedure_type": d["procedure_type"],
                    }
                    for d in tagged_data
                    if d["document_id"] in doc_ids
                ]

                if not filtered_docs:
                    logger.debug(f"No affirmed docs for: {consideration_text}")
                    top_procedure_types = ["Inconnu"]
                else:
                    scored = await score_docs_for_consideration(
                        consideration_text, filtered_docs
                    )

                    top_items = sorted(scored, reverse=True)[:3]
                    top_procedure_types = (
                        [ptype for score, ptype, _ in top_items if score > 0.0]
                        or [ptype for _, ptype, _ in top_items]
                        or ["Inconnu"]
                    )

                    all_tagged_ids.update(doc_id for _, _, doc_id in top_items)

                    for score, proc, doc_id in top_items:
                        logger.debug(
                            f"Score={score:.2f} for doc {doc_id} → {proc}"
                        )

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

        asyncio.run(tag_all())

        untagged_ids = all_doc_ids - all_tagged_ids
        if untagged_ids:
            logger.warning(
                f"{len(untagged_ids)} documents were scored but not tagged in any consideration: {sorted(untagged_ids)}"
            )

        summary_data = json.loads(self.project_rag.summary_answer)
        summary_data["considerations"] = tagged_considerations
        self.project_rag.summary_answer = json.dumps(summary_data)
        self.project_rag.save()

        logger.info(
            f"Tagged considerations with stats: {tagged_considerations}"
        )

    def categorize_closed_answers(self, answers: list[str]) -> list[str]:
        """
        Classify a list of answers into closed categories using (RAG).
        """
        logger.info("Classifying answers with LLM and structured output...")

        classification_gen = OpenAIGen(
            api_key=self.api_key,
            model_name="gpt-4o-mini",
            prompt_template=self.classification_template_prompt,
            temperature=0,
            output_max_length=64,
            cache=GEN_CACHE,
            structured_output=ClosedAnswerClassification,
        )

        categories = []

        for answer in answers:
            try:
                classification_obj: ClosedAnswerClassification = (
                    classification_gen.generate(
                        query=self.project_rag.query, context=[answer]
                    )
                )

                label = classification_obj.category
                categories.append(label)
            except Exception as e:
                logger.error(
                    f"LLM classification failed for answer: {answer} | {e}"
                )
                categories.append("error")  # fallback category

        return categories

    def compute_polar_answer_stats(
        self, classified_labels: list[str]
    ) -> dict[str, Any]:
        """
        Compute count and percentage statistics for classified labels.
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

        return {
            "counts": counts,
            "percentages": percentages,
            "total": total,
        }

    def _fetch_valid_document_answers(self) -> list[str]:
        """Retrieve valid document answers, excluding placeholders and errors."""
        return list(
            ProjectDocumentRAG.objects.filter(project_rag=self.project_rag)
            .exclude(
                answer__in=(
                    "No content available.",
                    "Error generating response.",
                    "Réponse non disponible",
                )
            )
            .values_list("answer", flat=True)
        )

    def get_valid_document_rags(self) -> list[ProjectDocumentRAG]:
        """
        Retrieve ProjectDocumentRAG objects with non-empty, valid answers.
        """
        return [
            doc
            for doc in ProjectDocumentRAG.objects.filter(
                project_rag=self.project_rag
            ).select_related("document")
            if doc.answer.strip().lower()
            not in (
                "no content available.",
                "réponse non disponible",
                "error generating response.",
            )
        ]

    def clean_considerations_with_frequencies(self, summary_obj, frequencies):
        return [
            c
            for c in summary_obj.considerations
            if frequencies.get(c.strip(), 0) > 0
        ]
