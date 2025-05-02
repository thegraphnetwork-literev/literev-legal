import logging
import re

import joblib
import spacy

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db.models.query import QuerySet
from langchain_openai import ChatOpenAI
from ragas.dataset_schema import SingleTurnSample
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import FaithfulnesswithHHEM

llm = ChatOpenAI(model="gpt-4o-mini")
evaluator_llm = LangchainLLMWrapper(llm)

from literev.libs.data_files import get_dataframe_project, get_es_scores
from literev.models import (
    ClusterElement,
    Document,
    Project,
    ProjectDocumentRAG,
    ProjectRAG,
    TableChoice,
)

logging.basicConfig(level=logging.INFO)
NLP = spacy.load("fr_core_news_md")

llm = ChatOpenAI(model="gpt-4o-mini")
evaluator_llm = LangchainLLMWrapper(llm)


async def get_faithfulnesswithHHEM_score(
    query: str, response: str, citation: list[str]
) -> float:
    """
    Evaluates a sample and returns faithfulnesswithHHEM score
    given a simple sample. To generate the score uses a
    OpenAI as LLM evaluator.

    Parameters
    ----------
    query : str
        question or query used in RAG.
    response : str
        a string response from rag response
    citation : list[str]
        A portion from document which is used to generate the response
        in RAG.

    Returns
    -------
    float
        faithfulnesswithHHEM score between string_A and string_B
    """
    sample = SingleTurnSample(
        user_input=query, response=response, retrieved_contexts=citation
    )
    scorer = FaithfulnesswithHHEM(llm=evaluator_llm)
    faithfulnesswh_score = await scorer.single_turn_ascore(sample)

    return faithfulnesswh_score


async def assign_faithfulnesswithHHEM_scores(project_rag: ProjectRAG) -> None:
    """
    Asign faithfulnesswithHHEM scores to RAG answers given project_rag model object database.

    Parameters
    ----------
    project_rag : ProjectRAG
        Object used related with rag documents answers

    Returns
    -------
    None

    Notes
    Saves the scores in field ProjectDocumentRAG.confidence_score.
    -----
    """
    rag_documents = ProjectDocumentRAG.objects.filter(project_rag=project_rag)
    query = project_rag.query

    async for rag_document in rag_documents:
        citation_context = (
            rag_document.citation_context
            if rag_document.citation_context
            else [rag_document.citation]
        )
        faithfulness_score = await get_faithfulnesswithHHEM_score(
            query, rag_document.answer, citation_context
        )

        rag_document.confidence_score = faithfulness_score
        await rag_document.asave()


def get_similarity_score_phrases(string_A: str, string_B: str) -> float:
    """
    Returns similarity score between two strings.

    Parameters
    ----------
    string_A : str
        A string to compare with string_B
    string_B : str
        A string to compare with string_A

    Returns
    -------
    float
        Similarity score between string_A and string_B
    """
    tokens_A = NLP(string_A)
    tokens_B = NLP(string_B)

    return tokens_A.similarity(tokens_B)


def assign_similarity_scores(project_rag: ProjectRAG) -> None:
    """
    Asign confidence scores to RAG answers given project_rag model object database.

    Parameters
    ----------
    project_rag : ProjectRAG
        Object used related with rag documents answers

    Returns
    -------
    None

    Notes
    Saves the scores in field confidence_score from ProjectDocumentRAG objects.
    -----
    """
    rag_documents = ProjectDocumentRAG.objects.filter(project_rag=project_rag)

    for rag_document in rag_documents:
        similarity_answer_citation = get_similarity_score_phrases(
            rag_document.citation, rag_document.answer
        )

        rag_document.confidence_score = similarity_answer_citation
        rag_document.save()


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


def sort_documents_by_es_score(
    project: Project, documents: QuerySet[Document]
) -> list[Document]:
    """
    Sort tablechoice object by elasticsearch score.

    Parameters
    ----------
    project : Project object
        A project related with the keywords
    documents: QuerySet[Documents]
        A set of document objects.

    Returns
    -------
    list[Document]
        List of sorted document objects.
    """
    scores = get_es_scores(project)

    if scores:
        sorted_list = sorted(
            list(documents),
            key=lambda x: scores[x.id],
            reverse=True,
        )

        return sorted_list

    logging.warning(f"There is no es scores for project : {project.id}")

    return list(documents)


def sort_by_es_score(
    project: Project, tablechoice: QuerySet[TableChoice]
) -> list[TableChoice]:
    """
    Sort tablechoice object by elasticsearch score.

    Parameters
    ----------
    project : Project object
        A project related with the keywords
    tablechoice: QuerySet[TableChoice]
        A set of tablechoice object, used to show table select page.

    Returns
    -------
    list[TableChoice]
        List of sorted tablechoice objects.
    """
    scores = get_es_scores(project)

    if scores:
        sorted_list = sorted(
            list(tablechoice),
            key=lambda x: scores[x.document.id],
            reverse=True,
        )

        return sorted_list

    logging.warning(f"There is no es scores for project : {project.id}")

    return list(tablechoice)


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


def get_topic_and_hdbscan_score(
    hdbscan_scores: list[float],
    project: Project,
    tablechoice: QuerySet[TableChoice],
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
    scores_dict = {}
    topic_scores_dict = {}

    list_id_docs = joblib.load(
        settings.ARTICLE_DATA / f"id_list_project_{project.id}.pkl"
    )

    for doc_id, score in zip(list_id_docs, hdbscan_scores):
        scores_dict[doc_id] = score

    selected_document_ids = [tc.document.id for tc in tablechoice]
    cluster_elements = ClusterElement.objects.filter(
        cluster__project=project, document_id__in=selected_document_ids
    )

    for cluster_e in cluster_elements:
        if cluster_e.cluster.order == -1:
            text_topic = cluster_e.cluster.topic

        else:
            text_topic = (
                "Topic "
                + str(cluster_e.cluster.order)
                + " : "
                + cluster_e.cluster.topic
            )

        topic_scores_dict[cluster_e.document.id] = {
            "topic": text_topic,
            "hdbscan_score": scores_dict[cluster_e.document.id] * 100,
        }

    return topic_scores_dict


async def select_most_faithful_chunk(query, answer, context_chunks):
    """
    Selects the chunk with the highest faithfulness score.

    Parameters:
    - query (str): The original user query.
    - answer (str): The generated answer from the RAG system.
    - context_chunks (List[str]): List of context chunks retrieved.

    Returns:
    - Tuple[str, float]: The most faithful chunk and its score.
    """
    scorer = FaithfulnesswithHHEM(llm=evaluator_llm)
    best_chunk = None
    highest_score = -1.0

    for chunk in context_chunks:
        sample = SingleTurnSample(
            user_input=query, response=answer, retrieved_contexts=[chunk]
        )
        score = await scorer.single_turn_ascore(sample)
        if score > highest_score:
            highest_score = score
            best_chunk = chunk

    return best_chunk, highest_score


async def apply_faithfulnesswithHHEM_scores(project_rag: ProjectRAG) -> None:
    """
    Assign faithfulnesswithHHEM scores to RAG answers and store best chunk as highlight.

    Parameters
    ----------
    project_rag : ProjectRAG
        Object used for rag documents answers.

    Notes
    -----
    Saves scores in `confidence_score` and sets best highlight in `citation`.
    """
    rag_documents = await sync_to_async(
        lambda: list(
            ProjectDocumentRAG.objects.filter(project_rag=project_rag)
        )
    )()

    query = project_rag.query

    for rag_document in rag_documents:
        citation_context = (
            rag_document.citation_context
            if rag_document.citation_context
            else [rag_document.citation]
        )

        best_chunk, score = await select_most_faithful_chunk(
            query, rag_document.answer, citation_context
        )

        rag_document.confidence_score = score
        rag_document.citation = best_chunk or "No highlight found."
        await sync_to_async(rag_document.save)()
