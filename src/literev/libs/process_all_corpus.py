import datetime
import logging

from literev.libs.collectors import ElasticSearchCollector
from literev.models import Project
from literev.tasks import launch_process


def count_all_corpus(index_name: str) -> int:
    es_collector = ElasticSearchCollector(index_name=index_name)
    result = 0
    try:
        logging.info(f"Querying Elasticsearch for index: {index_name}")
        result += es_collector.count_all_corpus()
        logging.info(f"Total documents found: {result}")
    except Exception as e:
        logging.warning(
            f"ElasticSearch Error in counting all documents for index: {index_name}"
        )
        logging.warning(e)
    return result


def process_all_documents(index_name: str) -> None:
    """ """
    logging.info(f"Starting `process_all_documents` for index: {index_name}")

    if isinstance(index_name, list):
        index_name = index_name[0]

    total_documents = count_all_corpus(index_name=index_name)
    logging.info(f"Total documents to be processed: {total_documents}")

    try:
        project = Project.objects.create(
            name=f"Process All Documents ({index_name})",
            creation_date=datetime.datetime.now(),
            # query=f"#PROCESS-ALL-CORPUS-LITEREV-{index_name.upper()}",
            query="#COUNT-ALL-CORPUS-LITEREV-10",
            total_documents=total_documents,
            selected_indices=[index_name],
            range_begin_date=datetime.date(1400, 1, 1),
            range_end_date=datetime.date(2024, 10, 10),
            is_running=False,
            is_finish=False,
        )
        logging.info(f"Project created with ID: {project.id}")
    except Exception as e:
        logging.warning(f"Error creating project: {e}")

    try:
        if launch_process(project):
            logging.info(
                "Successfully started processing the whole corpus using Celery."
            )
        else:
            logging.warning(
                "Failed to start processing the whole corpus using Celery."
            )
    except Exception as e:
        logging.warning(f"Error launching process: {e}")
