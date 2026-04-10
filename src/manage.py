#!/usr/bin/env python

import os
import sys

from config.path_setup import configure_source_roots


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    configure_source_roots()

    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Django is not importable from the configured source roots."
        ) from exc

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
