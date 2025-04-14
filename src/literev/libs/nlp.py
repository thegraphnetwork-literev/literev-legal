from __future__ import annotations

import json
import logging

import joblib
import numpy as np
import requests
import tiktoken

from django.conf import settings

from literev.libs.rag_pdf import PDFRAG
from literev.models import (
    Cluster,
    ClusterElement,
    Document,
    Project,
    ProjectDocumentRAG,
    ProjectRAG,
)

# Pour mes tests
from .models import ClusterSummary
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

logger = logging.getLogger(__name__)


def get_top_documents_from_cluster(
    cluster: Cluster, n: int = 10
) -> list[Document]:
    """
    Get the n most relevant documents from a cluster based on HDBSCAN probabilities.

    Parameters
    ----------
    cluster : Cluster
        The cluster to analyze
    n : int, optional
        Number of documents to return, by default 10

    Returns
    -------
    list[Document]
        List of the n most relevant Document objects
    """
    try:
        # Load saved HDBSCAN scores and document IDs
        hdbscan_scores = joblib.load(
            settings.ARTICLE_DATA
            / f"hdbscan_scores_project_{cluster.project.id}.pkl"
        )
        list_id_docs = joblib.load(
            settings.ARTICLE_DATA / f"id_list_project_{cluster.project.id}.pkl"
        )

        # Get documents in this cluster
        cluster_elements = ClusterElement.objects.filter(cluster=cluster)
        cluster_doc_ids = [elem.document.id for elem in cluster_elements]

        # Get indices of documents in this cluster
        cluster_indices = [
            list_id_docs.index(doc_id) for doc_id in cluster_doc_ids
        ]

        # Get probabilities for documents in this cluster
        cluster_probs = hdbscan_scores[cluster_indices]

        # Sort by probability and get top n
        top_indices = np.argsort(cluster_probs)[-n:][::-1]
        top_doc_ids = [cluster_doc_ids[i] for i in top_indices]

        # Get Document objects
        top_documents = Document.objects.filter(id__in=top_doc_ids)

        # Sort documents by their probability
        prob_dict = dict(zip(top_doc_ids, cluster_probs[top_indices]))
        sorted_documents = sorted(
            top_documents, key=lambda x: prob_dict[x.id], reverse=True
        )

        logger.info(
            f"Found {len(sorted_documents)} relevant documents for cluster {cluster.id}"
        )
        return sorted_documents

    except FileNotFoundError as e:
        logger.error(
            f"Could not load HDBSCAN data for project {cluster.project.id}"
        )
        logger.error(e)
        return Document.objects.filter(clusterelement__cluster=cluster)[:n]


# Available models from hactar.unige.ch
MODEL_SPECS = {
    "mistral-small3.1:24b": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
    "llama3.3:latest": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
    "yi:34b": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
    "qwen2.5:32b": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
    "phi3:latest": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
    "deepseek-r1:32b": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
}

LLM_MODEL = "mistral-small3.1:24b"
MAX_TOKENS_RESPONSE = 250

# Get model specs with fallback values
current_model = MODEL_SPECS.get(
    LLM_MODEL, {"context_size": 128000, "encoding": "cl100k_base"}
)
LLM_MODEL_MAX_TOKENS = current_model["context_size"]
TOKEN_LIMIT = LLM_MODEL_MAX_TOKENS - MAX_TOKENS_RESPONSE - 200
RANDOM_K = 27


def call_model(prompt: str, api_key: str, model_name: str = LLM_MODEL) -> str:
    """
    Call a specified LLM model with a given prompt.
    """
    url = "https://hactar.unige.ch/api/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    data = {
        "model": model_name,
        "messages": [
            {
                "role": "user",
                "content": prompt,
            }
        ],
        "max_tokens": MAX_TOKENS_RESPONSE,
        "temperature": 0.0,
    }

    try:
        response = requests.post(url, headers=headers, json=data)
        response.raise_for_status()
        result = response.json()

        if "choices" in result and len(result["choices"]) > 0:
            return result["choices"][0]["message"]["content"]
        else:
            logger.error(f"[{model_name}] Unexpected API response: {result}")
            return "[Erreur : réponse inattendue]"

    except requests.exceptions.RequestException as e:
        logger.error(f"[{model_name}] API request failed: {e}")
        return "[Erreur d’appel API]"
    except json.JSONDecodeError as e:
        logger.error(f"[{model_name}] Failed to decode response: {e}")
        return "[Erreur de décodage JSON]"



def multi_llm_topic_description(cluster: Cluster, models: list[str], api_key: str) -> dict[str, str]:
    prompt = build_prompt(cluster)
    summaries = {}

    for model in models:
        logger.info(f"Appel du modèle {model}")
        summary = call_model(prompt, api_key, model_name=model)
        summaries[model] = summary

        # Enregistrer dans la base de données
        ClusterSummary.objects.create(
            cluster=cluster,
            model_name=model,
            summary=summary,
            length=len(summary.split())
        )

    # Comparaison pairwise entre les résumés (optionnel, à ajouter dans une autre fonction)
    return summaries

def update_similarity_scores(cluster: Cluster):
    summaries = ClusterSummary.objects.filter(cluster=cluster)
    texts = [s.summary for s in summaries]
    model_names = [s.model_name for s in summaries]

    if len(texts) < 2:
        return  # pas de comparaison possible

    # TF-IDF + Cosine
    vectorizer = TfidfVectorizer().fit_transform(texts)
    sim_matrix = cosine_similarity(vectorizer)

    for i, s in enumerate(summaries):
        other_scores = [
            sim_matrix[i][j]
            for j in range(len(summaries)) if i != j
        ]
        avg_sim = sum(other_scores) / len(other_scores)
        s.similarity_with_others = avg_sim
        s.save()



def build_prompt(cluster: Cluster) -> str:
    """
    Build a prompt for summarizing a cluster of law cases.

    Constructs a prompt to describe a cluster of law cases based on a predefined
    template. The function collects context from documents associated with the cluster
    and ensures the resulting prompt respects the model's token limit.

    Parameters
    ----------
    cluster : Cluster
        A Cluster object containing the topic and associated documents.

    Returns
    -------
    str
        A complete prompt formatted for LLM consumption.

    Notes
    -----
    - The function selects up to `RANDOM_K` words randomly from each document's preprocessed
      text for inclusion in the prompt.
    - If the token limit (`TOKEN_LIMIT`) is exceeded, additional documents are excluded.
    - Prompts are generated in French and include specific constraints to maintain
      response quality.

    Examples
    --------
    >>> cluster = Cluster.objects.get(id=1)
    >>> prompt = build_prompt(cluster)
    >>> print(prompt)
    """

    prompt_fragments: list[str] = []
    enc = tiktoken.get_encoding(
        MODEL_SPECS.get(LLM_MODEL, {}).get("encoding", "cl100k_base")
    )

    prompt_template = (
        "Provide a clear and concise general description based on the following "
        "most important keywords: {keywords} from a cluster containing "
        "law cases from the canton of Geneva in Switzerland. The summary must "
        "represent all law cases collectively and not be based only on a single one. "
        "In addition to the most important keywords, use "
        "the following additional context coming from the law cases contained in this cluster:"
        "\n"
    )

    prompt_constraints = (
        "Ensure the response maintains a narrative voice suitable for a general "
        "description while minimizing the use of pronouns. "
        "Avoid: unnecessary introductions and redundancies, using quotes, backticks, "
        "cluster's keywords and names of individuals, and words such as topic, case, "
        "we propose, proposing, we, this report. Summarize in exactly "
        "two sentences, ensuring no redundancy between sentences. "
        "Write the response in French."
    )

    document_context_template = "{context}.\n"

    prompt = prompt_template.format(keywords=cluster.topic)

    documents = get_top_documents_from_cluster(cluster, n=15)
    documents_ids = [doc.id for doc in documents]

    logger.info(
        f"Using top {len(documents)} most relevant documents from cluster {cluster.id}"
    )

    logger.info(f"project_id : {cluster.project.id}")
    project = Project.objects.get(id=cluster.project.id)
    project.step = "asking-rag"
    project.save()

    project_rag = ProjectRAG.objects.create(
        query=cluster.topic,
        project=project,
        status="in-progress",
    )

    project_rag = ProjectRAG.objects.get(id=project_rag.id)
    rag = PDFRAG(
        project_rag_id=project_rag.id,
        document_ids=documents_ids,
    )
    rag.run()

    for i, document in enumerate(documents, start=1):
        rag_project_document, _ = ProjectDocumentRAG.objects.get_or_create(
            project_rag=project_rag,
            document=document,
        )

        print(f"Rag Project answer : {rag_project_document.answer}")
        if not rag_project_document.answer:
            logger.warning(f"Document {i} does not have an answer. Skipping.")
            continue

        document_context = document_context_template.format(
            context=rag_project_document.answer
        )
        prompt_fragments.append(document_context)

        if (len(enc.encode(prompt + "".join(prompt_fragments)))) > TOKEN_LIMIT:
            logger.warning(
                "Reached token limit; stopping addition of further documents."
            )
            break  # Stop adding documents if token limit is exceeded

    full_prompt = prompt + "\n".join(prompt_fragments) + prompt_constraints
    logger.info(
        f"length of full prompt for cluster summary : {len(enc.encode(full_prompt))}"
    )

    return full_prompt


def nlp_topic_description(
    cluster: Cluster, api_key: str = settings.HACTAR_API_KEY
) -> str:
    """
    Generate a topic description based on topic keywords using a LLM model.

    Parameters
    ----------
    cluster : Cluster
        A Cluster model instance.

    Returns
    -------
    str
        A description generated by an LLM based on the input keywords.

    Notes
    -----
    This function returns a dummy text if the application is in development
    mode (DEBUG) and there's no HACTAR_KEY configured in the settings.

    Examples
    --------
    >>> input_keywords = ["technology", "innovation", "future"]
    >>> description = nlp_topic_description(input_keywords)
    >>> logger.info(description)
    "This is a dev mode dummy summary text for topic keywords: technology,
    innovation, future"
    """
    if settings.DEBUG and not api_key:
        # returns dummy text if dev mode and there's no openai api key
        return (
            "This is a dev mode dummy summary text for topic keywords: "
            f"{cluster.topic}."
        )

    prompt = build_prompt(cluster)

    return call_model(prompt=prompt, api_key=api_key)
