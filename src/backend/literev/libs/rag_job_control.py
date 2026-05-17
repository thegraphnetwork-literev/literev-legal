"""Helpers for controlling RAG Celery jobs."""

from __future__ import annotations

ACTIVE_RAG_STATUSES = (
    "in-progress",
    "questioning_documents",
    "generating_scores",
    "generating_summary",
    "generating_statistics",
    "tagging_considerations",
)

RAG_TASK_ID_PREFIX = "project-rag"


def project_rag_task_id(project_rag_id: int) -> str:
    """Return the deterministic Celery task id for a ProjectRAG run."""
    return f"{RAG_TASK_ID_PREFIX}-{project_rag_id}"
