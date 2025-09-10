import logging
import time

from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand
from rago.extensions.cache import CacheFile

from literev.libs.collectors import ElasticSearchCollector

from .extract_majeur_and_mineur_chunks import (
    _log_results,
    _process_documents_with_threadpool,
)

CHAMBERS_NAME = ["penal_court", "civil_court", "administrative_court"]

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200

#! THE SAME EMBEDDING MODEL NEEDS TO BE USED ACROSS LITEREV
EMBEDDING_MODEL = (
    "mxbai-embed-large:latest"  # "nomic-embed-text" #suggested model
)

CACHE_DIR = settings.LITEREV_CACHE_DIR / "rago"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

MAX_WORKERS = 2

CACHE_FILE = CacheFile(target_dir=CACHE_DIR / "documents")


logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)

ENGINE = "openai"  # change it to hactar

MODEL_CFG = {
    "openai": {
        "provider": "openai",
        "chat": "gpt-4o-mini",
        "embed": "text-embedding-ada-002",
    },
    "hactar-mistral": {
        "provider": "hactar",
        "chat": "mistral-small3.1:24b",
        "embed": "mxbai-embed-large:latest",
    },
}


class Command(BaseCommand):
    help = "Extract mineur and majeur chunks for given corpus"

    def add_arguments(self, parser):
        parser.add_argument(
            "--max-workers",
            type=str,
            required=False,
            help="How many threads should work in parallel.",
            default=2,
        )

    def handle(self, *args, **options):
        index_name = options.get("index_name", "administrative_court")
        engine = ENGINE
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

        try:
            logging.info(
                f"Collecting all documents from corpus: {collector.index_name} ..."
            )
            start_date = datetime(2023, 12, 1)
            end_date = datetime(2024, 12, 31)

            search_query = "police AND fils"

            # TODO: Update index name to "administrative_court"
            collector = ElasticSearchCollector(index_name=index_name)

            documents = collector.collect_documents(
                search_query, start_date, end_date
            )

            logging.info(f"Total documents to process: {len(documents)}")

            if not documents:
                logging.info("No documents found to process.")
                return

            start_time = time.time()
            results = _process_documents_with_threadpool(
                documents, engine, MAX_WORKERS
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
