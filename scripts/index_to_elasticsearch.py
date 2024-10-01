import logging
import os
import time

from pathlib import Path

import typer

from elasticsearch import Elasticsearch

from literev.libs.etl import DataLoader, DataReader

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = typer.Typer()

ES_HOST_URL = os.getenv("ES_HOST_URL", "http://localhost:9200")
ES_USERNAME = os.getenv("ES_USERNAME")
ES_PASSWORD = os.getenv("ES_PASSWORD")

es_client = Elasticsearch(
    [ES_HOST_URL],
    basic_auth=(ES_USERNAME, ES_PASSWORD),
    verify_certs=False,
)


def is_cluster_ready(es_client, retries=3, delay=30):
    """Check if Elasticsearch cluster is ready."""
    for attempt in range(retries):
        try:
            health = es_client.cluster.health()
            logger.info(f"Cluster Health: {health}")
            if health["status"] in ["green", "yellow"]:
                return True
        except Exception as e:
            logger.error(f"Failed to retrieve cluster health due to: {e}")
        logger.info(f"Retrying... ({attempt+1}/{retries})")
        time.sleep(delay)
    return False


@app.command()
def load_data(
    index_name: str = typer.Option(
        ..., "--index-name", "-i", help="Elasticsearch index to load data into"
    ),
    raw_json: Path = typer.Option(
        ..., "--raw-json", "-r", help="Path to the raw JSON file"
    ),
    final_json: Path = typer.Option(
        None, "--final-json", "-f", help="Path to the parsed JSON file"
    ),
):
    """Load data into an Elasticsearch index. Optionally parse JSON first."""

    if not is_cluster_ready(es_client):
        logger.error("Cluster is not ready. Exiting.")
        raise typer.Exit(code=1)

    if not raw_json.exists():
        logger.error(f"JSON file not found at {raw_json}. Exiting.")
        raise typer.Exit(code=1)

    if final_json and not final_json.exists():
        logger.info("Parsing raw JSON to final JSON...")
        reader = DataReader(file_path=raw_json)
        data_loader = DataLoader(reader)
        data_loader.load_into_json_file(export_path=final_json)
        logger.info(f"JSON file parsed and saved to {final_json}.")
    else:
        final_json = raw_json

    logger.info(f"Loading data into Elasticsearch index: {index_name}")
    reader = DataReader(file_path=final_json)
    data_loader = DataLoader(reader)
    data_loader.load_into_es(es_client=es_client, index_name=index_name)
    logger.info("Data loaded successfully.")


if __name__ == "__main__":
    app()
