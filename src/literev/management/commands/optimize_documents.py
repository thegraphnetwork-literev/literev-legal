import logging
import os

from pathlib import Path

import joblib
import optuna

from django.core.management.base import BaseCommand, CommandError
from joblib import Parallel, delayed

from .document_cluster_optimization import (
    _create_tfidf_matrix,
    _Objective,
    _retrieve_best_study,
)
from .fetch_documents import generate_database_uri, get_data


class Command(BaseCommand):
    help = "Optimizes document clustering using advanced text analysis techniques."

    def handle(self, *args, **options):
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(levelname)s - %(message)s",
        )
        logging.info("Starting the document optimization process...")

        try:
            number = 1

            storage = generate_database_uri()

            data = get_data(number)

            corpuses = [corpus for _, __, corpus in data]

            tf_idf, _ = _create_tfidf_matrix(
                corpuses
            )  # Assuming the second value can be ignored

            study = optuna.create_study(
                study_name="literev",  # TODO: Check this name
                storage=storage,
                direction="maximize",
                load_if_exists=True,
            )

            # It's important to manage threading if objects cannot be easily serialized
            with joblib.parallel_backend("threading", n_jobs=4):
                Parallel()(
                    [
                        delayed(self.optimize_study)(study, tf_idf, 5, storage)
                        for _ in range(5)
                    ]
                )

            best_study_clusterer = _retrieve_best_study(
                tf_idf, study
            )  # Ensure both tf_idf and study are passed

            PKL_DATA = Path("/tmp/literev/pkl")
            os.makedirs(PKL_DATA, exist_ok=True)
            joblib.dump(
                best_study_clusterer, PKL_DATA / f"best_study_{number}.pkl"
            )

            logging.info(
                "Document optimization process completed successfully."
            )
        except Exception as e:
            logging.error(f"An error occurred: {e}")
            raise CommandError(f"Error during document optimization: {e}")

    def optimize_study(self, study, tf_idf, n_trials, storage):
        objective = _Objective(tf_idf)
        study.optimize(
            objective,
            n_trials=n_trials,
            catch=(AttributeError, ValueError),
            gc_after_trial=True,
        )
        return study
