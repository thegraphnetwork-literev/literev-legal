# New command to extract mineur majeur

import logging

import joblib

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count
from joblib import Parallel, delayed
from pathlib import Path

from literev.libs.collectors import ElasticSearchCollector
from literev.libs.parsing import extract_after_endroit
from literev.models import Cluster, Project
from rago.extensions.cache import CacheFile
import re


CHAMBERS_NAME = ["penal_court", "civil_court", "administrative_court"]
LLM_MODEL ="gpt-4.1-mini"
ENGINE_NAME = "openai"
TMP_DIR = Path("/tmp") / "rago"
TMP_DIR.mkdir(parents=True, exist_ok=True)
CACHE_FILE = CacheFile(target_dir=TMP_DIR / "documents")


SYSTEM_PROMPT = (
    "Tu es juriste. On te fournit des 'chunks' numérotés (CHUNK_i) d'un arrêt. "
    "Classe CHAQUE chunk en exactement UNE catégorie:\n"
    "- Majeure: règle de droit générale/applicable (loi, règlement, jurisprudence, standard, test, compétence, recevabilité).\n"
    "- Mineure: faits/circonstances de l'espèce, application de la règle aux faits, procédure concrète, montants/dates.\n"
    "Contraintes STRICTES:\n"
    "1) Sors UNIQUEMENT un JSON UTF-8 de la forme EXACTE: {\"majeure\": [...], \"mineure\": [...]}\n"
    "2) Utilise les clés au SINGULIER: \"majeure\" et \"mineure\" (pas de pluriel, pas d'autres clés).\n"
    "3) Chaque ID CHUNK_i apparaît UNE seule fois: soit dans \"majeure\", soit dans \"mineure\".\n"
    "4) N'invente pas d'IDs, n'ajoute aucun commentaire ni méta.\n"
    "Ambigu: choisis la fonction dominante; hésitation -> 'majeure' si une norme/standard clair est énoncé, sinon 'mineure'."
)

def extract_mineur_majeur(document):
    doc_id = getattr(document, "doc_id","")
    document_text = getattr(document, "document_text", "")

    if not doc_id:
        logging.info("There is no doc_id")
        procedure_type = getattr(document, "procedure_type", "")
        decision_type = getattr(document, "decision_type", "")
        logging.info (f"procedure_type: {procedure_type}, decision type: {decision_type}")
        return    
    try:
        # check if the doc has been processed
        key = f"classified_doc_{LLM_MODEL}_{doc_id}" 
        
        if CACHE_FILE.load(key):
            logging.info(f"skipping doc_id: {doc_id} because is cached")
            return
        document_text = normalize_text(document_text)
        # norm = normalize_text_hybrid(raw_text)        
        chunks = _get_sentences(document_text)
        logging.debug(f"[Doc {d.id}] sentences={len(sents)} chunks={len(chunks)}")

        majeures = []
        mineures: list[str] = []

        print("Starting MM Classification...")
        clf = classify_chunks_llm(chunks, openai_llm_call)
        majeures, mineures = materialize_classification(clf, chunks, order="document")
        logging.debug(f"[Doc {d.id}] majeures={len(majeures)} mineures={len(mineures)}")
        # persist to local cache (read-only to DB)
        DOC_CACHE.save(mm_cache_key(d.raw_document_id or f"doc_{d.id}"), {
            "raw_document_id": d.raw_document_id or f"doc_{d.id}",
            "results": [{"majeures": majeures, "mineures": mineures}],
            "pipeline": "colab",
            "meta": {"chunks": len(chunks), "sentences": len(sents)},
        })
        logging.debug(f"[CACHE-SAVE] {mm_cache_key(d.raw_document_id or f'doc_{d.id}')} items=1")
        print("MM classification completed successfully!")
    
    # Retrieval fragments: use ONLY mineures; if none, skip answering for this doc
    mineures_clean = [t for t in mineures if isinstance(t, str) and t.strip()]
    
    if mineures_clean:
        frags = mineures_clean
        logging.debug(f"[Doc {d.id}] fragments_for_answering(mineures-only)={len(frags)}")
        ans = ans_client.get_answer(query, frags)
        skipped_due_to_no_mineures = False
    else:
        frags = []
        ans = {"answer": "Réponse non disponible", "citation": "", "citation_context": []}
        skipped_due_to_no_mineures = True
        logging.debug(f"[Doc {d.id}] skipping answering: no mineures → forcing 'Réponse non disponible'")

    except Exception as e:
        logging.error(f"An error has ocurred {e}")
        # save in cache failed
    if PERSIST_CACHE:
            DOC_CACHE.save(mm_cache_key(d.raw_document_id or f"doc_{d.id}"), {
                "raw_document_id": d.raw_document_id or f"doc_{d.id}",
                "results": [],
                "valid": False,
                "pipeline": "colab",
                "meta": {"chunks": len(chunks), "sentences": len(sents)},
            })
            logging.debug(f"[CACHE-SAVE] {mm_cache_key(d.raw_document_id or f'doc_{d.id}')} items=0")


class Command(BaseCommand):
    help = "Extract mineur and majeur from documents"
    
    def add_arguments(self, parser):
        parser.add_argument(
            "--index-name",
            type=str,
            required=True,
            help="The name of the legal chamber to generate embeddings for.",
        )
        parser.add_argument(
            "--max-workers",
            type=str,
            required=False,
            help="How many threads should work in parallel.",
            default=2,
        )
    
    def handle(
        self, *args, **options
    ) -> None:  # removed *args: Any, **options: Any because linter
        index_name = options["index_name"]
        llm_model = LLM_MODEL

        if index_name not in CHAMBERS_NAME:
            logging.error(
                f"index_name must be one of the following: {CHAMBERS_NAME}"
            )
            raise
        
        max_workers = int(options["max_workers"])

        if max_workers > 8:
            logging.error("Please provide a smaller max-workers")
            raise
            
        collector = ElasticSearchCollector(index_name=index_name)

        try: 
            start_time = time.time()
            documents = collector.collect_al_documents()

            if not documents:
                logging.error("No documents to porcess.")
                raise
            
            with joblib.parallel_backend("threading", n_jobs=max_workers):
                Parallel()(
                    [
                        delayed(extract_mineur_majeur)(
                            document
                        )
                        for document in documents
                    ]
                )


        except Exception as e:
            logging.error(f"Chunking failed {e}")


        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(levelname)s - %(message)s",
        )
        logging.info("Starting to fill order field in Cluster object Model DB")

        try:
            UNCLASSIFIED_PAPERS_TOPIC = "unclassified papers"

            for project in Project.objects.all():
                clusters_in_project = Cluster.objects.filter(project=project)

                if not clusters_in_project:
                    continue
                grouped_clusters = clusters_in_project.annotate(
                    total_documents=Count("clusterelement__document"),
                ).order_by("-total_documents", "topic")

                index = 0
                for cluster in grouped_clusters:
                    if cluster.topic == UNCLASSIFIED_PAPERS_TOPIC:
                        continue
                    index += 1
                    cluster.order = index
                    cluster.save()

        except Exception as e:
            logging.error(f"An error occurred: {e}")
            raise CommandError("Error during filling order in CLuster object")
