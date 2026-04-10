import os

from django.core.asgi import get_asgi_application

from config.path_setup import configure_source_roots

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")
configure_source_roots()

application = get_asgi_application()
