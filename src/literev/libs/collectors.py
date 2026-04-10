from __future__ import annotations

from django.conf import settings

from lt_contracts import ElasticsearchConnectionConfig
from lt_search import ElasticSearchCollector as BaseElasticSearchCollector


class ElasticSearchCollector(BaseElasticSearchCollector):
    def __init__(self, index_name: str) -> None:
        super().__init__(
            index_name=index_name,
            connection_config=ElasticsearchConnectionConfig(
                host_url=settings.ES_HOST_URL,
                username=settings.ES_USERNAME,
                password=settings.ES_PASSWORD,
                verify_certs=getattr(settings, "ES_SSL_CERTS", False),
                slices=int(getattr(settings, "ES_SLICES", 1)),
                page_size=int(getattr(settings, "ES_PAGE_SIZE", 1000)),
            ),
        )
