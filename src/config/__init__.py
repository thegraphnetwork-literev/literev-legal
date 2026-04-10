from .path_setup import configure_source_roots

configure_source_roots()

__version__ = "0.12.0"  # semantic-release
from .celery import app as celery_app

__all__ = ("celery_app",)
