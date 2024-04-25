import logging
import os

from datetime import datetime
from pathlib import Path

import joblib
import optuna

from django.core.management.base import BaseCommand, CommandError
from joblib import Parallel, delayed

from .document_cluster_optimization import (
    _create_tfidf_matrix,
    _Objective,
    _pacmap_default,
    _retrieve_best_study,
)
from .fetch_documents import generate_database_uri, get_data

PKL_DATA = Path("/tmp/literev/pkl")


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

            os.makedirs(PKL_DATA, exist_ok=True)

            storage = generate_database_uri()

            data = get_data(number)

            corpuses = [corpus for _, __, corpus in data]

            tf_idf = _create_tfidf_matrix(
                corpuses
            )  # Assuming the second value can be ignored

            # joblib.dump(tf_idf, PKL_DATA / f"tf_idf{number}.pkl")
            # print("tf_idf_ saved")
            # joblib.dump(tf_idf_sorted, PKL_DATA / f"tf_idf_sorted_{number}.pkl")

            # print("starting to embedd")
            embedding_2d_array = _pacmap_default(tf_idf)
            joblib.dump(
                embedding_2d_array, PKL_DATA / f"embedding_2000{number}.pkl"
            )
            # print("embedding_2d_array saved")

            name = "study_project_2000(25)" + str(
                number
            )  # f"literev_study_{number}"
            objective = _Objective(tf_idf)
            # joblib.dump(
            #     objective, PKL_DATA / f"objective_{name}.pkl"
            # )
            # optuna.delete_study(study_name=name, storage=storage)
            study = optuna.create_study(
                study_name=name,  # TODO: Check this name
                storage=storage,
                direction="maximize",
                load_if_exists=True,
            )
            start = datetime.now()
            # It's important to manage threading if objects cannot be easily serialized
            with joblib.parallel_backend("threading", n_jobs=4):
                Parallel()(
                    [
                        delayed(self.optimize_study)(
                            objective, n_trials=5, storage=storage, name=name
                        )
                        for _ in range(5)
                    ]
                )
            # tf_idf = joblib.load()
            end = datetime.now()
            delta = end - start
            print(delta.total_seconds())

            study = optuna.load_study(study_name=name, storage=storage)
            best_study_clusterer = _retrieve_best_study(
                tf_idf, study
            )  # Ensure both tf_idf and study are passed

            joblib.dump(
                best_study_clusterer,
                PKL_DATA / f"best_study_2000(25){number}.pkl",
            )

            logging.info(
                "Document optimization process completed successfully."
            )
        except Exception as e:
            logging.error(f"An error occurred: {e}")
            raise CommandError(f"Error during document optimization: {e}")

    def optimize_study(self, objective, n_trials, storage, name):
        study = optuna.load_study(study_name=name, storage=storage)
        # objective = joblib.load(PKL_DATA / f"objective_{name}.pkl")
        study.optimize(
            objective,
            n_trials=n_trials,
            catch=(AttributeError, ValueError),
            gc_after_trial=True,
        )
        # return study
