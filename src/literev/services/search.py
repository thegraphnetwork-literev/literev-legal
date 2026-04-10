from __future__ import annotations

from django.conf import settings

from lt_contracts import ElasticsearchConnectionConfig
from lt_search import ElasticSearchCollector


def get_connection_config() -> ElasticsearchConnectionConfig:
    return ElasticsearchConnectionConfig(
        host_url=settings.ES_HOST_URL,
        username=settings.ES_USERNAME,
        password=settings.ES_PASSWORD,
        verify_certs=getattr(settings, "ES_SSL_CERTS", False),
        slices=int(getattr(settings, "ES_SLICES", 1)),
        page_size=int(getattr(settings, "ES_PAGE_SIZE", 1000)),
    )


def build_collector(index_name: str) -> ElasticSearchCollector:
    return ElasticSearchCollector(
        index_name=index_name,
        connection_config=get_connection_config(),
    )


def get_number_documents(
    index_name: str, query: str, range_begin_date, range_end_date
) -> int:
    return build_collector(index_name).get_max_documents(
        query,
        range_begin_date,
        range_end_date,
    )
