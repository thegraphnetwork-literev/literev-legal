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
    get_similarity_score_phrases,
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
        "You are a legal assistant. Analyze the following context, which includes a highlighted excerpt from a legal document "
        "and a list of legal considerations.\n\n"
        "Determine whether each consideration is clearly supported by the content.\n\n"
        "Return a boolean (true/false) for each argument label.\n\n"
        "Context:\n"
        "arguments:\n{context}\n\n"
        "**Return Format:**\n"
        "argument_1: true\n"
        "argument_2: false\n"
        "... and so on."
    )
    summary_template_prompt = (
        "Based on ALL of the given answers extracted from the documents, "
        "write a concise and coherent summary as a single sentence, in French. "
        "Summarize the different legal perspectives, even if they are contradictory. "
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
        "Based on the given context, answer to this question: `{query}`. "
        "If no information is available in the context, "
        "return `Réponse non disponible`. "
        "Otherwise, give your answer in only one sentence in French with "
        "the most relevant information. "
        "Also return an extract of the context, approximately 5 sentences, "
        "from where the given answer was generated as a highlight.\n\n"
        "Context: `{context}`"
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

    def run(self, max_doc_ans: int | None = None) -> None:
        """Run the complete RAG pipeline for a set of documents."""
        logger.info("Starting RAG processing for documents.")

        documents = Document.objects.filter(id__in=self.document_ids)

        if max_doc_ans:
            documents = sort_documents_by_es_score(
                self.project_rag.project, documents
            )

        counter = 0
        for document in documents:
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
                    break

            except Exception as e:
                logger.error(f"Error processing document {document.id}: {e}")
                self._create_empty_response(
                    document, "Error generating response."
                )

        self.generate_general_summary()

        self.question_type = self.check_question_type()

        if self.question_type == "closed":
            logger.info(
                "Closed-ended question. Generating closed answer stats."
            )
            self.generate_closed_answer_statistics()
        else:
            logger.info("Open-ended question. Skipping closed answer stats.")
            self.generate_open_answer_statistics()
            self.tag_answers_considerations()

        # Assess confidence scores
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

    def generate_general_summary(self) -> None:
        """
        Generate a general summary from all document-level RAG answers.

        The method combines all valid answers, runs summarization using OpenAI,
        and saves the summary text. Considerations are tagged in a later step.
        """
        logger.info("Generating general summary...")

        document_rags = ProjectDocumentRAG.objects.filter(
            project_rag=self.project_rag
        ).select_related("document")

        answers: list[str] = []

        for doc_rag in document_rags:
            if doc_rag.answer.strip().lower() in {
                "no content available.",
                "réponse non disponible",
                "error generating response.",
            }:
                continue

            answers.append(f"- {doc_rag.answer.strip()}")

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
                    "considerations": [],  # Will be added by tag_answers_considerations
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

        classified_labels = self.classify_answers_with_llm(answers)
        stats = self.compute_classification_statistics(classified_labels)

        ProjectRAGStats.objects.update_or_create(
            project_rag=self.project_rag,
            defaults={"classification_stats": stats},
        )

        logger.info(f"Classification stats saved: {stats}")

    def generate_open_answer_statistics(self):
        """
        Evaluate how many documents affirm each consideration from the general summary.
        """
        if (
            not hasattr(self, "summary_obj")
            or not self.summary_obj.considerations
        ):
            logger.warning("No considerations found in summary to evaluate.")
            return

        document_rags = ProjectDocumentRAG.objects.filter(
            project_rag=self.project_rag
        ).select_related("document")

        valid_docs = [
            doc
            for doc in document_rags
            if doc.answer.strip().lower()
            not in {
                "no content available.",
                "réponse non disponible",
                "error generating response.",
            }
        ]

        if not valid_docs:
            logger.warning("No valid documents to evaluate considerations.")
            return

        results: dict[str, int] = {
            c.strip(): 0 for c in self.summary_obj.considerations
        }
        total_docs = len(valid_docs)

        logger.info(f"Evaluating considerations for {total_docs} documents")
        EvaluationModel = build_consideration_model(
            len(self.summary_obj.considerations)
        )

        for doc_rag in valid_docs:
            try:
                arguments_block = "\n".join(
                    f"argument_{i + 1}: {c.strip()}"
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
                    raw_value = getattr(
                        evaluation, f"argument_{arg_id + 1}", False
                    )
                    result = str(raw_value).strip().lower() == "true"

                    # print("result ::", result)

                    if result:
                        # print(f"{cons.strip()} :: ✅ True")
                        results[cons.strip()] += 1
                    else:
                        # print(f"{cons.strip()} :: ❌ False")
                        "isso"

            except Exception as e:
                logger.warning(f"Evaluation failed for doc {doc_rag.id}: {e}")

        stats = {
            "total_documents": total_docs,
            "consideration_frequencies": results,
        }

        # print("stats ::", stats)

        logger.info(f"Consideration stats: {stats}")

        ProjectRAGStats.objects.update_or_create(
            project_rag=self.project_rag,
            defaults={"classification_stats": stats},
        )

    def tag_answers_considerations(self) -> None:
        """
        Tag each consideration with its associated procedure types and frequencies.

        This method is called after the summary is generated and the answers are
        classified. It uses the classification results to link each consideration
        to its associated procedure types and frequencies.

        The result is stored in the ProjectRAG object's summary_answer field.
        """
        logger.info(
            "Tagging considerations with procedure types and frequencies..."
        )

        if (
            not hasattr(self, "summary_obj")
            or not self.summary_obj.considerations
        ):
            logger.warning("No summary or considerations available.")
            return

        document_rags = ProjectDocumentRAG.objects.filter(
            project_rag=self.project_rag
        ).select_related("document")

        tagged_data: list[dict[str, str]] = [
            {
                "answer": doc_rag.answer.strip(),
                "citation": doc_rag.citation.strip(),
                "procedure_type": doc_rag.document.procedure_type or "Inconnu",
            }
            for doc_rag in document_rags
            if doc_rag.answer.strip().lower()
            not in {
                "no content available.",
                "réponse non disponible",
                "error generating response.",
            }
        ]

        stats_obj = ProjectRAGStats.objects.filter(
            project_rag=self.project_rag
        ).first()
        frequencies: dict[str, int] = (
            stats_obj.classification_stats.get("consideration_frequencies", {})
            if stats_obj and stats_obj.classification_stats
            else {}
        )

        tagged_considerations = []
        for cons in self.summary_obj.considerations:
            cons_text = cons.strip().lower()
            scored_items = []

            for item in tagged_data:
                score_answer = get_similarity_score_phrases(
                    cons_text, item["answer"].lower()
                )
                score_citation = get_similarity_score_phrases(
                    cons_text, item["citation"].lower()
                )
                average_score = (score_answer + score_citation) / 2
                scored_items.append((average_score, item["procedure_type"]))

            top_items = sorted(scored_items, reverse=True)[:3]
            top_procedure_types = (
                [pt for _, pt in top_items if _ >= 0.75]
                or [pt for _, pt in top_items]
                or ["Inconnu"]
            )

            frequency = frequencies.get(cons.strip(), 0)

            tagged_considerations.append(
                {
                    "text": cons.strip(),
                    "procedure_types": top_procedure_types,
                    "tagged": f"{cons.strip()} ({', '.join(top_procedure_types)})",
                    "frequency": frequency,
                }
            )

        summary_data = json.loads(self.project_rag.summary_answer)
        summary_data["considerations"] = tagged_considerations
        self.project_rag.summary_answer = json.dumps(summary_data)
        self.project_rag.save()

        logger.info(
            f"Tagged considerations with stats: {tagged_considerations}"
        )

    def classify_answers_with_llm(self, answers: list[str]) -> list[str]:
        """Classify a list of answers into closed categories using an LLM."""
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
                categories.append("mixed")  # fallback category

        return categories

    def compute_classification_statistics(
        self, classified_labels: list[str]
    ) -> dict[str, Any]:
        """Compute count and percentage statistics for classified labels."""
        logger.info("Computing statistics...")

        total = len(classified_labels)
        counts = {"oui": 0, "non": 0, "peut_etre": 0, "mixte": 0}

        for label in classified_labels:
            label = label.strip().lower()
            if label in counts:
                counts[label] += 1
            else:
                logger.warning(
                    f"Unexpected label {label} found in classification results."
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
                answer__in=[
                    "No content available.",
                    "Error generating response.",
                    "Réponse non disponible",
                ]
            )
            .values_list("answer", flat=True)
        )
