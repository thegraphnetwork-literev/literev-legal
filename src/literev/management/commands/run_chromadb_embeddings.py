import json
import logging
import time

import joblib

from chromadb import PersistentClient
from django.conf import settings
from django.core.management.base import BaseCommand
from joblib import Parallel, delayed
from openai import OpenAI

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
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
    "test",
]

OPENAI_API_KEY = settings.OPENAI_API_KEY
EMBEDDING_MODEL = "text-embedding-3-large"
CHAT_MODEL = "gpt-4.1-mini"

CHROMA_DIR = CACHE_DIR / "chroma_db"

ENGINE = "openai"
# set the number of workers

openai_client = OpenAI(api_key=OPENAI_API_KEY)
chroma = PersistentClient(path=CHROMA_DIR)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)


def embedd_sentences(chunks):
    vectors = []
    for chunk in chunks:
        resp = openai_client.embeddings.create(
            model=EMBEDDING_MODEL, input=[chunk]
        )
        vectors.extend([d.embedding for d in resp.data])

    return vectors


def upsert_document_chunks(document, collection):
    document_id = document["id"]
    embedded_ids = []
    document_texts = []
    metas = []

    if not document_id:
        logging.info(f"There is no id for document in {collection}")
        return

    for section, sentence_list in document["structured_senteces"].items():
        for idx, raw in enumerate(sentence_list):
            text = (raw or "").strip()
            if not text:
                continue
            embedded_sentence_doc_id = f"{document_id}|{section}|{idx}"
            # Check if the record exists
            record = collection.get(ids=[embedded_sentence_doc_id], include=[])
            if record["ids"]:
                logging.info(f"Record exists: {embedded_sentence_doc_id}")
                continue
            embedded_ids.append(embedded_sentence_doc_id)
            document_texts.append(text)
            metas.append(
                {
                    "document_id": document_id,
                    "section": section,
                    "position": idx,
                }
            )
    # document_texts, embedded_ids, metas
    if document_texts:
        embeddings = embedd_sentences(document_texts)

        collection.upsert(
            ids=embedded_ids,
            embeddings=embeddings,
            documents=document_texts,
            medadatas=metas,
        )

        logging.info(
            f"Upserted {len(embedded_ids)} sentences for document_id={document_id}"
        )


class Command(BaseCommand):
    help = "Load mineurs chunks to embedd into chromadb"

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

    def handle(self, *args, **options):
        index_name = options["index_name"]
        max_workers = int(options["max_workers"])

        start_time = time.time()

        collection = chroma.get_or_create_collection(name=index_name)

        documents = []

        for file in CACHE_STRUCTURED_DOCUMENTS.glob(
            f"*{index_name}_structured.json"
        ):
            with open(file, "r", encoding="utf-8") as f:
                doc = json.load(f)
                documents.append(doc)

        logging.info(f"Documents to embbed {len(documents)}")

        try:
            with joblib.parallel_backend("threading", n_jobs=max_workers):
                Parallel()(
                    [
                        delayed(upsert_document_chunks)(document, collection)
                        for document in documents
                    ]
                )
        except Exception as e:
            logging.error(
                f"An critical error occurred during the process: {e}",
                exc_info=True,
            )
            raise

        end_time = time.time()

        logging.info(f"Total time elapsed {(end_time - start_time) / 60} min")
