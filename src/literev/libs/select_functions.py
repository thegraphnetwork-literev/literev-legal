from __future__ import annotations

import json
import os

from functools import reduce
from typing import Any

import pandas as pd

from django.conf import settings
from django.db.models import Count, Q
from django.http import HttpResponse

from literev.models import (
    Cluster,
    ClusterElement,
    Document,
    Project,
    TableChoice,
)

UNCLASSIFIED_PAPERS_TOPIC = "unclassified papers"


def create_final_file(project: Project) -> str:
    """Creates a csv file with all metadata for every document
    from the list selected documents related with the project an user.

    Parameters
    ----------
    project : project object Model database
               The project object model where is used to store
               search query, status and related data.
    user : User
        A User object related with the data of the user.

    Returns
    -------
    path_to_file : str
        path to the csv file.

    """
    # get the documents
    list_tablechoice = TableChoice.objects.filter(
        project=project, is_check=True
    )

    # create the csv file from a dictionary
    metadata: dict[str, list[int | str]] = dict()

    metadata["number_cluster"] = []
    metadata["topic"] = []
    metadata["decision_type"] = []
    metadata["procedure_type"] = []
    metadata["decision_date"] = []
    metadata["standards"] = []
    metadata["result"] = []
    metadata["summary"] = []
    # metadata["raw_document"] = []

    clusters = Cluster.objects.filter(project=project)

    sorted_clusters = (
        clusters.values("topic")
        .annotate(total_documents=Count("clusterelement__document"))
        .order_by("-total_documents")
    )

    number_topic: dict[str, str] = dict()

    index = 0
    for cluster in sorted_clusters:
        if cluster["topic"] == UNCLASSIFIED_PAPERS_TOPIC:
            number_topic[cluster["topic"]] = "No cluster"
            continue
        index += 1
        number_topic[cluster["topic"]] = index

    for tablechoice in list_tablechoice:
        document = tablechoice.document
        # get the cluster object of this project and document
        try:
            cluster_element = ClusterElement.objects.get(
                cluster__project=project, document=document
            )
        except ClusterElement.DoesNotExist:
            continue

        # metadata["number_cluster"].append(cluster_element.cluster.topic)
        topic = cluster_element.cluster.topic
        metadata["number_cluster"].append(number_topic[topic])
        metadata["topic"].append(", ".join(topic.split(", ")[:10]))
        metadata["decision_type"].append(document.decision_type)
        metadata["procedure_type"].append(document.procedure_type)
        metadata["decision_date"].append(document.decision_date)
        metadata["standards"].append(document.standards)
        metadata["result"].append(document.result)
        metadata["summary"].append(document.descriptors)
        # metadata["raw_document"].append(document.raw_document_text)

    path_to_file = f"{settings.ARTICLE_DATA}/export_project_{project.id}_"

    # Create csv file from pandas
    metadata_df = pd.DataFrame(metadata)

    metadata_df.to_csv(path_to_file)

    return path_to_file


def download_finalcsv(project: Project) -> HttpResponse:
    """Return a csv file as attachment.

    Parameters
    ----------
    project : project object Model database
               The project object model where is used to store
               search query, status and related data.
    user : User
        A User object related with the data of the user.

    Returns
    -------
    response : HttpResponse
        A csv file as attachment.

    """
    # Create a csv file
    filepath = create_final_file(project)
    # Open the file for reading content

    with open(filepath, "rb") as f:
        reader = f.read()

    # Remove the csv file because we do not needed anymore
    os.remove(filepath)

    # Set the return value of the HttpResponse
    response = HttpResponse(reader, content_type="text/csv")
    # Set the HTTP header for sending to browser
    response["Content-Disposition"] = (
        "attachment; filename={name_file}".format(
            name_file="selected_documents_literev.csv"
        )
    )

    # Return the response value
    return response


from typing import Dict


def get_filters(post_data: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    """
    Return a filter dictionary from the post_data.

    Use the post_data (request.POST) as an argument to extract
    the key, values where key starts with "filter.." and convert its
    str value to json object and from there add the starting value to
    filter for the function get_filtered_documents.

    Parameters
    ----------
    post_data : Dict[str, str]
        A dictionary obtained from the frontend that has the filters sent by
        the user.

    Returns
    -------
    Dict[str, Dict[str, Any]]
        A dictionary of filters that will be used in get_filtered_documents.
    """
    filters: Dict[str, Any] = {}

    for key, value in post_data.items():
        if "filter" in key:
            try:
                if value and value != "{}":
                    filters[key] = json.loads(value)
            except json.JSONDecodeError:
                # Handle cases where JSON parsing fails
                print(f"Invalid JSON data for key {key}: {value}")

    return filters


def get_filtered_document(
    project: Project, filters: dict[str, Any]
) -> list[int]:
    """
    Return a list of documents id that have been filtered.

    Parameters
    ----------
    project : Project object Model database
        The project object model where is used to store
        search query, status, and related data.
    filters : A dictionary of filters
        This has the format {"filter_0": "keyword":[keyword01,...]...}

    Returns
    -------
    list_id : list[int]
        A list of filtered documents id.
    """
    union_documents = set()
    excluded_documents = set()
    document_center_set: set[int] = set()
    topic_set = set()
    norm_set = set()
    keyword_set = set()
    no_decis_set = set()
    result_set = set()
    year_document_set = set()
    intersection_set = set()

    filter_union_list = [v for k, v in filters.items() if "filter-union" in k]
    filter_exclude_list = [
        v for k, v in filters.items() if "filter-exclude" in k
    ]

    print("filters >>>", filters)
    print("filter_dict >>>", filter_union_list)

    for filter_dict in filter_union_list:
        topic_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "Topic" else acc,
            filter_dict.items(),
            [],
        )
        for topic in topic_list:
            print(f"Processing ADD topic: {topic}")

            prepared_topic = topic.split(": ")[1]
            cluster_elements = ClusterElement.objects.filter(
                cluster__project=project,
                cluster__topic__startswith=prepared_topic,
            )
            for cluster in cluster_elements:
                topic_set.add(cluster.document.pk)

        print("union_documents:", union_documents)
        norm_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "Norm" else acc,
            filter_dict.items(),
            [],
        )

        for norm in norm_list:
            regex_key = r".*" + norm.strip() + r".*"
            document_list = Document.objects.filter(
                project=project,
            ).filter(
                Q(standards__iregex=regex_key),
            )

            for document in document_list:
                norm_set.add(document.pk)

        keyword_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "Keyword" else acc,
            filter_dict.items(),
            [],
        )

        for keyword in keyword_list:
            regex_key = r".*" + keyword + r".*"
            document_list = Document.objects.filter(project=project).filter(
                Q(prepared_for_ngrams__iregex=regex_key)
            )

            for document in document_list:
                keyword_set.add(document.pk)

        no_decis_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "No_decis" else acc,
            filter_dict.items(),
            [],
        )

        for no_d in no_decis_list:
            documents = Document.objects.filter(
                project=project,
                raw_document_id=no_d,
            ).exclude(article__clusterelement__isnull=True)

            for document in documents:
                no_decis_set.add(document.pk)

        result_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "Result" else acc,
            filter_dict.items(),
            [],
        )

        for result in result_list:
            if result == "NO RESULT":
                documents = Document.objects.filter(
                    project=project,
                    result="",
                ).exclude(article__clusterelement__isnull=True)
            else:
                documents = Document.objects.filter(
                    project=project,
                    result=result,
                )

            for document in documents:
                result_set.add(document.pk)

        year_range_values = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "year_range" else acc,
            filter_dict.items(),
            [],
        )

        for year_range in year_range_values:
            if "-" in year_range:
                start_year_str, end_year_str = year_range.split("-")
                start_date = f"{start_year_str}-01-01"
                end_date = f"{end_year_str}-12-31"
            else:
                start_year_str = year_range
                end_year_str = year_range
                start_date = f"{start_year_str}-01-01"
                end_date = f"{end_year_str}-12-31"

            documents = Document.objects.filter(
                project=project, decision_date__range=(start_date, end_date)
            ).exclude(clusterelement__isnull=True)

            for document in documents:
                year_document_set.add(document.pk)

        filter_sets = [
            norm_set,
            no_decis_set,
            keyword_set,
            topic_set,
            result_set,
            year_document_set,
        ]

        non_empty_set = [elem for elem in filter_sets if elem]

        if non_empty_set:
            intersection_set = non_empty_set[0]

            for elem_set in non_empty_set[1:]:
                intersection_set &= elem_set

            union_documents |= intersection_set

    for filter_dict in filter_exclude_list:
        topic_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "Topic" else acc,
            filter_dict.items(),
            [],
        )

        for topic in topic_list:
            print(f"Processing exclude topic: {topic}")

            prepared_topic = topic.split(": ")[1]
            cluster_elements = ClusterElement.objects.filter(
                cluster__project=project,
                cluster__topic__startswith=prepared_topic,
            )
            for cluster in cluster_elements:
                excluded_documents.add(cluster.document.pk)

        print("excluded_documents:", excluded_documents)

        norm_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "Norm" else acc,
            filter_dict.items(),
            [],
        )

        for norm in norm_list:
            regex_key = r".*" + norm + r".*"
            document_list = Document.objects.filter(
                project=project,
            ).filter(
                Q(standards__iregex=regex_key),
            )
            for document in document_list:
                excluded_documents.add(document.pk)

        keyword_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "Keyword" else acc,
            filter_dict.items(),
            [],
        )

        for keyword in keyword_list:
            regex_key = r".*" + keyword + r".*"
            document_list = Document.objects.filter(project=project).filter(
                Q(prepared_for_ngrams__iregex=regex_key)
            )

            for document in document_list:
                excluded_documents.add(document.pk)

        no_decis_list = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "No_decis" else acc,
            filter_dict.items(),
            [],
        )

        for no_d in no_decis_list:
            documents = Document.objects.filter(
                project=project,
                raw_document_id=no_d,
            ).exclude(article__clusterelement__isnull=True)

            for document in documents:
                excluded_documents.add(document.pk)

        year_range_values = reduce(
            lambda acc, k_v: acc + k_v[1] if k_v[0] == "year_range" else acc,
            filter_dict.items(),
            [],
        )

        for year_range in year_range_values:
            if "-" in year_range:
                start_year_str, end_year_str = year_range.split("-")
                start_date = f"{start_year_str}-01-01"
                end_date = f"{end_year_str}-12-31"
            else:
                start_year_str = year_range
                end_year_str = year_range
                start_date = f"{start_year_str}-01-01"
                end_date = f"{end_year_str}-12-31"

            documents = Document.objects.filter(
                project=project, decision_date__range=(start_date, end_date)
            )

            for document in documents:
                excluded_documents.add(document.pk)

    # Check if union_documents are empty because no filter was added
    if not union_documents:
        empty_filters = True
        for filter_type in filters.keys():
            if "filter-union" in filter_type:
                empty_filters = False
        if empty_filters:
            all_cluster_elements = ClusterElement.objects.filter(
                cluster__project=project
            )

            for cluster_element in all_cluster_elements:
                union_documents.add(cluster_element.document.pk)

    filtered_documents = union_documents - excluded_documents
    print("Resulting filtered_documents:", filtered_documents)

    list_id: list[int] = list(document_center_set) + list(filtered_documents)

    return list_id


def distant_from_center(
    pos_x: float, pos_y: float, center: tuple[float, float]
) -> float:
    return (center[0] - pos_x) ** 2 + (center[1] - pos_y) ** 2


def neighbour_document(document: Document, project: Project) -> list[Document]:
    """
    Return a list of document but there isn't the center document in the list.

    The function take an document, a project and process with clusterelement
    object, the nearest neighbor. By default, take the 5 nearest.
    by iteration, search around the document +-100 and if doesn't
    have enough, the same but with +-200 around. We make max +-1000.
    """
    number_neighbor = 10
    neighbour_documents: list[Document] = []
    distant = 10
    cluster_center_document_list = ClusterElement.objects.filter(
        document=document, cluster__project=project
    )
    # if the document doesn't exist in the cluster
    if not cluster_center_document_list.exists():
        return neighbour_documents

    cluster_center_document = cluster_center_document_list[0]
    center = (cluster_center_document.pos_x, cluster_center_document.pos_y)

    nearest_cluster: list[ClusterElement] = []

    while True:
        if len(nearest_cluster) >= number_neighbor or distant > 1000:
            break

        cluster_list = ClusterElement.objects.filter(
            cluster__project=project,
            pos_x__gte=center[0] - distant,
            pos_x__lte=center[0] + distant,
            pos_y__gte=center[1] - distant,
            pos_y__lte=center[1] + distant,
        )

        for cluster in cluster_list:
            # if this is the cluster of the center document pass to next
            # iteration
            if cluster.document == document:
                continue

            # if there are some place, add the cluster
            if len(nearest_cluster) < number_neighbor:
                nearest_cluster.append(cluster)
            else:
                # else, check distant from center with all cluster in list
                # if there is one who is better, the new replace the ancient
                for i in range(len(nearest_cluster)):
                    ancient_distant = distant_from_center(
                        nearest_cluster[i].pos_x,
                        nearest_cluster[i].pos_y,
                        center,
                    )
                    new_distant = distant_from_center(
                        cluster.pos_x, cluster.pos_y, center
                    )
                    if new_distant < ancient_distant:
                        nearest_cluster[i] = cluster
                        break

        distant += 10

    # recuperate all document from cluster list
    for cluster in nearest_cluster:
        neighbour_documents.append(cluster.document)

    return neighbour_documents
