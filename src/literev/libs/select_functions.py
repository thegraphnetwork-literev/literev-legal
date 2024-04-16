from __future__ import annotations

import json

from typing import Any

from django.db.models import Q

from literev.models import (
    ClusterElement,
    Document,
    Project,
)


def get_filters(
    project: Project, post_data: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """
    Return a filter dictionary from the post_data

    Use the post_data (request.POST) as a argument to extract
    the key, values where key start with "filter.." and convert its
    str value to json object and from there add the starting value to
    filter for the function get_filtered_articles.

    Parameters
    ----------
    research : Research object Model database
        The research object model where is used to store
        search query, status and related data.
    post_data : a request.POST dictionary dict [str, str]
        A dictionary obtained from the frontend has the filters sent by
        the user

    Returns
    -------
    filters : A dictonary of filters
        This variable will be used in get_filtered_articles
    """
    filters: dict[str, Any] = {}

    for key, value in post_data.items():
        if "filter" in key:
            if value != "{}":
                filters[key] = json.loads(value)

    return filters


def get_filtered_document(
    project: Project, filters: dict[str, Any]
) -> list[int]:
    """
    Return a list of documents id that have been filtered

    Using the `filters` dictionary and `research` get the filtered
    documents and return its id in a list.

    Parameters
    ----------
    project : Project object Model database
        The research object model where is used to store
        search query, status and related data.
    filters : A dictionary of filters
        This has the format {"filter_0": "keyword":[keyword01,...]...}

    Returns
    -------
    list_id : list[int]
        A list of filtered documents id.
    """
    union_documents = set()
    excluded_documents = set()
    article_center_set: set[int] = set()

    for filter_name, filter_dict in filters.items():
        if "filter-union" in filter_name:
            topic_set = set()
            norm_set = set()
            keyword_set = set()
            no_decis_set = set()

            intersection_set = set()

            for filter_type, values_list in filter_dict.items():
                if filter_type == "Topic":
                    for topic in values_list:
                        # get all cluster element object with the topic
                        cluster_elements = ClusterElement.objects.filter(
                            cluster__project=project,
                            cluster__topic=topic,
                        )
                        for cluster in cluster_elements:
                            topic_set.add(cluster.document.pk)

                if filter_type == "Norm":
                    for norm in values_list:
                        regex_key = r".*" + norm + r".*"
                        document_list = Document.objects.filter(
                            project=project,
                        ).filter(
                            Q(standards__iregex=regex_key),
                        )

                        for document in document_list:
                            norm_set.add(document.pk)

                if filter_type == "Keyword":
                    for keyword in values_list:
                        regex_key = r".*" + keyword + r".*"
                        document_list = Document.objects.filter(
                            project=project
                        ).filter(Q(preprocessed_document__iregex=regex_key))

                        for document in document_list:
                            keyword_set.add(document.pk)

                if filter_type == "No_decis":
                    for no_d in values_list:
                        documents = Document.objects.filter(
                            project=project,
                            raw_document_id=no_d,
                        )

                        for document in documents:
                            no_decis_set.add(document.pk)

            set_list = [
                norm_set,
                no_decis_set,
                keyword_set,
                topic_set,
            ]

            non_empty_set = [elem for elem in set_list if elem]

            if non_empty_set:
                intersection_set = non_empty_set[0]

                for elem_set in non_empty_set[1:]:
                    intersection_set &= elem_set

                union_documents |= intersection_set

        if "filter-exclude" in filter_name:
            for filter_type, values_list in filter_dict.items():
                if filter_type == "Topic":
                    for topic in values_list:
                        # get all cluster element object with the topic
                        cluster_elements = ClusterElement.objects.filter(
                            cluster__topic=topic, cluster__research=project
                        )
                        for cluster in cluster_elements:
                            excluded_documents.add(cluster.article.id)

                if filter_type == "Norm":
                    for norm in values_list:
                        regex_key = r".*" + norm + r".*"
                        document_list = Document.objects.filter(
                            project=project,
                        ).filter(
                            Q(standard__iregex=regex_key),
                        )
                        for document in document_list:
                            excluded_documents.add(document.pk)

                if filter_type == "Keyword":
                    for keyword in values_list:
                        regex_key = r".*" + keyword + r".*"
                        document_list = Document.objects.filter(
                            project=project
                        ).filter(Q(preprocessed_document__iregex=regex_key))

                        for document in document_list:
                            excluded_documents.add(document.pk)

                if filter_type == "No_decis":
                    for no_d in values_list:
                        documents = Document.objects.filter(
                            project=project,
                            raw_document_id=no_d,
                        )

                        for document in documents:
                            excluded_documents.add(document.pk)

    # check if union_articles are empty because no filter was added
    # in that union_articles should be all articles in the clusters
    if not union_documents:
        empty_filters = True
        for filter_type in filters.keys():
            if "filter-union" in filter_type:
                empty_filters = False
        if empty_filters:
            all_cluster_elements = ClusterElement.objects.filter(
                cluster__research=project
            )

            for cluster_element in all_cluster_elements:
                union_documents.add(cluster_element.document.pk)

    filtered_articles = (
        union_documents - excluded_documents - article_center_set
    )

    list_id: list[int] = list(article_center_set) + list(filtered_articles)

    return list_id


def distant_from_center(
    pos_x: float, pos_y: float, center: tuple[float, float]
) -> float:
    return (center[0] - pos_x) ** 2 + (center[1] - pos_y) ** 2


def neighbour_article(document: Document, project: Project) -> list[Document]:
    """
    Return a list of article but there isn't the center article in the list.

    The function take an article, a research and process with clusterelement
    object, the nearest neighbor. By default, take the 5 nearest.
    by iteration, search around the article +-100 and if doesn't
    have enough, the same but with +-200 around. We make max +-1000.
    """
    number_neighbor = project.number_neighbour
    neighbour_documents: list[Document] = []
    distant = 100
    cluster_center_article_list = ClusterElement.objects.filter(
        document=document, cluster__project=project
    )
    # if the article doesn't exist in the cluster
    if not cluster_center_article_list.exists():
        return neighbour_documents

    cluster_center_article = cluster_center_article_list[0]
    center = (cluster_center_article.pos_x, cluster_center_article.pos_y)

    nearest_cluster: list[ClusterElement] = []

    while True:
        if len(nearest_cluster) >= number_neighbor or distant > 1000:
            break

        cluster_list = ClusterElement.objects.filter(
            cluster__research=project,
            pos_x__gte=center[0] - distant,
            pos_x__lte=center[0] + distant,
            pos_y__gte=center[1] - distant,
            pos_y__lte=center[1] + distant,
        )

        for cluster in cluster_list:
            # if this is the cluster of the center article pass to next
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

        distant += 100

    # recuperate all article from cluster list
    for cluster in nearest_cluster:
        neighbour_documents.append(cluster.document)

    return neighbour_documents
