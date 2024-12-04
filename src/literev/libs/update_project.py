from datetime import date

from literev.libs.collectors import ElasticSearchCollector
from literev.models import ClusterElement, Project


def estimate_new_documents(project: Project) -> int:
    count = 0
    for index_name in project.selected_indices:
        collector = ElasticSearchCollector(index_name)
        today = date.today()
        count += collector.get_max_documents(
            project.query, project.range_end_date, today
        )

    return count


def get_actual_number_documents(project: Project) -> int:
    return ClusterElement.objects.filter(cluster__project=project).count()
