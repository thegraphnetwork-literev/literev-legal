from __future__ import annotations

import datetime
import json
import logging

from dataclasses import dataclass

from django.conf import settings
from elasticsearch import Elasticsearch

from literev.libs.parsing import process_search_query_elasticsearch


@dataclass
class MetaData:
    """
    A data class for storing metadata of a document, with attributes adjusted to French terms.

    This class encapsulates all relevant information needed to process and display documents,
    matching the provided French terms to their corresponding metadata aspects.

    Attributes
    ----------
    doc_id : str
        Unique identifier for the document. Corresponds to "id".
    document_text : str
        The full text of the document. Corresponds to "document_text".
    procedure_type : str
        The type of procedure that the document relates to. Corresponds to "procedure".
    decision_type : str
        The type of decision made in the document. Corresponds to "decision".
    decision_date : str
        The date the decision was made, in ISO format (YYYY-MM-DD). Corresponds to "datedecision" and "dt_decision".
    descriptors : str
        Descriptors or keywords associated with the document. Corresponds to "descripteurs".
    summary : str
        A summary of the document's content. Corresponds to "resume".
    standards : str
        Standards mentioned or applied within the document. Corresponds to "normes".
    result : str
        The outcome or result described in the document. Corresponds to "resultat".
    """

    doc_id: str  # id
    chamber: str  # coll_nom
    document_text: str  # document_text
    document_html_text: str  # html version of document text
    procedure_type: str  # procedure
    decision_type: str  # decision
    decision_date: str  # datedecision, dt_decision
    descriptors: str  # descripteurs
    summary: str  # resume
    standards: str  # normes
    result: str  # resultat
    es_score: float  # elastic search score given by _score field
    record_key: str  # unique id for every document


class ElasticSearchCollector:
    """Implements all essential methods for collecting data from Elasticsearch sources."""

    es: Elasticsearch
    ES_PAGE_SIZE: int = 1000
    ES_SLICES: int = 1
    index_name: str = ""

    def __init__(self, index_name: str) -> None:
        """
        Initializes the ElasticSearchCollector with the specified index name.

        Parameters
        ----------
        index_name : str
            The name of the Elasticsearch index to be used for collecting data.
        """
        self.index_name = index_name
        self.es = Elasticsearch(
            [settings.ES_HOST_URL],
            basic_auth=(settings.ES_USERNAME, settings.ES_PASSWORD),
            verify_certs=settings.ES_SSL_CERTS,
        )

    def collect_documents(
        self,
        search: str,
        date_begin: datetime.date,
        date_end: datetime.date,
        es_query: str,
    ) -> list[MetaData]:
        """Retrieve articles based on the provided search parameters."""
        if es_query:
            try:
                created_es_query = json.loads(es_query)
                date_from = date_begin.strftime("%Y-%m-%d")
                date_to = date_end.strftime("%Y-%m-%d")
                created_es_query["query"]["bool"]["filter"] = [
                    {
                        "range": {
                            "decision_date": {"gte": date_from, "lte": date_to}
                        }
                    }
                ]
            except Exception as e:
                logging.info(f"Error using the ES query: {e}")
                created_es_query = process_search_query_elasticsearch(
                    search_query=search,
                    start_date=date_begin,
                    end_date=date_end,
                )
        else:
            created_es_query = process_search_query_elasticsearch(
                search_query=search,
                start_date=date_begin,
                end_date=date_end,
            )

        # get all documents from every page response from elasticsearch
        documents = self.get_all_documents_from_es_response(created_es_query)

        result = []

        for doc in documents:
            metadata = self.extract_document_metadata(doc)

            if metadata:
                result.append(metadata)
            else:
                logging.warning(
                    f"This document does not have document_text field: {doc}"
                )

        return result

    def get_all_documents_from_es_response(
        self,
        es_query: dict[str, int | list[str] | dict[str, str]],
    ) -> list[dict[str, str]]:
        """
        Get all documents from Elasticsearch using sequential sliced-scroll."""
        keepalive = "15m"
        page_size = int(es_query.get("size", self.ES_PAGE_SIZE))
        slices = int(getattr(settings, "ES_SLICES", self.ES_SLICES))

        # Build a minimal, scroll body
        query = es_query.get("query", {"match_all": {}})
        source_fields = es_query.get(
            "_source",
            [
                "id",
                "collector_name",
                "document_text",
                "procedure_type",
                "decision_type",
                "decision_date",
                "descriptors",
                "summary",
                "standards",
                "result",
                "record_key",
                "document",
            ],
        )

        base_body = {
            "query": query,
            "size": page_size,
            "sort": ["_doc"],
            "_source": source_fields,
            "track_scores": True,
        }

        results: list[dict[str, str]] = []
        num_slices = slices if slices > 1 else 1

        for slice_id in range(num_slices):
            body = dict(base_body)
            if num_slices > 1:
                body["slice"] = {"id": slice_id, "max": num_slices}

            # first page
            resp = self.es.search(
                index=self.index_name,
                body=body,
                scroll=keepalive,
                request_timeout=600,
            )
            scroll_id = resp.get("_scroll_id")
            hits = resp.get("hits", {}).get("hits", [])
            results += self._process_documents_from_es_response_page(hits)

            # subsequent pages
            try:
                while hits:
                    resp = self.es.scroll(
                        scroll_id=scroll_id,
                        scroll=keepalive,
                        request_timeout=600,
                    )
                    scroll_id = resp.get("_scroll_id", scroll_id)
                    hits = resp.get("hits", {}).get("hits", [])
                    results += self._process_documents_from_es_response_page(
                        hits
                    )
            finally:
                try:
                    if scroll_id:
                        self.es.clear_scroll(scroll_id=scroll_id)
                except Exception:
                    pass

        return results

    def _process_documents_from_es_response_page(
        self, hits: list[dict[str, dict[str, str]]]
    ) -> list[dict[str, str]]:
        """Process all documents from elasticsearch response page."""
        documents = []
        for es_hit in hits:
            # get document from elasticsearch hit _source key
            es_score = es_hit.get("_score") or 0
            document = es_hit.get("_source", {}) or {}
            if document:
                document.setdefault("id", es_hit.get("_id"))  # fallback id
                document["es_score"] = es_score
                documents.append(document)
        return documents

    def extract_document_metadata(
        self, document: dict[str, str]
    ) -> MetaData | None:
        """
        Extract metadata from a source document and creates a `MetaData` instance.

        This function parses a dictionary representing a document and extracts various
        pieces of metadata. If the document contains text, it creates a `MetaData`
        object with the extracted information. Otherwise, it returns `None`.

        Parameters
        ----------
        document : dict[str, str]
            A dictionary containing key-value pairs of document attributes. Keys include
            'id', 'document_text', 'procedure_type', 'decision_type', 'decision_date',
            'descriptors', 'summary', 'standards', and 'result'.

        Returns
        -------
        MetaData | None
            A `MetaData` instance populated with the document's metadata if the document
            contains text; otherwise, `None`.

        """

        doc_id = document.get("id")
        chamber = document.get("collector_name", "")
        document_text = document.get("document_text", "")
        document_html_text = document.get("document", "")
        procedure_type = document.get("procedure_type", "")
        decision_type = document.get("decision_type", "")
        decision_date = document.get("decision_date", "")
        descriptors = document.get("descriptors", "")
        summary = document.get("summary", "")
        standards = document.get("standards", "")
        result = document.get("result", "")
        es_score = document.get("es_score", 0)
        record_key = document.get("record_key", "no record key")

        if document_text:
            metadata = MetaData(
                doc_id=doc_id,
                chamber=chamber,
                document_text=document_text,
                document_html_text=document_html_text,
                procedure_type=procedure_type,
                decision_type=decision_type,
                decision_date=decision_date,
                descriptors=descriptors,
                summary=summary,
                standards=standards,
                result=result,
                es_score=es_score,
                record_key=record_key,
            )

            return metadata

        return None

    def get_max_documents(
        self,
        search: str,
        begin: datetime.date,
        end: datetime.date,
        es_query: str,
    ) -> int:
        """Counts total number of articles for a given query."""
        print(es_query)
        if es_query:
            created_es_query = json.loads(es_query)
            print("es from the input")
            print(created_es_query)
            print(type(created_es_query))
            print(json.dumps(created_es_query, ensure_ascii=False, indent=2))
        else:
            print("creating es")
            created_es_query = process_search_query_elasticsearch(
                search_query=search,
                start_date=begin,
                end_date=end,
            )
            print(created_es_query)
            print(type(created_es_query))
            print(json.dumps(created_es_query, ensure_ascii=False, indent=2))

        response = self.es.count(index=self.index_name, body=created_es_query)

        return int(response["count"])

    def create_document_from_metadata(self, metadata: MetaData) -> None:
        """Create document from metadata."""
        pass

    # Collecting and counting documents in PROCESS-ALL-CORPUS
    def collect_all_documents(self) -> list[MetaData]:
        """
        Retrieve all articles from the Elasticsearch index based on the 'match_all' query.

        Returns
        -------
        list[MetaData]
            A list of metadata for the retrieved documents.
        """
        es_query = {"query": {"match_all": {}}}
        try:
            documents = self.get_all_documents_from_es_response(es_query)
            result = [
                metadata
                for doc in documents
                if (metadata := self.extract_document_metadata(doc))
            ]
            if not result:
                logging.warning(
                    "No valid documents found with 'document_text' field."
                )
            logging.info(f"Total documents collected: {len(result)}")
            return result
        except Exception as e:
            logging.error(f"Error while collecting documents: {e}")
            return []

    def count_all_documents(self) -> int:
        """
        Count the total number of documents in the specified Elasticsearch index.

        Returns
        -------
        int
            The total number of documents in the index.
        """
        try:
            total_count_response = self.es.count(index=self.index_name)
            count = total_count_response.get("count", 0)
            logging.info(
                f"Total documents in index '{self.index_name}': {count}"
            )
            return count
        except Exception as e:
            logging.error(
                f"Error counting documents in index '{self.index_name}': {e}"
            )
            return 0
