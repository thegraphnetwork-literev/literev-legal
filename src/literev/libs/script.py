import os

from pathlib import Path

import joblib
import optuna

from joblib import Parallel, delayed

from literev.libs.script_db import get_data
from literev.libs.script_utils import (
    _create_tfidf_matrix,
    _Objective,
    _pacmap_default,
    _retrieve_best_study,
)


def _optimize(objective, n_trials, storage):
    study = optuna.load_study(study_name=name, storage=storage)
    study.optimize(
        objective,
        gc_after_trial=True,
        catch=(AttributeError, ValueError),
        n_trials=n_trials,
    )


if __name__ == "__main__":
    number = 1
    data = get_data(number)
    corpuses = [corpus for _, __, corpus in data]
    print("------------------corpuses")
    print(type(corpuses))
    print(len(corpuses))

    tf_idf, tf_idf_sorted = _create_tfidf_matrix(corpuses)
    embedding_2d_array = _pacmap_default(tf_idf)

    print(type(tf_idf))
    user = os.environ.get("POSTGRES_DB_LITEREV", "postgres")
    password = os.environ.get("POSTGRES_PASSWORD_LITEREV", "literevqsx3409po")
    host = "172.24.0.3"  # os.environ.get("POSTGRES_HOST", "172.22.0.2")
    port = os.environ.get("POSTGRES_PORT", "35432")
    name = os.environ.get("POSTGRES_DB_LITEREV", "literev")

    storage = f"postgresql://{user}:{password}@" f"{host}:{port}/{name}"
    objective = _Objective(tf_idf)

    study = optuna.create_study(
        study_name=name,
        storage=storage,
        direction="maximize",
        load_if_exists=True,
    )

    r = Parallel(n_jobs=4)(
        [
            delayed(_optimize)(
                objective=objective, n_trials=5, storage=storage
            )
            for _ in range(5)
        ]
    )

    print("Number of finished trials: ", len(study.trials))

    best_study_clusterer = _retrieve_best_study(tf_idf, study)

    PKL_DATA = Path("/tmp/literev/pkl")

    os.makedirs(PKL_DATA, exist_ok=True)

    joblib.dump(
        best_study_clusterer,
        PKL_DATA / f"best_study_{number}.pkl",
    )

    joblib.dump(
        tf_idf,
        PKL_DATA / f"tf_idf_{number}.pkl",
    )

    joblib.dump(
        embedding_2d_array,
        PKL_DATA / f"embedding_{number}.pkl",
    )

    print(best_study_clusterer)
    print(type(best_study_clusterer))
#     print('Number of finished trials: ', len(study.trials))
#     print('Best trial:')
#     trial = study.best_trial
#     print('  Value: ', trial.value)
#     print('  Params: ')
#     for key, value in trial.params.items():
#         print('    {}: {}'.format(key, value))

# # Define a simple 2-dimensional objective function whose minimum value is -1 when (x, y) = (0, -1).
# def objective(trial):
#     x = trial.suggest_uniform('x', -100, 100)
#     y = trial.suggest_categorical('y', [-1, 0, 1])
#     return x**2 + y


# def optimize(n_trials):
#     study = optuna.load_study(study_name='joblib-quadratic', storage='sqlite:///example.db')
#     study.optimize(objective, n_trials=n_trials)


# if __name__ == '__main__':
#     # Let us minimize the objective function above.
#     print('Running 10 trials...')
#     study = optuna.create_study(study_name='joblib-quadratic', storage='sqlite:///example.db')

#     r = Parallel(n_jobs=-1)([delayed(optimize)(10) for _ in range(10)])

#     print('Number of finished trials: ', len(study.trials))
#     print('Best trial:')
#     trial = study.best_trial
#     print('  Value: ', trial.value)
#     print('  Params: ')
#     for key, value in trial.params.items():
#         print('    {}: {}'.format(key, value))
