# New command to extract mineur majeur

import logging
import time

from datetime import datetime
from pathlib import Path

import joblib

from django.core.management.base import BaseCommand
from joblib import Parallel, delayed
from rago.extensions.cache import CacheFile

from literev.libs.collectors import ElasticSearchCollector

from .extract_mineur_majeur_utils import (
    _get_sentences,
    classify_chunks_llm,
    materialize_classification,
    mm_cache_key,
    normalize_text,
    openai_llm_call,
)

CHAMBERS_NAME = ["penal_court", "civil_court", "administrative_court"]
LLM_MODEL = "gpt-4.1-mini"
ENGINE_NAME = "openai"
TMP_DIR = Path("/tmp") / "rago"
TMP_DIR.mkdir(parents=True, exist_ok=True)
CACHE_FILE = CacheFile(target_dir=TMP_DIR / "documents")


def extract_mineur_majeur(document):
    doc_id = getattr(document, "doc_id", "")
    document_text = getattr(document, "document_text", "")

    if not doc_id:
        logging.info("There is no doc_id")
        procedure_type = getattr(document, "procedure_type", "")
        decision_type = getattr(document, "decision_type", "")
        logging.info(
            f"procedure_type: {procedure_type}, decision type: {decision_type}"
        )
        return
    try:
        # check if the doc has been processed
        cache_document_key = mm_cache_key(doc_id, ENGINE_NAME)
        print("-----------------------")
        print(cache_document_key)
        print(CACHE_FILE)
        print(CACHE_FILE.load(cache_document_key))
        if CACHE_FILE.load(cache_document_key):
            logging.info(f"skipping doc_id: {doc_id} because is cached")
            return

        # Here we extract sentences
        document_text = normalize_text(document_text)
        chunks = _get_sentences(document_text)

        logging.debug(f"[Doc {doc_id}] sentences={len(chunks)}")

        majeures: list[str] = []
        mineures: list[str] = []

        clf = classify_chunks_llm(chunks, openai_llm_call)
        majeures, mineures = materialize_classification(
            clf, chunks, order="document"
        )

        logging.debug(
            f"[Doc {doc_id}] majeures={len(majeures)} mineures={len(mineures)}"
        )

        aggregated = {
            "doc_id": doc_id,
            "Majeures": majeures,
            "Mineures": mineures,
        }

        CACHE_FILE.save(cache_document_key, aggregated)

    except Exception as e:
        logging.error(f"An error has ocurred {e}")
        logging.info(f"document failed to extract mineur and majeur {doc_id}")
        # save in cache failed extracting chunks
        aggregated = {
            "doc_id": doc_id,
            "Majeures": [],
            "Mineures": [],
        }

        CACHE_FILE.save(cache_document_key, aggregated)


class Command(BaseCommand):
    help = "Extract mineur and majeur from documents"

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
            default=2,
        )

    def handle(
        self, *args, **options
    ) -> None:  # removed *args: Any, **options: Any because linter
        index_name = options["index_name"]

        start_time = time.time()

        if index_name == "test":
            max_workers = 2
            start_date = datetime(2023, 12, 1)
            end_date = datetime(2024, 12, 31)

            search_query = "police AND fils"

            collector = ElasticSearchCollector(
                index_name="administrative_court"
            )

            documents = collector.collect_documents(
                search_query, start_date, end_date
            )
            logging.info(f"Document to process {len(documents)}")
        else:
            if index_name not in CHAMBERS_NAME:
                logging.error(
                    f"index_name must be one of the following: {CHAMBERS_NAME}"
                )
                raise

            max_workers = int(options["max_workers"])

            if max_workers > 8:
                logging.error("Please provide a smaller max-workers")
                raise

            collector = ElasticSearchCollector(index_name=index_name)
            documents = collector.collect_all_documents()
            logging.info(f"Document to process {len(documents)}")

        try:
            if not documents:
                logging.error("No documents to proccess.")
                raise

            with joblib.parallel_backend("threading", n_jobs=max_workers):
                Parallel()(
                    [
                        delayed(extract_mineur_majeur)(document)
                        for document in documents
                    ]
                )

        except Exception as e:
            logging.error(f"Chunking failed {e}")

        end_time = time.time()

        total_time = (end_time - start_time) / 60

        logging.info(f"Elapsed time {total_time} min")
