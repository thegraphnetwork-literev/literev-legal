import logging
import os
import time

from pathlib import Path

import typer

from elasticsearch import Elasticsearch

from literev.libs.etl import DataLoader, DataReader

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create Typer app
app = typer.Typer()


# Function to check cluster health
def is_cluster_ready(es_client):
    try:
        health = es_client.cluster.health()
        logger.info(f"Cluster Health: {health}")
        return health["status"] in ["green", "yellow"]
    except Exception as e:
        logger.error(f"Failed to retrieve cluster health due to: {e}")
        return False


@app.command()
def load_data(
    index_name: str = typer.Option(
        None,
        "--index-name",
        "-i",
        help="Name of the Elasticsearch index to load data into",
    ),
    json_path: Path = typer.Option(
        None, "--json-path", "-j", help="Path to the JSONL file"
    ),
    prepare_jsonl: Path = typer.Option(
        None,
        "--prepare-jsonl",
        "-p",
        help="Whether to parse and prepare a new JSONL file",
    ),
):
    """
    Loads data into an Elasticsearch index. Optionally prepares the JSONL file before loading.
    """

    # Paths and directory
    DATA_DIR = Path("/opt/data/json_raw")
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Elasticsearch configuration
    ES_HOST = os.getenv("ES_HOST_URL", "http://localhost:9200")
    ES_USER = os.getenv("ES_USER", "elastic")
    ES_PASSWORD = os.getenv("ES_PASSWORD", "newpassword")

    # Initialize Elasticsearch client
    es_client = Elasticsearch(
        [ES_HOST],
        basic_auth=(ES_USER, ES_PASSWORD),
        verify_certs=False,
    )

    # Wait for the Elasticsearch cluster to be ready
    max_retries = 10
    attempts = 0
    while not is_cluster_ready(es_client) and attempts < max_retries:
        logger.info("Waiting for the cluster to become ready...")
        time.sleep(30)
        attempts += 1

    if attempts == max_retries:
        logger.error("Max retries reached. Cluster is not ready. Exiting.")
        raise typer.Exit(code=1)

    # Verify the existence of the raw JSONL file
    if json_path:
        RAW_JSONL_PATH = json_path

    if not RAW_JSONL_PATH.exists():
        logger.error(
            f"JSONL file not found at {RAW_JSONL_PATH}. Please provide a valid file path."
        )
        raise typer.Exit(code=1)

    # Prepare JSONL file if necessary
    if prepare_jsonl:
        logger.info("Starting JSONL parsing and export...")
        reader = DataReader(file_path=RAW_JSONL_PATH)
        data_loader = DataLoader(reader)
        data_loader.load_into_es(es_client=es_client, index_name=index_name)
        logger.info("JSONL file prepared.")

    # Load data into Elasticsearch
    if prepare_jsonl.exists():
        reader = DataReader(file_path=prepare_jsonl)
        data_loader = DataLoader(reader)
        data_loader.load_into_es(es_client=es_client, index_name=index_name)
        logger.info("Data loaded into Elasticsearch successfully!")


if __name__ == "__main__":
    app()
