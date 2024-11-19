"""RAG workflow."""

from __future__ import annotations

import logging
import traceback as tb

from django.conf import settings
from langchain.text_splitter import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from rago import Rago
from rago.augmented import OpenAIAug
from rago.generation import OpenAIGen
from rago.retrieval import StringRet

from literev.models import Document, ProjectDocumentRAG, ProjectRAG

#from workflow.libs.pdf import PDFHandler
# TODO:update for contenttext instead fo pdf document
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)


class PDFRAG:
    def __init__(self, project_rag_id: int, document_ids: list[int]) -> None:
        """Initialize the processor with project RAG ID and document IDs."""
        self.project_rag = ProjectRAG.objects.get(id=project_rag_id)
        self.project_rag.status = "in-progress"
        self.project_rag.save()
        self.document_ids = document_ids
        # self.pdf_handler = PDFHandler()

    def extract_pdf_content(self, document: Document) -> tuple[str, bool]:
        """Extract content from a PDF file if it exists, otherwise use the abstract.

        Returns
        -------
        tuple[str, bool]
            The content as a string and a boolean indicating if it was sourced from the PDF.
        """
        # TODO:update for contenttext instead fo pdf document
        filename = self.pdf_handler.get_document_pdf_path(document)
        pdf_path = self.pdf_handler.download_from_url(document, filename)

        fallback_msg = (
            f"PDF for document '{document.title}' "
            "could not be found. Using abstract as fallback."
        )
        try:
            if pdf_path:
                pdf_reader = PdfReader(str(pdf_path))
                text = "".join(
                    page.extract_text() for page in pdf_reader.pages
                )
                return text, True  # Content found in PDF
            logger.warning(fallback_msg)
        except Exception:
            logger.warning(f"{fallback_msg}\n{tb.format_exc()}")

        # Fall back to abstract or title if PDF content is unavailable
        return (
            document.abstract or document.title or "",
            False,
        )  # Content from fallback

    def split_text_into_chunks(self, text: str) -> list[str]:
        """Split text into smaller chunks for processing."""
        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000, chunk_overlap=200
        )
        return text_splitter.split_text(text)

    def run(self) -> None:
        """Process a query with RAG on relevant chunks and store results in ProjectDocumentRAG."""
        logger.info("Starting RAG processing for each document.")
        self.status = "in-progress"

        documents = Document.objects.filter(id__in=self.document_ids)

        for document in documents:
            try:
                content, from_full_text = self.extract_pdf_content(document)
                chunks = self.split_text_into_chunks(content)

                if not chunks:
                    logger.warning(
                        f"No content chunks available for document: {document.title}"
                    )
                    ProjectDocumentRAG.objects.create(
                        project_rag=self.project_rag,
                        document=document,
                        citation="No content available.",
                        answer="No content available.",
                        from_full_text=from_full_text,
                    )
                    continue

                rag = Rago(
                    retrieval=StringRet(chunks),
                    augmented=OpenAIAug(
                        api_key=settings.OPENAI_API_KEY,
                        top_k=3,
                    ),
                    generation=OpenAIGen(
                        api_key=settings.OPENAI_API_KEY,
                        temperature=0,
                    ),
                )

                result = rag.prompt(
                    (
                        self.project_rag.query
                        + "\nProvide a concise, project-based answer."
                    )
                )
                citation: list[str] = rag.results.get("augmented", [])

                ProjectDocumentRAG.objects.create(
                    project_rag=self.project_rag,
                    document=document,
                    citation=citation[0] if citation else "",
                    answer=result.strip(),
                    from_full_text=from_full_text,
                )

            except Exception as e:
                logger.error(
                    f"Error generating response for document '{document.title}': {e}\n"
                    f"{tb.format_exc()}"
                )
                rag_project_document, _ = (
                    ProjectDocumentRAG.objects.get_or_create(
                        project_rag=self.project_rag,
                        document=document,
                    )
                )
                rag_project_document.citation = "Error generating response."
                rag_project_document.answer = "Error generating response."
                rag_project_document.from_full_text = (
                    False  # Ensure a non-null default value
                )
                rag_project_document.save()

        self.project_rag.status = "completed"
        self.project_rag.save()
