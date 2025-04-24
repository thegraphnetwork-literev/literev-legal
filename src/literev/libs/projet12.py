import csv
import os
import json
import logging
import random
import time
import psutil
import tracemalloc
from typing import Dict, List, Any

import requests
import tiktoken
from django.conf import settings
from literev.models import Cluster, Document
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Import Ragas pour le score de résumé (il faudra pensé à installer Ragas)
# from ragas.metrics import SummarizationScore
# from ragas.metrics.base import Metric
# from datasets import Dataset
RAGAS_AVAILABLE = True

logger = logging.getLogger(__name__)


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
    # "yi:34b": {
    #     "context_size": 128000,
    #     "encoding": "cl100k_base",
    # },
    "qwen2.5:32b": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
    "phi3:latest": {
        "context_size": 128000,
        "encoding": "cl100k_base",
    },
    # "deepseek-r1:32b": {
    #     "context_size": 128000,
    #     "encoding": "cl100k_base",
    # },
}
# Remplacer par :
MAX_TOKENS_RESPONSE = 250 # Temporaire car je ne connais pas la valeur pour le moment
RANDOM_K = 27 

# def get_token_limit(model_name: str) -> int:
#     """Calcule dynamiquement la limite de tokens pour un modèle donné"""
#     model_spec = MODEL_SPECS.get(model_name, {"context_size": 128000})
#     return model_spec["context_size"] - MAX_TOKENS_RESPONSE - 200  # Marge de sécurité

def call_model(prompt: str, api_key: str, model_name: str) -> str:
    """
    Call a specified LLM model with a given prompt.
    
    Parameters
    ----------
    prompt : str
        The prompt to send to the model
    api_key : str
        API key for authentication
    model_name : str
        Name of the model to use (must be a key in MODEL_SPECS)
        
    Returns
    -------
    str
        The model's response or an error message
    """
    url = "https://hactar.unige.ch/api/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    
    # A décomenter quand on aura ajouter le nombre max de token par model dans le dictionnaire MODEL_SPECS
    # model_spec = MODEL_SPECS.get(model_name, {})
    # max_tokens = model_spec.get("max_tokens_response", MAX_TOKENS_RESPONSE)
    max_tokens = MAX_TOKENS_RESPONSE # Il faudra changer cela qu'on on connaîtra le nombre de token max de chaque LLM
    
    data = {
        "model": model_name,
        "messages": [
            {
                "role": "user",
                "content": prompt,
            }
        ],
        "max_tokens": max_tokens,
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
        return "[Erreur d'appel API]"
    except json.JSONDecodeError as e:
        logger.error(f"[{model_name}] Failed to decode response: {e}")
        return "[Erreur de décodage JSON]"

# Stocke toute les informations utile lié à un résumé
class SummaryData:
    """
    Classe pour stocker et manipuler les données de résumé générées par différents modèles LLM.
    """
    def __init__(self, cluster_id, model_name, summary):
        self.cluster_id = cluster_id
        self.model_name = model_name
        self.summary = summary
        self.length = len(summary.split())
        self.similarity_with_others = None
        self.readability_score = None
        self.specificity_score = None
        self.ragas_score = None
        self.execution_time = None
        self.memory_usage = None

    def to_dict(self):
        """Convertit l'objet en dictionnaire pour l'exportation."""
        return {
            "cluster_id": self.cluster_id,
            "model_name": self.model_name,
            "summary": self.summary,
            "length": self.length,
            "similarity_with_others": self.similarity_with_others,
            "readability_score": self.readability_score,
            "specificity_score": self.specificity_score,
            "ragas_score": self.ragas_score,
            "execution_time": self.execution_time,
            "memory_usage": self.memory_usage
        }

def measure_performance(func):
    """
    Fonction qui mesure le temps d'exécution et l'utilisation de la mémoire
    
    Parameters
    ----------
    func : callable
        La fonction à mesurer
        
    Returns
    -------
    callable
        Fonction décorée avec mesures de performance
    """
    def wrapper(*args, **kwargs):
        # Démarrer le suivi de la mémoire
        tracemalloc.start()
        
        # Mesurer le temps de début
        start_time = time.time()
        
        # Exécuter la fonction
        result = func(*args, **kwargs)
        
        # Mesurer le temps de fin
        end_time = time.time()
        execution_time = end_time - start_time
        
        # Mesurer l'utilisation de la mémoire
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        
        # Conversion en MB pour plus de lisibilité
        memory_usage_mb = peak / (1024 * 1024)
        
        # Ajouter les mesures de performance au résultat si c'est un SummaryData
        if isinstance(result, SummaryData):
            result.execution_time = round(execution_time, 3)
            result.memory_usage = round(memory_usage_mb, 2)
        
        # Log des performances
        logger.info(f"Fonction {func.__name__} exécutée en {execution_time:.3f} secondes")
        logger.info(f"Utilisation maximale de mémoire: {memory_usage_mb:.2f} MB")
        
        return result
    
    return wrapper

# def calculate_ragas_score(summary_text: str, original_texts: List[str]) -> float:
#     """
#     Calcule le score de résumé Ragas pour un texte donné.
    
#     Parameters
#     ----------
#     summary_text : str
#         Le résumé à évaluer
#     original_texts : List[str]
#         Les textes sources originaux à partir desquels le résumé a été généré
        
#     Returns
#     -------
#     float
#         Score de résumé Ragas (entre 0 et 1)
#     """
#     if not RAGAS_AVAILABLE:
#         logger.warning("Ragas n'est pas disponible pour calculer le score de résumé")
#         return None
    
#     try:
#         from ragas.metrics import summarization
#         from datasets import Dataset
        
#         # Combiner les textes originaux si nécessaire
#         context = " ".join(original_texts)
        
#         # Préparer les données dans le format attendu par Ragas 0.2.14
#         data = {
#             "context": [context],
#             "summary": [summary_text]
#         }
        
#         # Créer le dataset
#         dataset = Dataset.from_dict(data)
        
#         # Utiliser le module summarization pour calculer le score


#   -->      result = summarization.evaluate(dataset)
        
        
        
#         # Extraire le score
#         if isinstance(result, dict) and "score" in result:
#             return round(result["score"], 3)
#         else:
#             logger.warning(f"Format de résultat inattendu: {type(result)}")
#             return None
        
#     except Exception as e:
#         logger.error(f"Erreur lors du calcul du score Ragas: {e}")
#         return None
    
def test_multiple_llms(cluster_id, models_to_test=None, output_path=None):
    """
    Teste plusieurs LLMs sur un cluster spécifique et compare les résultats.
    
    Parameters
    ----------
    cluster_id : int
        ID du cluster à résumer
    models_to_test : list, optional
        Liste des modèles à tester. Si None, utilise tous les modèles disponibles.
    output_path : str, optional
        Chemin du fichier CSV pour sauvegarder les résultats. Si None, utilise la valeur par défaut.
        
    Returns
    -------
    list
        Liste des résultats de résumé avec leurs métriques
    """
    # Mesurer les performances globales
    start_time = time.time()
    tracemalloc.start()
    
    # Valeurs par défaut et validation des paramètres
    if models_to_test is None:
        models_to_test = list(MODEL_SPECS.keys())
    
    if output_path is None:
        output_path = os.path.join(settings.BASE_DIR, "cluster_summaries.csv")
    
    try:
        cluster = Cluster.objects.get(id=cluster_id)
    except Cluster.DoesNotExist:
        logger.error(f"Le cluster avec l'ID {cluster_id} n'existe pas")
        return []
    
    api_key = settings.HACTAR_API_KEY
    
    if not api_key and not settings.DEBUG:
        logger.error("Clé API manquante pour appeler les modèles LLM")
        return []
    
    # Génération des diffrents résumés avec différents modèles
    summaries = generate_model_summaries(cluster, models_to_test, api_key)
    
    # Utilisation de la mémoire
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    memory_usage_mb = peak / (1024 * 1024)
    
    # Mesurer le temps total
    total_time = time.time() - start_time
    
    # Log des perf
    logger.info(f"Test des modèles LLM terminé en {total_time:.3f} secondes")
    logger.info(f"Utilisation maximale de mémoire: {memory_usage_mb:.2f} MB")
    
    # Convertir les objets SummaryData en dictionnaires
    results = [summary.to_dict() for summary in summaries]
    
    return results

@measure_performance
def generate_summary_with_model(cluster, model, api_key):
    """
    Génère un résumé avec un modèle LLM spécifique et mesure les performances.
    
    Parameters
    ----------
    cluster : Cluster
        Objet Cluster à résumer
    model : str
        Nom du modèle à utiliser
    api_key : str
        Clé API pour les appels LLM
        
    Returns
    -------
    SummaryData
        Objet contenant le résumé et ses métriques
    """
    prompt = build_prompt(cluster, model_name=model)
    
    # Quand la clé ne fonctionne plus...
    # if settings.DEBUG and not api_key:
    #     summary_text = f"Résumé test pour le cluster {cluster.id} généré par {model}"
    # else:
    summary_text = call_model(prompt, api_key, model_name=model)
    
    # Créer un objet SummaryData pour ce résumé
    summary_obj = SummaryData(cluster.id, model, summary_text)
    
    return summary_obj

def generate_model_summaries(cluster, models, api_key):
    
    logger.info(f"Valeur de SAVE_SUMMARIES_TO_CSV: {getattr(settings, 'SAVE_SUMMARIES_TO_CSV', None)}")
    logger.info(f"Chemin CSV: {getattr(settings, 'SUMMARIES_CSV_PATH', None)}")
    
    """
    Génère des résumés avec différents modèles LLM et calcule leurs métriques.
    
    Parameters
    ----------
    cluster : Cluster
        Objet Cluster à résumer
    models : list
        Liste des noms de modèles à tester
    api_key : str
        Clé API pour les appels LLM
        
    Returns
    -------
    list
        Liste d'objets SummaryData
    """
    # TEMPORAIRE 
    
    SAVE_SUMMARIES_TO_CSV = True
    data_dir = os.environ.get('CONTAINER_VOLUME_DATA_DIR', '/opt/data/literev')
    SUMMARIES_CSV_PATH = os.path.join(data_dir, "cluster_summaries.csv")
    
    # Pour voir ci ça marche...
    logger.info(f"Chemin du fichier CSV: {SUMMARIES_CSV_PATH}")
    
    summary_objects = []

    # Récupérer les textes originaux du cluster pour Ragas
    # original_texts = []
    # documents = Document.objects.filter(clusterelement__cluster=cluster)
    # for doc in documents:
    #     original_texts.append(doc.preprocessed_document)

    # Générer les résumés pour chaque modèle
    for model in models:
        logger.info(f"Appel du modèle {model} pour le cluster {cluster.id}")
        
        # Générer le résumé avec mesure de performance
        summary_obj = generate_summary_with_model(cluster, model, api_key)
        summary_objects.append(summary_obj)

    # Calculer les métriques
    if len(summary_objects) > 1:
        calculate_similarity(summary_objects)
    
    # Calculer les métriques pour chaque résumé
    for summary_obj in summary_objects:
        summary_obj.readability_score = calculate_readability(summary_obj.summary)
        summary_obj.specificity_score = calculate_specificity(summary_obj.summary, cluster)
        
        # # Calculer le score Ragas si disponible
        # if RAGAS_AVAILABLE:
        #     summary_obj.ragas_score = calculate_ragas_score(summary_obj.summary, original_texts)

    # Sauvegarder dans le CSV
    # if hasattr(settings, 'SAVE_SUMMARIES_TO_CSV') and settings.SAVE_SUMMARIES_TO_CSV:
    #     output_path = getattr(settings, 'SUMMARIES_CSV_PATH', 'cluster_summaries.csv')
    #     save_summaries_to_csv(summary_objects, output_path)
    
    if SAVE_SUMMARIES_TO_CSV:
        try:
            logger.info("\n\n\n\n\nTTTTTTTTTTTTTTTTTTTTTTTTTTTESTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT\n\n\n\n\n")
            # Assurez-vous que le répertoire existe
            os.makedirs(os.path.dirname(SUMMARIES_CSV_PATH), exist_ok=True)
            save_summaries_to_csv(summary_objects, SUMMARIES_CSV_PATH)
            logger.info(f"Fichier CSV sauvegardé avec succès à {SUMMARIES_CSV_PATH}")
        except Exception as e:
            logger.error(f"Erreur lors de la sauvegarde du CSV: {str(e)}")

    return summary_objects

def calculate_similarity(summary_objects):
    """
    Calcule la similarité entre les résumés.
    
    Parameters
    ----------
    summary_objects : list
        Liste d'objets SummaryData
    """
    # il met encore jamais arriver de me retrouver avec un seul cluster mais on sait jamais 
    if len(summary_objects) < 2:
        return
    
    texts = [obj.summary for obj in summary_objects]
    
    try:
        # TF-IDF + Cosine 
        vectorizer = TfidfVectorizer().fit_transform(texts)
        sim_matrix = cosine_similarity(vectorizer)
        
        for i, obj in enumerate(summary_objects):
            other_scores = [
                sim_matrix[i][j]
                for j in range(len(summary_objects)) if i != j
            ]
            avg_sim = sum(other_scores) / len(other_scores) if other_scores else 0
            obj.similarity_with_others = round(avg_sim, 3)
    except Exception as e:
        logger.error(f"Erreur lors du calcul de similarité: {e}")
        for obj in summary_objects:
            obj.similarity_with_others = None

def calculate_readability(text):
    """
    Calcule un score de lisibilité pour le texte (adaptation française).
    Plus le score est élevé, plus le texte est facile à lire.
    
    Parameters
    ----------
    text : str
        Texte à analyser
        
    Returns
    -------
    float
        Score de lisibilité
    """
    # Valider les entrées
    if not text or not isinstance(text, str):
        return 0
    
    try:
        import re
        
        # Compter les phrases
        sentences = re.split(r'[.!?]+', text)
        sentences = [s for s in sentences if s.strip()]
        sentence_count = len(sentences)
        if sentence_count == 0:
            return 0
        
        # Compter les mots
        words = text.split()
        word_count = len(words)
        if word_count == 0:
            return 0
        
        # Compter les syllabes (approximation pour le français)
        def count_syllables_fr(word):
            word = word.lower()
            # Comptage simplifié des voyelles consécutives comme une seule syllabe
            count = len(re.findall(r'[aeiouyéèêëàâäôöùûüïî]+', word))
            return max(1, count)  # Au moins 1 syllabe par mot
        
        syllable_count = sum(count_syllables_fr(word) for word in words)
        
        # Calcul adapté de Flesch pour le français
        asl = word_count / sentence_count  # Longueur moyenne des phrases
        asw = syllable_count / word_count  # Nombre moyen de syllabes par mot
        
        readability = 207 - 1.015 * asl - 73.6 * asw
        return round(readability, 2)
    
    except Exception as e:
        logger.error(f"Erreur lors du calcul de lisibilité: {e}")
        return 0

def calculate_specificity(summary_text, cluster):
    """
    Calcule à quel point le résumé contient des termes spécifiques du cluster.
    
    Parameters
    ----------
    summary_text : str
        Texte du résumé
    cluster : Cluster
        Objet Cluster contenant le topic
        
    Returns
    -------
    float
        Score de spécificité
    """
    if not summary_text or not cluster.topic:
        return 0
    
    try:
        # Récupérer les mots-clés du cluster
        cluster_keywords = set(cluster.topic.lower().split())
        
        # Récupérer les mots du résumé
        summary_words = set(summary_text.lower().split())
        
        # Calculer l'intersection
        common_words = cluster_keywords.intersection(summary_words)
        
        # Calculer le score de spécificité
        if len(cluster_keywords) == 0:
            return 0
        return round(len(common_words) / len(cluster_keywords), 2)
    
    except Exception as e:
        logger.error(f"Erreur lors du calcul de spécificité: {e}")
        return 0

def save_summaries_to_csv(summary_objects, output_path):
    """
    Sauvegarde les résumés et leurs métriques dans un fichier CSV.
    
    Parameters
    ----------
    summary_objects : list
        Liste d'objets SummaryData
    output_path : str
        Chemin du fichier CSV
    """
    logger.info(f"Tentative de sauvegarde dans {output_path}")
    try:
        logger.info(f"Création du répertoire {os.path.dirname(os.path.abspath(output_path))}")
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        logger.info("Répertoire créé ou existant, vérification du fichier")
        
        file_exists = os.path.isfile(output_path)
        logger.info(f"Le fichier existe : {file_exists}")
        
        with open(output_path, mode='a', newline='', encoding='utf-8') as file:
            logger.info("Fichier ouvert avec succès")
            writer = csv.writer(file)

            # Écrire l'en-tête seulement si le fichier est nouveau
            if not file_exists:
                writer.writerow([
                    "cluster_id", "model_name", "summary", "length",
                    "similarity_with_others", "readability_score", "specificity_score",
                    "ragas_score", "execution_time", "memory_usage"
                ])

            # Écrire les données de résumé
            for obj in summary_objects:
                writer.writerow([
                    obj.cluster_id,
                    obj.model_name,
                    obj.summary,
                    obj.length,
                    obj.similarity_with_others,
                    obj.readability_score,
                    obj.specificity_score,
                    obj.ragas_score,
                    obj.execution_time,
                    obj.memory_usage
                ])

        logger.info(f"Résumés sauvegardés dans {output_path}")
    
    except Exception as e:
        logger.error(f"Erreur lors de la sauvegarde des résumés dans CSV: {e}")
        logger.error(f"Type d'erreur : {type(e)}")
        # Pour les erreurs de permission
        logger.info(f"Permissions actuelles: {os.access(os.path.dirname(output_path), os.W_OK)}")

def compare_cluster_with_models(cluster_id, models=None):
    """
    Fonction principale pour comparer les résumés de différents modèles sur un cluster.
    
    Parameters
    ----------
    cluster_id : int
        ID du cluster à analyser
    models : list, optional
        Liste des modèles à tester
        
    Returns
    -------
    dict
        Résultats de la comparaison
    """
    # Mesurer les performances globales
    start_time = time.time()
    process = psutil.Process(os.getpid())
    initial_memory = process.memory_info().rss / (1024 * 1024)  # en MB
    
    results = test_multiple_llms(cluster_id=cluster_id, models_to_test=models)
    
    # Mesurer les performances finales
    end_time = time.time()
    final_memory = process.memory_info().rss / (1024 * 1024)  # en MB
    total_execution_time = round(end_time - start_time, 3)
    memory_usage = round(final_memory - initial_memory, 2)
    
    # Résumé des résultats
    summary = {
        "cluster_id": cluster_id,
        "models_compared": len(results),
        "total_execution_time": total_execution_time,
        "total_memory_usage": memory_usage,
        "best_readability": {"model": None, "score": 0},
        "best_specificity": {"model": None, "score": 0},
        "most_similar": {"model": None, "score": 0},
        "best_ragas_score": {"model": None, "score": 0},
        "fastest_model": {"model": None, "time": float('inf')},
        "most_efficient_model": {"model": None, "memory": float('inf')},
    }
    
    # Trouver les meilleurs modèles selon chaque métrique
    for result in results:
        # Meilleure lisibilité (plus haut score)
        if result["readability_score"] > summary["best_readability"]["score"]:
            summary["best_readability"] = {
                "model": result["model_name"],
                "score": result["readability_score"]
            }
            
        # Meilleure spécificité (plus haut score)
        if result["specificity_score"] > summary["best_specificity"]["score"]:
            summary["best_specificity"] = {
                "model": result["model_name"],
                "score": result["specificity_score"]
            }
            
        # Plus grande similarité avec les autres (consensus)
        if result["similarity_with_others"] and result["similarity_with_others"] > summary["most_similar"]["score"]:
            summary["most_similar"] = {
                "model": result["model_name"],
                "score": result["similarity_with_others"]
            }
            
        # Meilleur score Ragas
        if result["ragas_score"] and result["ragas_score"] > summary["best_ragas_score"]["score"]:
            summary["best_ragas_score"] = {
                "model": result["model_name"],
                "score": result["ragas_score"]
            }
            
        # Modèle le plus rapide
        if result["execution_time"] and result["execution_time"] < summary["fastest_model"]["time"]:
            summary["fastest_model"] = {
                "model": result["model_name"],
                "time": result["execution_time"]
            }
            
        # Modèle le plus économe en mémoire
        if result["memory_usage"] and result["memory_usage"] < summary["most_efficient_model"]["memory"]:
            summary["most_efficient_model"] = {
                "model": result["model_name"],
                "memory": result["memory_usage"]
            }
    
    return {
        "summary": summary,
        "detailed_results": results
    }
    
def build_prompt(cluster: Cluster, model_name: str) -> str:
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

    prompt_fragments = []
    model_spec = MODEL_SPECS.get(model_name, {"encoding": "cl100k_base"})
    enc = tiktoken.get_encoding(model_spec["encoding"])
    # token_limit = get_token_limit(model_name)
    token_limit = 10000 # Je ne connais pas la limite actuel de chaque model donc ce sera une constante pour le moment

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

    documents = Document.objects.filter(clusterelement__cluster=cluster)

    for i, document in enumerate(documents, start=1):
        abstract_words = document.preprocessed_document.split()

        if len(abstract_words) > RANDOM_K:
            rnd_index = random.randrange(len(abstract_words) - RANDOM_K)
            document_abstract = " ".join(
                abstract_words[rnd_index : rnd_index + RANDOM_K]
            )
        else:
            logger.warning(
                f"Document {i} does not have enough abstract words."
            )
            document_abstract = " ".join(abstract_words)

        document_context = document_context_template.format(
            context=document_abstract
        )
        prompt_fragments.append(document_context)

        if (len(enc.encode(prompt + "".join(prompt_fragments)))) > token_limit:
            logger.warning("Reached token limit; stopping addition of further documents.")
            break

    full_prompt = prompt + "\n".join(prompt_fragments) + prompt_constraints
    logger.info(
        f"length of full prompt for cluster summary : {len(enc.encode(full_prompt))}"
    )

    return full_prompt

# Pas encore finis
# def save_comparison_results_to_csv(comparison_results, output_path):
#     """
#     Sauvegarde les résultats de comparaison dans un fichier CSV.
    
#     Parameters
#     ----------
#     comparison_results : dict
#         Dictionnaire contenant le résumé des comparaisons
#     output_path : str
#         Chemin du fichier CSV
#     """
#     summary = comparison_results["summary"]
    
#     try:
#         os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        
#         with open(output_path, mode='w', newline='', encoding='utf-8') as file:
#             writer = csv.writer(file)
            
#             # En-tête
#             writer.writerow([
#                 "cluster_id", "metric", "best_model", "score"
#             ])
            
#             # Données
#             cluster_id = summary["cluster_id"]
#             writer.writerow([cluster_id, "readability", summary["best_readability"]["model"], summary["best_readability"]["score"]])
#             writer.writerow([cluster_id, "specificity", summary["best_specificity"]["model"], summary["best_specificity"]["score"]])
#             writer.writerow([cluster_id, "similarity", summary["most_similar"]["model"], summary["most_similar"]["score"]])
#             writer.writerow([cluster_id, "ragas", summary["best_ragas_score"]["model"], summary["best_ragas_score"]["score"]])
#             writer.writerow([cluster_id, "execution_time", summary["fastest_model"]["model"], summary["fastest_model"]["time"]])
#             writer.writerow([cluster_id, "memory_usage", summary["most_efficient_model"]["model"], summary["most_efficient_model"]["memory"]])
        
#         logger.info(f"Résultats de comparaison sauvegardés dans {output_path}")
    
#     except Exception as e:
#         logger.error(f"Erreur lors de la sauvegarde des résultats de comparaison: {e}")
