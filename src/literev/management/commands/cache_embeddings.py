import logging
import pickle
import faiss
from pathlib import Path
from typing import List, Dict, Any
import numpy as np
from langchain.text_splitter import RecursiveCharacterTextSplitter
import tiktoken
from datetime import datetime

from rago.extensions.cache import CacheFile
from literev.libs.rag_classes import HactarAug
from literev.libs.collectors import ElasticSearchCollector
from django.conf import settings
from django.core.management.base import BaseCommand

from tqdm import tqdm # progress bar
import time
from tenacity import retry, stop_after_attempt, wait_exponential


# Constants
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
EMBEDDING_MODEL = "nomic-embed-text"
BATCH_SIZE = 32


TMP_DIR = Path("/tmp") / "rago"
AUG_CACHE = CacheFile(target_dir=TMP_DIR / "aug")


logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)

def count_tokens(text: str) -> int:
    """Count tokens in text using tiktoken."""
    encoding = tiktoken.get_encoding("cl100k_base")
    return len(encoding.encode(text))

def split_text_into_chunks(text: str) -> list[str]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP
    )
    return splitter.split_text(text)

@retry(
    stop=stop_after_attempt(3),  # Try 3 times
    wait=wait_exponential(multiplier=1, min=4, max=10),  # Wait between 4 and 10 seconds
)
def get_embeddings_with_retry(embedder: HactarAug, chunks: list[str]) -> np.ndarray:
    """Get embeddings with retry logic."""
    try:
        return embedder.get_embedding(chunks)
    except Exception as e:
        logging.warning(f"Embedding generation failed, retrying... Error: {e}")
        raise


class Command(BaseCommand):
    help = "Generate and cache FAISS index for document embeddings"

    def handle(self, *args, **options):
        collector = ElasticSearchCollector(index_name="penal_court")
        embedder = HactarAug(
            api_key=settings.HACTAR_API_KEY,
            model_name=EMBEDDING_MODEL,
            top_k=5,
            cache=AUG_CACHE,
        )
        start_time = datetime(2023, 6, 1)
        end_time = datetime(2024, 1, 1)

        try:
            logging.info(f"Collecting all documents from corpus : {collector.index_name} ...")
            # documents = collector.collect_documents("", start_time, end_time)
            documents = collector.collect_all_documents()
            logging.info(f"total documents : {len(documents)}")
            # documents = documents[:10]

            pbar = tqdm(
                total=len(documents),
                desc="Processing documents",
                ncols=150,  # Fixed width
                leave=True,  # Leave progress bar after completion
                position=0,  # Keep single progress bar
                dynamic_ncols=False  # Fixed width
            )

            failed_docs = []

            for i, doc in enumerate(documents):
                try:
                    chunks = split_text_into_chunks(doc.document_text)
                    num_tokens = count_tokens(''.join(chunks))
                    
                    # Try to get embeddings with retry logic
                    try:
                        get_embeddings_with_retry(embedder, chunks)
                    except Exception as e:
                        logging.error(f"Failed to process doc {doc.doc_id} after retries: {e}")
                        failed_docs.append((doc.doc_id, str(e)))
                        continue

                    pbar.update(1)
                    pbar.set_postfix({
                        'id': doc.doc_id,
                        'chunks': len(chunks),
                        'tokens': num_tokens,
                        'failed': len(failed_docs)
                    }, refresh=False)
                    # print()

                except Exception as e:
                    logging.error(f"Error processing document {doc.doc_id}: {e}")
                    failed_docs.append((doc.doc_id, str(e)))
                    continue

            pbar.close()
            logging.info(f'Processed {len(documents)} documents')
            if failed_docs:
                logging.warning(f'Failed to process {len(failed_docs)} documents:')
                for doc_id, error in failed_docs:
                    logging.warning(f'  - Document {doc_id}: {error}')

        except Exception as e:
            logging.error(f"error during processing: {e}")
            raise
