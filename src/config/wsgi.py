import os

from django.core.wsgi import get_wsgi_application

from config.path_setup import configure_source_roots

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")
configure_source_roots()

application = get_wsgi_application()
