import json
import logging
import os
import time

from pathlib import Path
from typing import Any, Dict, Generator, Tuple

import typer

from elasticsearch import Elasticsearch

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = typer.Typer()


class DataReader:
    """
    Helper for reading large JSONL data files.

    Attributes
    ----------
    file_path : Path
        The path to the file to be read.

    Methods
    -------
    read_data() -> Generator[Tuple[int, Dict[str, Any]], None, None]
        Reads data from a JSONL file and yields each line as a dictionary.
    """

    SUPPORTED_EXTENSIONS = ["jsonl", "json"]

    def __init__(self, file_path: str) -> None:
        """
        Initialize DataReader with the specified file path.

        Parameters
        ----------
        file_path : str
            The path to the file to be read.
        """
        if not Path(file_path).is_file():
            raise FileNotFoundError(f"File {file_path} does not exist.")
        self.file_path = Path(file_path)

    def _read_jsonl_lines(
        self,
    ) -> Generator[Tuple[int, Dict[str, Any]], None, None]:
        """
        Read lines from a JSONL file and yields each line as a dictionary.

        Yields
        ------
        Tuple[int, Dict[str, Any]]
            The line number and the parsed JSON object for each line.
        """
        with open(self.file_path, "r", encoding="utf-8") as f:
            for line_number, line in enumerate(f):
                try:
                    json_obj = json.loads(line.strip())
                    yield line_number, json_obj
                except Exception as e:
                    logger.error(f"Failed to parse line {line_number}: {e}")
                    raise e

    def read_data(self) -> Generator[Tuple[int, Dict[str, Any]], None, None]:
        """
        Read data from the file and yields each line as a dictionary.

        Returns
        -------
        Generator[Tuple[int, Dict[str, Any]], None, None]
            Yields line number and the corresponding dictionary object.

        Raises
        ------
        NotImplementedError
            If the file extension is not supported.
        """
        if self.file_path.suffix in [".jsonl", ".json"]:
            return self._read_jsonl_lines()
        else:
            raise NotImplementedError(
                f"Unsupported file extension {self.file_path.suffix}. "
                f"Supported extensions: {self.SUPPORTED_EXTENSIONS}"
            )


class DataLoader:
    """
    Utility for loading data into an Elasticsearch index.

    Attributes
    ----------
    reader : DataReader
        An instance of DataReader to read the data from the file.

    Methods
    -------
    load_into_es(es_client: Elasticsearch, index_name: str, op_type: str = 'index') -> None
        Loads data into the specified Elasticsearch index.
    """

    def __init__(self, reader: DataReader) -> None:
        """
        Initialize the DataLoader with the given DataReader instance.

        Parameters
        ----------
        reader : DataReader
            An instance of DataReader to read the data from the file.
        """
        self.reader = reader

    def load_into_es(
        self, es_client: Elasticsearch, index_name: str, op_type: str = "index"
    ) -> None:
        """
        Load data into an Elasticsearch index.

        Parameters
        ----------
        es_client : Elasticsearch
            An instance of the Elasticsearch client.
        index_name : str
            The name of the Elasticsearch index where data will be loaded.
        op_type : str, optional
            Operation type for indexing in Elasticsearch. Set to "create" to only insert new documents.
            Default is "index", which updates existing documents with the same id.

        Raises
        ------
        RuntimeError
            If an error occurs during data loading, with a detailed error message including the line number.
        """
        count = 0
        overwritten = 0
        missing_documents = []
        duplicate_documents = []
        total_documents_in_file = 0

        # Count total documents in the file
        for _ in self.reader.read_data():
            total_documents_in_file += 1

        logger.info(f"Total documents in the file: {total_documents_in_file}")

        for line, document in self.reader.read_data():
            document_id = document.get("id")

            if not document_id:
                missing_documents.append((line, document))
                logger.error(f"Document on line {line} is missing 'id'.")
                continue

            try:
                response = es_client.index(
                    index=index_name,
                    document=document,
                    id=document_id,
                    op_type=op_type,
                )

                # Check if the document was created or updated
                if response.get("result") == "created":
                    count += 1
                elif response.get("result") == "updated":
                    overwritten += 1
                    duplicate_documents.append(document_id)

                logger.info(
                    f"Document ID: {document_id} successfully indexed at line {line}."
                )

            except Exception as e:
                logger.exception(
                    f"Error indexing document at line {line}: {e}"
                )
                raise RuntimeError(
                    f"Error processing record at line {line}: {e}"
                ) from e

        logger.info(f"Total created documents: {count}")
        logger.info(f"Total overwritten (updated) documents: {overwritten}")
        logger.info(f"Total documents in the file: {total_documents_in_file}")
        logger.info(
            f"Total indexed documents (created or updated): {count + overwritten}"
        )

        if missing_documents:
            logger.warning(
                f"Missing data in {len(missing_documents)} records."
            )

        if duplicate_documents:
            logger.warning(f"Duplicate documents found: {duplicate_documents}")

        # Check if total indexed documents match total documents in the file
        if (count + overwritten) != total_documents_in_file:
            logger.warning(
                f"Mismatch in total documents. File: {total_documents_in_file}, Indexed: {count + overwritten}"
            )


def is_cluster_ready(es_client: Elasticsearch) -> bool:
    """
    Check if the Elasticsearch cluster is ready.

    Parameters
    ----------
    es_client : Elasticsearch
        An instance of the Elasticsearch client.

    Returns
    -------
    bool
        True if the cluster is in "green" or "yellow" state, False otherwise.
    """
    try:
        health = es_client.cluster.health()
        logger.info(f"Cluster Health: {health}")
        return health["status"] in ["green", "yellow"]
    except Exception as e:
        logger.error(f"Failed to retrieve cluster health due to: {e}")
        return False


@app.command()
def load_data(
    index_name: str = typer.Argument(
        ..., help="Name of the Elasticsearch index to load data into"
    ),
    json_path: Path = typer.Option(
        None, "--json-path", "-j", help="Path to the JSON file"
    ),
    prepare_jsonl: Path = typer.Option(
        None,
        "--prepare-jsonl",
        "-p",
        help="Whether to parse and prepare a new JSON file",
    ),
) -> None:
    """
    Load data into an Elasticsearch index. Optionally prepares the JSONL file before loading.

    Parameters
    ----------
    index_name : str
        Name of the Elasticsearch index to load data into.
    json_path : Path
        Path to the JSON file to be loaded.
    prepare_jsonl : Path
        Path to the prepared JSON file if preparation is needed.
    """

    DATA_DIR = Path("/opt/data/json_raw")
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    ES_HOST = os.getenv("ES_HOST_URL", "http://localhost:9200")
    ES_USER = os.getenv("ES_USER", "elastic")
    ES_PASSWORD = os.getenv("ES_PASSWORD", "newpasswd")

    es_client = Elasticsearch(
        [ES_HOST], basic_auth=(ES_USER, ES_PASSWORD), verify_certs=False
    )

    max_retries = 10
    attempts = 0
    while not is_cluster_ready(es_client) and attempts < max_retries:
        logger.info("Waiting for the cluster to become ready...")
        time.sleep(30)
        attempts += 1

    if attempts == max_retries:
        logger.error("Max retries reached. Cluster is not ready. Exiting.")
        raise typer.Exit(code=1)

    if not json_path.exists():
        logger.error(
            f"JSONL file not found at {json_path}. Please provide a valid file path."
        )
        raise typer.Exit(code=1)

    if prepare_jsonl:
        logger.info("Starting JSONL parsing and export...")
        reader = DataReader(file_path=json_path)
        data_loader = DataLoader(reader)
        data_loader.load_into_jsonl_file(export_path=prepare_jsonl)
        logger.info("JSONL file prepared.")

    reader = DataReader(file_path=json_path)
    data_loader = DataLoader(reader)
    data_loader.load_into_es(es_client=es_client, index_name=index_name)

    logger.info("Data loaded into Elasticsearch successfully!")


if __name__ == "__main__":
    app()
