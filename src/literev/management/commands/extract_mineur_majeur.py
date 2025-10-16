# New command to extract mineur majeur

import json
import logging
import time

from datetime import datetime

import joblib

from django.conf import settings
from django.core.management.base import BaseCommand
from joblib import Parallel, delayed

from literev.libs.collectors import ElasticSearchCollector

from .extract_mineur_majeur_utils import (
    classify_decision,
    get_filename,
)

CACHE_DIR = settings.LITEREV_CACHE_DIR
CACHE_DIR.mkdir(parents=True, exist_ok=True)

CACHE_STRUCTURED_DOCUMENTS = CACHE_DIR / "structured_data_documents"
CACHE_STRUCTURED_DOCUMENTS.mkdir(parents=True, exist_ok=True)

CHAMBERS_NAME = [
    "penal_court",
    "civil_court",
    "administrative_court",
    "chambre_penale",
]
LLM_MODEL = "gpt-4.1-mini"
ENGINE_NAME = "openai"


logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)


def custom_log(message):
    with open(CACHE_DIR / "chunking_logs.txt", "a") as f:
        f.write(message)


def extract_mineur_majeur(document):
    doc_id = getattr(document, "doc_id", "")
    document_text = getattr(document, "document_text", "")
    decision_type = getattr(document, "decision_type", "")
    decision_date = getattr(document, "decision_date", "")
    chamber = getattr(document, "chamber", "")

    if not doc_id:
        logging.info("There is no doc_id")
        procedure_type = getattr(document, "procedure_type", "")
        logging.info(
            f"procedure_type: {procedure_type}, decision type: {decision_type}"
        )
        return

    if not decision_type:
        logging.info("There is no decision type code")
        procedure_type = getattr(document, "procedure_type", "")
        logging.info(
            f"document id: {doc_id}, procedure_type: {procedure_type}, decision type: {decision_type}"
        )
        return

    try:
        # check if the doc has been processed
        document_filename = get_filename(decision_type)
        document_path = CACHE_STRUCTURED_DOCUMENTS / document_filename

        if document_path.is_file():
            logging.info(
                f"skipping doc_id: {doc_id} with decision type:  because is cached"
            )
            return

        struct_json_doc = classify_decision(document_text)

        output = {
            "metadata": {
                "date": decision_date,
                "id": doc_id,
                "numero": decision_type,
                "chamber": chamber,
            },
            "structured_sentences": struct_json_doc,
        }

        logging.info(f"Extracted chunks for [Doc {doc_id} {decision_type}]")

        with open(document_path, "w", encoding="utf-8") as f:
            json.dump(output, f, ensure_ascii=False, indent=2)

    except Exception as e:
        logging.error(f"An error has ocurred {e}")
        logging.info(f"document failed to extract mineur and majeur {doc_id}")
        custom_log(
            f"\nAn error has ocurred {e} \ndocument failed to extract mineur and majeur {doc_id}"
        )
        # save in cache failed extracting chunks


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
            custom_log(f"\n---------------- Logs for {index_name}")
            custom_log(f"Document to process {len(documents)}")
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
            custom_log(f"\n---------------- Logs for {index_name}")
            custom_log(f"Document to process {len(documents)}")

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
        custom_log(f"\nElapsed time {total_time} min")
