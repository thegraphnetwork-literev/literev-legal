"""Tests for RAG."""

import pytest

from literev.libs.rag_pdf import PDFRAG
from literev.models import Document, ProjectRAG


@pytest.fixture
def project_rag(project) -> ProjectRAG:
    project_rag = ProjectRAG(
        project=project,
        query="qui est le meurtrier?",
        status="completed",
    )
    project_rag.save()
    return project_rag


def test_rag(project_rag: ProjectRAG, document_real: Document) -> None:
    docs_rag = PDFRAG(project_rag.id, [document_real.id])
    docs_rag.run()
