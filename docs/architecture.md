# Architecture Overview

## What The System Does

`literev-legal` helps users search, normalize, cluster, refine, and question French legal decisions.
The user-facing flow is still Django-first, but the core reusable algorithms now live in repo-root `libs/` packages so they can be tested without importing Django.

## Source Roots

```text
src/
  config/                  Django bootstrapping, settings, ASGI/WSGI/Celery
  literev/                 Django app: models, views, API, tasks
    services/             Django orchestration and settings-backed adapters
    repositories/         ORM/file persistence helpers
    presenters/           HTML-safe and template-facing formatting helpers
  literev_core/           compatibility wrappers during the extraction cutover

libs/
  lt_contracts/           shared dataclasses and protocols
  lt_query/               Boolean query parsing and Elasticsearch DSL generation
  lt_search/              Elasticsearch collection and metadata extraction
  lt_preprocessing/       language detection and text cleanup
  lt_clustering/          TF-IDF, PaCMAP, HDBSCAN, Optuna orchestration
  lt_refinement/          sorting, highlighting, topic-score shaping, chunking helpers
  lt_rag/                 framework-free RAG payload, chunking, and cache helpers
  lt_legal/               French legal sentence splitting and major/minor extraction
```

`src/config/path_setup.py` is responsible for adding the repo-root `libs/` directory to `sys.path` before Django imports start in `manage.py`, `wsgi.py`, `asgi.py`, and `celery.py`.

## Dependency Direction

The intended dependency graph is one-way:

```text
src/config + src/literev
        |
        v
     libs/lt_*
```

Rules:

- Code under `libs/` must not import Django, DRF, Celery, `django.conf.settings`, or modules from `src/literev/`.
- Django-specific orchestration belongs in `src/literev/services/`.
- ORM and file persistence belong in `src/literev/repositories/`.
- HTML rendering, `mark_safe`, and template-facing helpers belong in `src/literev/presenters/`.
- Compatibility wrappers may still exist in legacy modules during the cutover, but they should delegate into `libs/` rather than hosting new shared logic.

The import-boundary check in `tests/import_boundaries/` enforces this rule in CI.

## Runtime Architecture

```text
Browser / API client
        |
        v
Django views + DRF endpoints
        |
        v
Services / repositories / presenters
        |
        v
Pure libraries under libs/lt_*
        |
        +--> Elasticsearch
        +--> PostgreSQL via repositories
        +--> Redis / Celery workers
        +--> OpenAI / Hactar / Ollama backends
        +--> ChromaDB and other RAG storage
```

## End-to-End Data Flow

### 1. Query and Collection

```text
User query
  -> lt_query parses/validates Boolean syntax
  -> lt_search builds Elasticsearch requests and extracts metadata
  -> repositories persist Document rows
```

### 2. Preprocessing

```text
Document.raw_document_text
  -> lt_preprocessing language detection and cleanup
  -> repositories update prepared/preprocessed fields
```

### 3. Clustering

```text
Preprocessed corpus
  -> lt_clustering TF-IDF
  -> lt_clustering PaCMAP + HDBSCAN + Optuna
  -> Django app stores Cluster and ClusterElement rows
```

### 4. Refinement

```text
Selected documents
  -> lt_refinement highlights keywords, sorts by scores, shapes topic metadata
  -> Django app manages iterations, table-choice state, and persistence
```

### 5. RAG and Legal Extraction

```text
Question + selected corpus
  -> lt_rag prepares framework-free chunks, payload shaping, and cache keys
  -> lt_legal handles legal-domain sentence splitting and major/minor logic
  -> Django app coordinates model calls, persistence, and result presentation
```

## Testing and CI

The test split now mirrors the architecture:

- `tests/libs/lt_*/`: framework-free unit suites for each extracted library.
- `src/literev/tests/`: Django integration tests for views, tasks, models, and adapters.
- `tests/import_boundaries/`: enforcement that `libs/` stays Django-free.

The main GitHub Actions workflow now detects which `lt_*` packages changed, runs only the affected lib suites plus the boundary checks on pull requests, and runs the full app suite when Django-side code or shared tooling changes.
