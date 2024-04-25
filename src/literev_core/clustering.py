from __future__ import annotations

import logging

import hdbscan
import joblib
import numpy as np
import numpy.typing as npt
import optuna
import pandas as pd

from django.conf import settings

from literev.models import Project

from .cluster_utils import (
    Objective,
    create_tfidf_matrix,
    pacmap_default,
    retrieve_best_study,
)


def optimize(objective, n_trials, storage, name):
    study = optuna.load_study(study_name=name, storage=storage)
    study.optimize(
        objective,
        gc_after_trial=True,
        catch=(AttributeError, ValueError),
        n_trials=n_trials,
    )


def cluster(
    project: Project, corpuses: list[str]
) -> tuple[npt.NDArray[np.float_], hdbscan.HDBSCAN, pd.DataFrame]:
    PKL_PATH = settings.PKL_DATA
    try:
        best_study_clusterer = joblib.load(
            PKL_PATH / f"best_study_{project.pk}.pkl"
        )
        tf_idf, tf_idf_sorted = create_tfidf_matrix(corpuses)
        embedding_2d_array = pacmap_default(tf_idf)

    except:
        tf_idf, tf_idf_sorted = create_tfidf_matrix(corpuses)
        logging.info("tf idf created")
        embedding_2d_array = pacmap_default(tf_idf)
        logging.info("embedding done")

        db = settings.DATABASES["default"]
        if "postgres" in db["ENGINE"]:
            storage = (
                f"postgresql://{db['USER']}:{db['PASSWORD']}@"
                f"{db['HOST']}:{db['PORT']}/{db['NAME']}"
            )
        else:
            raise Exception(f"Unsupported database engine: {db['ENGINE']}")

        try:
            objective = Objective(tf_idf)  # , project)
        except Exception as e:
            logging.warning(e)
            logging.warning("objective error")
            raise (Exception)

        # run optimization
        study = optuna.create_study(
            study_name=f"study_{project.id}",
            storage=storage,
            direction="maximize",
            load_if_exists=True,
        )

        n_trials = settings.NUMBER_TRIALS

        optimize(objective, n_trials, storage, f"study_{project.id}")

        print("Number of finished trials: ", len(study.trials))

        logging.info("Optimization end", project.id)
        # extract best study
        best_study_clusterer = retrieve_best_study(project, tf_idf, study)

    return embedding_2d_array, best_study_clusterer, tf_idf_sorted
