import concurrent.futures
import logging
import time

from hashlib import sha256
from http.client import RemoteDisconnected
from typing import Any, Tuple

import backoff
import tiktoken

from django.conf import settings
from django.core.management.base import BaseCommand
from rago.augmented.base import EmbeddingType
from rago.extensions.cache import CacheFile
from requests.exceptions import ConnectionError, RequestException
from tqdm.auto import tqdm  # progress bar
from urllib3.exceptions import IncompleteRead

from literev.libs.collectors import ElasticSearchCollector
from literev.libs.rag_classes import HactarAug
from literev.libs.rag_pdf import prepare_chunks

CHAMBERS_NAME = ["penal_court", "civil_court", "administrative_court"]

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200

#! THE SAME EMBEDDING MODEL NEEDS TO BE USED ACROSS LITEREV
EMBEDDING_MODEL = (
    "mxbai-embed-large:latest"  # "nomic-embed-text" #suggested model
)

MAX_WORKERS = 5
CACHE_DIR = settings.LITEREV_CACHE_DIR / "rago"
MODULE_NAME = "hactar"
AUG_CACHE = CacheFile(target_dir=CACHE_DIR / f"aug_{MODULE_NAME}")


logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)


def count_tokens(text: str) -> int:
    """Count tokens in text using tiktoken."""
    encoding = tiktoken.get_encoding("cl100k_base")
    return len(encoding.encode(text))

def process_document_worker(
    doc: Any, embedder_instance: HactarAug
) -> Tuple[str, bool, str, int, int]:
    """
    Worker function to process a single document in a separate thread.

    Args:
        doc: The document object (assuming it has doc_id and document_text attributes).
        embedder_instance: The shared instance of HactarAug.

    Returns:
        A tuple containing:
        (doc_id, success_status, message, num_chunks, num_tokens)
    """
    doc_id = getattr(doc, "doc_id", "unknown_id")
    try:
        document = extract_after_en_droit(doc.document_text)

        if not document:
            logging.warning(f"Document {doc_id} resulted in zero chunks.")
            return doc_id, True, "Processed (no chunks)", 0, 0

        minuer_chunks, majeur_chunks = get_majeur_mineur_chunks(document)


        save_chunks(minuer_chunks, majeur_chunks, #document_id?
                    )
                    
    except Exception as e:
        logging.error(
            f"Error processing document {doc_id} in worker thread: {e}",
            exc_info=True,
        )
        return doc_id, False, str(e), 0, 0
    
class Command(BaseCommand):
    help = "Extract mineur and majeur chunks for given corpus"

    def add_arguments(self, parser):
        parser.add_argument(
            "--index-name",
            type=str,
            required=True,
            help="The name of the legal chamber to generate embeddings for.",
        )
        parser.add_argument(
            "--max-workers",
            type=str,
            required=False,
            help="How many threads should work in parallel.",
            default=5,
        )

    def handle(self, *args, **options):
        index_name = options["index_name"]
        if index_name not in CHAMBERS_NAME:
            logging.error(
                f"index_name must be one of the following : {CHAMBERS_NAME!s}"
            )
            raise

        MAX_WORKERS = int(options["max_workers"])
        if MAX_WORKERS > 8:
            logging.error("Please provide a smaller max-workers value")
            raise

        collector = ElasticSearchCollector(index_name=index_name)


        # embedder = HactarAug(
        #     api_key=settings.HACTAR_API_KEY,
        #     model_name=EMBEDDING_MODEL,
        #     top_k=5,
        #     cache=AUG_CACHE,
        # )
        try:
            logging.info(
                f"Collecting all documents from corpus: {collector.index_name} ..."
            )
            documents = collector.collect_all_documents()
            logging.info(f"Total documents to process: {len(documents)}")

            if not documents:
                logging.info("No documents found to process.")
                return

            start_time = time.time()
            results = _process_documents_with_threadpool(
                documents, embedder, MAX_WORKERS
            )
            duration = time.time() - start_time

            (
                successful_count,
                chunks_processed,
                tokens_processed,
                failed_docs,
            ) = results
            _log_results(
                duration,
                len(documents),
                successful_count,
                failed_docs,
                chunks_processed,
                tokens_processed,
            )

        except Exception as e:
            logging.error(
                f"An critical error occurred during the process: {e}",
                exc_info=True,
            )
            raise
