import datetime
import logging
import re

from typing import Any, cast

import joblib
import pandas as pd
import psycopg2
import spacy

from django.conf import settings
from django.db.models.query import QuerySet

from literev.libs.collectors import ElasticSearchCollector, MetaData
from literev.libs.pipeline import create_document_db
from literev.models import ClusterElement, Project, TableChoice

NLP = spacy.load("fr_core_news_md")


def get_most_similar_keywords(
    keywords: list[str], columns_name: list[str]
) -> set[str]:
    """
    Returns a set of words that have a similarity score greater than 0.75 with the keywords

    Parameters
    ----------
    keywords : list[str]
        list of keywords fromt he query.
    columns_name : list[str]
        List of words from the the tfidf matrix.

    Returns
    -------
    set[str]
        set of most similar to keywords.
    """
    SIMILARITY_THRESHOLD = 0.75
    tfidf_keywords = set()

    for keyword in keywords:
        target_token = NLP(keyword)[0]
        target_lemma = target_token.lemma_
        target_lemma_token = NLP(target_lemma)

        similarity_scores = {}

        for word in columns_name:
            # In bigrams and trigams words are separated by _
            if "_" in word:
                word = word.replace("_", " ")

            word_token = NLP(word)
            similarity = target_lemma_token.similarity(word_token)

            # for bigrams and trigrams go back its original separation "_"
            if " " in word:
                word = word.replace(" ", "_")

            similarity_scores[word] = similarity

        for key in similarity_scores.keys():
            if similarity_scores[key] >= SIMILARITY_THRESHOLD:
                tfidf_keywords.add(key)

    return tfidf_keywords


def extract_keywords(expression: str) -> list[str]:
    """
    Returns a list of keywords from the query

    Parameters
    ----------
    expresion : str
        A query string

    Returns
    -------
    list[str]
        list of keywords from the query
    """
    # Regular expression to match quoted phrases and standalone words
    expression = expression.lower()
    pattern = r'"([^"]+)"|(\b\w+\b)'

    # Use `findall` to extract all matches of the pattern in the expression
    matches = re.findall(pattern, expression)

    # Extract matched groups from the tuple returned by findall
    phrases = [match[0] or match[1] for match in matches]

    # Logical operators to exclude
    logical_operators = {"and", "or", "not"}

    # Filter out logical operators
    result = [phrase for phrase in phrases if phrase not in logical_operators]

    return result


def load_tfidf_keywords(project: Project) -> list[str]:
    """
    Loads saved keywords

    Parameters
    ----------
    project : Project object
        A project related with the keywords.

    Returns
    -------
    list[str]
        List of saved tfidif keywords for the project.
    """
    path = settings.ARTICLE_DATA / f"tfidf_keywords_project_{project.id}.pkl"

    if not path.exists():
        return []

    keywords_list = joblib.load(path)

    return keywords_list


def get_dataframe_project(project: Project) -> pd.DataFrame:
    """
    Return the saved tf-idf pandas dataframe for the project.

    Parameters
    ----------
    project : Project object
        A project related with the keywords

    Returns
    -------
    df : pd.Dataframe
        tfidf matrix for the project.
    """
    list_id_docs = joblib.load(
        settings.ARTICLE_DATA / f"id_list_project_{project.id}.pkl"
    )
    tf_idf = joblib.load(
        settings.ARTICLE_DATA / f"tf_idf_project_{project.id}.pkl"
    )
    columns_name = joblib.load(
        settings.ARTICLE_DATA / f"column_name_project_{project.id}.pkl"
    )

    df = pd.DataFrame.sparse.from_spmatrix(
        tf_idf, columns=columns_name, index=list_id_docs
    )

    return df


def sort_by_keyword_score(
    project: Project, tablechoice: QuerySet[TableChoice], keyword: str
) -> list[TableChoice]:
    """
    Sort tablechoice object by keyword.

    Parameters
    ----------
    project : Project object
        A project related with the keywords
    tablechoice: QuerySet[TableChoice]
        A set of tablechoice object, used to show table select page.
    keyword : str
        keyword used to sort the tablechoice objects

    Returns
    -------
    list[TableChoice]
        List of sorted tablechoice objects.
    """

    df = get_dataframe_project(project)

    if keyword in df:
        scores = df[keyword]
        sorted_list = sorted(
            tablechoice,
            key=lambda x: scores.loc[x.document.id],
            reverse=True,
        )
        return sorted_list

    logging.warning(f"There is no keyword in the tf idf matrix: {keyword}")

    return list(tablechoice)


def load_hdbscan_prob(project: Project) -> dict[str, str]:
    """
    Loads saved hdbscan scores.
    Parameters
    ----------
    project : Project object
        A project related with the hdbscan scores.

    Returns
    -------
    list[str]
        List of saved hdbscan scores for the project.
    """
    path = settings.ARTICLE_DATA / f"hdbscan_scores_project_{project.id}.pkl"

    if not path.exists():
        return []

    scores = joblib.load(path)

    return list(scores)


def get_topic_and_hdbscan_score(
    hdbscan_scores: list[float], project: Project
) -> dict[int, dict[str, str | float]]:
    """
    Return a dict containing the scores and topic for documents.

    Parameters
    ----------
    project : Project object
        A project related with topic and scores.

    Returns
    -------
    topic_scores_dict : dict
        A dict containing the scores and topic for documents.
    """
    scores_dict = dict()
    topic_scores_dict = dict()

    list_id_docs = joblib.load(
        settings.ARTICLE_DATA / f"id_list_project_{project.id}.pkl"
    )

    for doc_id, score in zip(list_id_docs, hdbscan_scores):
        scores_dict[doc_id] = score

    cluster_elements = ClusterElement.objects.filter(cluster__project=project)

    for cluster_e in cluster_elements:
        topic_scores_dict[cluster_e.document.id] = {
            "topic": cluster_e.cluster.topic,
            "hdbscan_score": scores_dict[cluster_e.document.id],
        }

    return topic_scores_dict


def render_table_choice(
    project: Project, tablechoice: QuerySet[TableChoice], order_by: str
) -> tuple[list[dict[str | int, str | float | int]], bool]:
    """
    Return a list of documents data and a boolean value to indicate if the document has hdbscan scores.

    Parameters
    ----------
    project : Project object
        A project related with topic and scores.
    tablechoice: QuerySet[TableChoice]
        A set of tablechoice object, used to show table select page.
    order_by : str
        Used to sort the tablechoice objects

    Returns
    -------
    tablechoice_render, has_scores : list, bool
        list of documents data and boolean value to check if the documents has scores from hhdbscan.
    """
    has_scores = False
    tablechoice_render = []

    sorted_tablechoice = sort_table_choice(project, tablechoice, order_by)

    hdbscan_scores = load_hdbscan_prob(project)

    if hdbscan_scores:
        has_scores = True
        topic_scores = get_topic_and_hdbscan_score(hdbscan_scores, project)

    for tablechoice_e in sorted_tablechoice:
        render_e = {
            "id": tablechoice_e.id,
            "is_check": tablechoice_e.is_check,
            "document_pk": tablechoice_e.document.pk,
            "procedure_type": tablechoice_e.document.procedure_type,
            "decision_type": tablechoice_e.document.decision_type,
            "decision_date": tablechoice_e.document.decision_date,
            "result": tablechoice_e.document.result,
            "standards": tablechoice_e.document.standards,
            "sample_document": tablechoice_e.document.raw_document_text[:650],
        }

        if has_scores:
            render_e.update(
                {
                    "topic": topic_scores[tablechoice_e.document.id]["topic"],
                    "hdbscan_score": topic_scores[tablechoice_e.document.id][
                        "hdbscan_score"
                    ],
                }
            )

        tablechoice_render.append(render_e)

    return tablechoice_render, has_scores


def sort_table_choice(
    project: Project, tablechoice: QuerySet[TableChoice], order_by: str
) -> list[TableChoice]:
    """
    Sort tablechoice object by order_by string.

    Parameters
    ----------
    project : Project object
        A project related with the keywords
    tablechoice: QuerySet[TableChoice]
        A set of tablechoice object, used to show table select page.
    order_by : str
        Used to sort the tablechoice objects

    Returns
    -------
    list[TableChoice]
        List of sorted tablechoice objects.
    """
    if order_by == "decision_date":
        return list(tablechoice.order_by("document__decision_date"))
    elif order_by == "-decision_date":
        return list(tablechoice.order_by("-document__decision_date"))
    return sort_by_keyword_score(project, tablechoice, order_by)


def update_task_code(project: Project, task_code) -> None:
    project.actual_task_code = task_code
    project.save()


def get_study_name(project: Project) -> str:
    """
    Constructs the project study name.

    It is used for optuna optimization.

    Returns
    -------
    str
        A string which is study name related with the project.
    """

    return f"study_{project.id}"


def get_database_uri() -> str:
    """
    Constructs the database URI from environment variables.
    the database is expected to be used by optuna library in optimization.

    Returns
    -------
    str
        A string representing the PostgreSQL database URI.
    """

    db = settings.DATABASES["default"]
    return f"postgresql://{db['USER']}:{db['PASSWORD']}@{db['HOST']}:{db['PORT']}/{db['NAME']}"


def count_trials(project: Project) -> int:
    """
    Counts the trials for project from optuna database.

    Returns
    -------
    counter : int
        A number of trials made for project.
    """
    try:
        database_uri = get_database_uri()
        conn = psycopg2.connect(database_uri)
        cursor = conn.cursor()
        study_name_research = get_study_name(project)

        cursor.execute(
            f"SELECT study_id FROM studies WHERE study_name='{study_name_research}';"
        )

        study_id = cursor.fetchone()[0]

        cursor.execute(
            f"SELECT count(*) FROM trials WHERE study_id={study_id};"
        )

        counter = cast(int, cursor.fetchone()[0])

        conn.close()

    except TypeError:
        counter = 0

    return counter


def get_number_documents(
    index_name: str,
    query: str,
    range_begin_date: datetime.date,
    range_end_date: datetime.date,
) -> int:
    es_collector = ElasticSearchCollector(index_name=index_name)
    result = 0
    try:
        result += es_collector.get_max_documents(
            query, range_begin_date, range_end_date
        )
    except Exception as e:
        logging.warning(e)

    return result


def count_all_corpus():
    es_collector = ElasticSearchCollector()
    result = 0
    # fetch the total documents from elastic search
    # It could happen that ES is not working at the moment
    try:
        result += es_collector.count_all_corpus()
    except Exception as e:
        logging.warning("ElasticSearch Error in counting all documents")
        logging.warning(e)

    return result


def save_documents_to_db(project: Project, documents: list[MetaData]) -> None:
    """
    Saves a list of documents into the database for a specific project.

    Parameters
    ----------
    project : Project
        The project for which documents are saved.
    documents : list[MetaData]
        A list of metadata objects representing the documents to be saved.
    """
    for document in documents:
        try:
            create_document_db(project, document)
        except Exception as e:
            logging.error(
                f"Failed to save document ID: {document.doc_id} - {e}"
            )
