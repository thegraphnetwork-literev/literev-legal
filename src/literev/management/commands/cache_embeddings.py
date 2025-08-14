from __future__ import annotations

import concurrent.futures as cf
import logging
import time

from dataclasses import dataclass
from hashlib import sha256
from http.client import RemoteDisconnected
from pathlib import Path
from typing import Iterable, Iterator, List, Tuple

import backoff
import tiktoken

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser
from elasticsearch import Elasticsearch, helpers
from rago.augmented import OpenAIAug
from rago.augmented.base import EmbeddingType
from rago.extensions.cache import CacheFile
from requests.exceptions import ConnectionError, RequestException
from tqdm.auto import tqdm
from urllib3.exceptions import IncompleteRead

from literev.libs.rag_classes import HactarAug
from literev.libs.rag_pdf import prepare_chunks

LOGGER = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s — %(levelname)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

CHAMBERS = {"penal_court", "civil_court", "administrative_court"}
EMBEDDING_MODEL = {
    "hactar": "mxbai-embed-large:latest",
    "openai": "text-embedding-ada-002",
}
CACHE_DIR = Path(settings.LITEREV_CACHE_DIR) / "rago"
MAX_WORKERS_DEFAULT = 5


@dataclass(slots=True)
class MetaData:
    doc_id: str
    chamber: str
    document_text: str
    procedure_type: str
    decision_type: str
    decision_date: str
    descriptors: str
    summary: str
    standards: str
    result: str
    es_score: float


def stream_es_documents(
    index_name: str,
    *,
    page_size: int = 100,
) -> Iterator[MetaData]:
    """
    Yield one ``MetaData`` per document from *index_name*.

    Uses ``helpers.scan`` which transparently maintains the scroll context.
    """
    es = Elasticsearch(
        [settings.ES_HOST_URL],
        basic_auth=(settings.ES_USERNAME, settings.ES_PASSWORD),
        verify_certs=settings.ES_SSL_CERTS,
        request_timeout=120,
    )

    query = {"query": {"match_all": {}}}
    scan = helpers.scan(
        es,
        index=index_name,
        query=query,
        size=page_size,
        scroll="15m",
        preserve_order=True,
        raise_on_error=False,
    )

    emitted = 0
    for hit in scan:
        src = hit["_source"]
        text = src.get("document_text") or ""
        if not text:
            continue

        yield MetaData(
            doc_id=src.get("id"),
            chamber=src.get("collector_name", ""),
            document_text=text,
            procedure_type=src.get("procedure_type", ""),
            decision_type=src.get("decision_type", ""),
            decision_date=src.get("decision_date", ""),
            descriptors=src.get("descriptors", ""),
            summary=src.get("summary", ""),
            standards=src.get("standards", ""),
            result=src.get("result", ""),
            es_score=hit.get("_score", 0.0),
        )
        emitted += 1
        if emitted % 1_000 == 0:
            LOGGER.info(f"… streamed {emitted} docs so far")


def _count_tokens(text: str) -> int:
    enc = tiktoken.get_encoding("cl100k_base")
    return len(enc.encode(text))


@backoff.on_exception(
    backoff.expo,
    (RequestException, ConnectionError, RemoteDisconnected, IncompleteRead),
    max_tries=5,
    max_time=300,
    jitter=None,
    logger=LOGGER,
)
def _embed_with_retry(embedder, chunks: List[str]) -> EmbeddingType:  # type: ignore[valid-type]
    """Embed the provided text chunks using the specified embedder.

    Parameters
    ----------
    embedder: The embedding provider instance (HactarAug or OpenAIAug).
    chunks: List of text chunks to embed.

    Returns
    -------
    EmbeddingType: The embedding vectors for the provided chunks.
    """
    return embedder.get_embedding(chunks)


def _embed_document(
    doc,
    *,
    embedder,
    cache: CacheFile,  # type: ignore[valid-type]
) -> Tuple[str, bool, str, int, int]:
    doc_id = getattr(doc, "doc_id", "unknown")
    chunks = prepare_chunks(doc.document_text)

    if not chunks:
        return doc_id, True, "split-empty", 0, 0

    key = sha256("".join(chunks).encode()).hexdigest()
    if cache.load(key) is not None:
        return doc_id, True, "cached", len(chunks), 0

    try:
        vectors = _embed_with_retry(embedder, chunks)
    except Exception as err:  # pragma: no cover
        return doc_id, False, str(err), 0, 0

    cache.save(key, vectors)
    return (
        doc_id,
        True,
        "embedded",
        len(chunks),
        _count_tokens("".join(chunks)),
    )


def _process_documents_with_threadpool(
    docs: Iterable,
    *,
    embedder,
    cache: CacheFile,
    max_workers: int = MAX_WORKERS_DEFAULT,
) -> Tuple[int, int, int, list]:
    succeeded = chunks_total = tokens_total = 0
    failed: list[Tuple[str, str]] = []

    with (
        tqdm(total=len(docs), desc="Embedding", ncols=120) as bar,
        cf.ThreadPoolExecutor(max_workers=max_workers) as pool,
    ):
        fut_to_id = {
            pool.submit(
                _embed_document, d, embedder=embedder, cache=cache
            ): getattr(d, "doc_id", "unknown")
            for d in docs
        }
        for fut in cf.as_completed(fut_to_id):
            doc_id, ok, msg, n_chunks, n_tokens = fut.result()
            if ok:
                succeeded += 1
                chunks_total += n_chunks
                tokens_total += n_tokens
            else:
                failed.append((doc_id, msg))
            bar.update(1)
            bar.set_postfix(failed=len(failed), last=doc_id)

    return succeeded, chunks_total, tokens_total, failed


class Command(BaseCommand):
    """Populate the local embedding cache.

    Example
    -------
    python manage.py cache_embeddings --index penal_court --provider openai
    """

    help = "Pre-compute and store embedding vectors for every document in an ES index."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--index",
            required=True,
            help=f"Target ES index ({', '.join(sorted(CHAMBERS))})",
        )
        parser.add_argument(
            "--provider",
            choices=("hactar", "openai"),
            default="hactar" if settings.USE_HACTAR_LLM else "openai",
            help="Embedding backend",
        )
        parser.add_argument(
            "--max-workers",
            type=int,
            default=MAX_WORKERS_DEFAULT,
            help="Parallel threads (≤8 ideal)",
        )

    def handle(self, *args, **opts):
        index: str = opts["index"]
        provider: str = opts["provider"]
        workers: int = opts["max_workers"]

        if index not in CHAMBERS:
            raise SystemExit(
                self.style.ERROR(
                    f"--index must be one of {', '.join(sorted(CHAMBERS))}"
                )
            )

        cache = CacheFile(CACHE_DIR / f"aug_{provider}")
        model_name = EMBEDDING_MODEL[provider]

        embedder_cls = HactarAug if provider == "hactar" else OpenAIAug
        embedder = embedder_cls(
            api_key=settings.HACTAR_API_KEY
            if provider == "hactar"
            else settings.OPENAI_API_KEY,
            model_name=model_name,
            top_k=5,
            cache=cache,
        )

        try:
            LOGGER.info(f"Streaming documents from ES index '{index}' …")
            docs = list(stream_es_documents(index))
            LOGGER.info(f"→ {len(docs)} documents streamed")
        except Exception as exc:  # pragma: no cover
            LOGGER.exception(f"Elasticsearch streaming failed: {exc}")
            return

        LOGGER.info(f"→ {len(docs)} documents")
        if not docs:
            return

        t0 = time.time()
        success_count, n_chunks, n_tokens, failed = (
            _process_documents_with_threadpool(
                docs, embedder=embedder, cache=cache, max_workers=workers
            )
        )

        elapsed = time.time() - t0

        LOGGER.info(
            f"{success_count}/{len(docs)} docs — {n_chunks} chunks — {n_tokens} tokens — {elapsed:.1f}s"
        )

        if failed:
            LOGGER.warning(f"{len(failed)} failures (showing 5): {failed[:5]}")
