"""Test RAG classification builder."""

from __future__ import annotations

import os

from typing import Any, Dict

import pytest

from django.conf import settings

from literev.libs.rag_pdf import DocumentCache, RAGClassificationBuilder
from literev.models import Document, Project


@pytest.fixture
def project(db) -> Project:
    return Project.objects.create(name="RAG Test Project")


@pytest.fixture
def builder(monkeypatch, tmp_path) -> RAGClassificationBuilder:
    # Isolate cache into a temp dir so tests don't write to prod paths
    monkeypatch.setenv("LITEREV_CACHE_DIR", str(tmp_path))
    return RAGClassificationBuilder()


@pytest.fixture
def short_doc(db, project: Project) -> Document:
    # Small EN DROIT section
    txt = (
        "FAITS\nLe père n'a pas versé la pension.\n\n"
        "EN DROIT\nSelon l'article 371-2 du Code civil, "
        "chacun des parents contribue à l'entretien et à l'éducation des enfants. "
        "En l'espèce, les paiements ont cessé en janvier 2024.\n"
        "Le juge peut fixer une contribution en tenant compte des ressources et des besoins.\n"
    )
    return Document.objects.create(
        project=project,
        procedure_type="ProcTest",
        raw_document_id=None,  # force fallback to builder._safe_raw_key(..., id)
        raw_document_text=txt,
    )


@pytest.fixture
def long_doc(db, project: Project) -> Document:
    # Large EN DROIT section
    droit = (
        "EN DROIT\n"
        "La règle de droit impose l'obligation alimentaire. "
        "Chaque parent doit contribuer en fonction de ses ressources. "
        "Le juge apprécie au regard des éléments chiffrés et des besoins concrets.\n"
    )
    txt = "FAITS\nHistorique factuel...\n\n" + (droit * 250)
    return Document.objects.create(
        project=project,
        procedure_type="ProcLong",
        raw_document_id="GENEVA-808081",
        raw_document_text=txt,
    )


# Skip networked tests if no API key
requires_openai = pytest.mark.skipif(
    not getattr(settings, "OPENAI_API_KEY", "")
    and not os.environ.get("OPENAI_API_KEY"),
    reason="OPENAI_API_KEY not configured; skipping live classification tests.",
)


def test_safe_raw_key_formats(
    builder: RAGClassificationBuilder, db, project: Project
):
    doc = Document.objects.create(
        project=project, procedure_type="P", raw_document_text="x"
    )
    assert builder._safe_raw_key(None, doc.id) == f"doc_{doc.id}"
    assert builder._safe_raw_key("ABC-123", doc.id) == "ABC-123"
    assert builder._safe_raw_key("  ", doc.id) == f"doc_{doc.id}"


def test_normalize_field_to_list_and_invalid(
    builder: RAGClassificationBuilder,
):
    assert builder.normalize_field_to_list(None) == []
    assert builder.normalize_field_to_list("A") == ["A"]
    assert builder.normalize_field_to_list([" A ", "", "B"]) == ["A", "B"]
    # invalid answers should be caught
    assert builder.is_invalid_list([]) is True
    assert builder.is_invalid_list(["", "Réponse non disponible"]) is True
    assert builder.is_invalid_list(["Quelque chose"]) is False


def test_document_cache_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setenv("LITEREV_CACHE_DIR", str(tmp_path))
    cache = DocumentCache()
    payload: Dict[str, Any] = {
        "raw_document_id": "80801",
        "results": [{"majeures": ["R1"], "mineures": ["F1", "F2"]}],
    }
    engine = "openai"
    cache.save("80801", engine, payload)
    loaded = cache.load("80801", engine)
    assert loaded == payload


def test_load_or_classify_document_cache_hit(
    builder: RAGClassificationBuilder, db, project: Project
):
    doc = Document.objects.create(
        project=project,
        procedure_type="ProcZ",
        raw_document_id="80801",
        raw_document_text="EN DROIT\n(x)",
    )
    raw_key = builder._safe_raw_key(doc.raw_document_id, doc.id)
    primed = {
        "raw_document_id": raw_key,
        "results": [{"majeures": ["R"], "mineures": ["F"]}],
    }
    builder.cache.save(raw_key, "openai", primed)

    loaded = builder.load_or_classify_document(doc, engine="openai")
    assert loaded == primed


@requires_openai
@pytest.mark.flaky(reruns=2, rerun_except="AssertionError")
@pytest.mark.django_db
def test_classify_whole_section_path(
    builder: RAGClassificationBuilder, short_doc: Document
):
    engine = "openai"
    aggregated = builder.classify_document_minor_major(
        short_doc, engine=engine
    )

    raw_key = builder._safe_raw_key(short_doc.raw_document_id, short_doc.id)
    # Payload should carry the raw key (not the cache key prefix)
    assert aggregated.get("raw_document_id") == raw_key
    assert "results" in aggregated

    # Verify it was persisted under the cache key
    cache_key = f"classify_doc_{raw_key}_{engine}"
    cache_file = builder.cache._document_cache()
    cached = cache_file.load(cache_key)
    assert cached is not None
    assert cached.get("raw_document_id") == raw_key


@requires_openai
@pytest.mark.flaky(reruns=2, rerun_except="AssertionError")
@pytest.mark.django_db
def test_classify_slice_fallback_path(
    builder: RAGClassificationBuilder, long_doc: Document
):
    engine = "openai"
    aggregated = builder.classify_document_minor_major(long_doc, engine=engine)

    raw_key = builder._safe_raw_key(long_doc.raw_document_id, long_doc.id)
    assert aggregated.get("raw_document_id") == raw_key
    assert "results" in aggregated

    # Ensure cache entry exists with the correct key format
    cache_key = f"classify_doc_{raw_key}_{engine}"
    cache_file = builder.cache._document_cache()
    cached = cache_file.load(cache_key)
    assert cached is not None
    assert cached.get("raw_document_id") == raw_key

    # And calling again should hit cache
    cached_again = builder.load_or_classify_document(long_doc, engine=engine)
    assert cached_again is not None
    assert cached_again.get("raw_document_id") == raw_key
