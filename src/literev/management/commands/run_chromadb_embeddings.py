import logging

import joblib

from chromadb import PersistentClient
from django.conf import settings
from django.core.management.base import BaseCommand
from joblib import Parallel, delayed
from openai import OpenAI
from rago.extensions.cache import CacheFile

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)

CACHE_DIR = settings.LITEREV_CACHE_DIR
CACHE_DIR.mkdir(parents=True, exist_ok=True)

CACHE_CHUNKS = CacheFile(target_dir=CACHE_DIR / "chunks")

OPENAI_API_KEY = settings.OPENAI_API_KEY
EMBEDDING_MODEL = "text-embedding-3-small"
CHAT_MODEL = "gpt-4.1-mini"


CHROMA_DIR = CACHE_DIR / "chroma_db"

CHAMBERS_NAME = ["penal_court", "civil_court", "administrative_court"]
ENGINE = "openai"
# set the number of workers
MAX_WORKERS = 8


openai_client = OpenAI(api_key=OPENAI_API_KEY)
chroma = PersistentClient(path=CHROMA_DIR)


def embedd_chunks(chunks):
    vectors = []
    for chunk in chunks:
        resp = openai_client.embeddings.create(
            model=EMBEDDING_MODEL, input=[chunk]
        )
        vectors.extend([d.embedding for d in resp.data])

    return vectors


def load_mineures(document_id):
    key = f"classified_doc_{ENGINE}_{document_id}"
    data = CACHE_CHUNKS.load(key)

    if not data:
        logging.info(f"There is chunks for document: {document_id}")
        return None

    return data.get("Mineures", [])


def upsert_document_chunks(document_id, collection):
    chunks = load_mineures(str(document_id))

    if not chunks:
        logging.info(f"No chunks for document_id: {document_id}")
        return

    embeddings = embedd_chunks(chunks)

    n_chunks = len(chunks)
    ids = [f"{document_id}::chunk:{index}" for index in range(n_chunks)]
    metadatas = [
        {
            "document_id": document_id,
            "chunk_index": index,
            # check if needed court name
        }
        for index in range(n_chunks)
    ]

    collection.upsert(
        ids=ids, embeddings=embeddings, documents=chunks, medadatas=metadatas
    )

    logging.info(f"Upserted {n_chunks} chunks for document_id={document_id}")


class Command(BaseCommand):
    help = "Load mineurs chunks to embedd into chromadb"

    def add_arguments(self, parser):
        parser.add_argument(
            "--collection-name",
            type=str,
            required=False,
            help="collection of ids name",
            default="test",
        )
        parser.add_argument(
            "--max-workers",
            type=str,
            required=False,
            help="How many threads should work in parallel.",
            default=2,
        )

    def handle(self, *args, **options):
        COLLECTION_NAME = options.get("collection_name", "test")
        collection = chroma.get_or_create_collection(name=COLLECTION_NAME)

        collection_ids = COLLECTION_NAME + "ids"

        with open(collection_ids, "r") as f:
            documents_ids = f.readlines()

        try:
            with joblib.parallel_backend("threading", n_jobs=MAX_WORKERS):
                Parallel()(
                    [
                        delayed(upsert_document_chunks)(
                            document_id, collection
                        )
                        for document_id in documents_ids
                    ]
                )
        except Exception as e:
            logging.error(
                f"An critical error occurred during the process: {e}",
                exc_info=True,
            )
            raise
