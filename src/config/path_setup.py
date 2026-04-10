from __future__ import annotations

import sys

from pathlib import Path


def configure_source_roots() -> None:
    # Add the repository source roots to sys.path once.

    root_dir = Path(__file__).resolve().parent.parent.parent
    source_roots = (
        root_dir,
        root_dir / "src",
        root_dir / "libs",
    )

    for source_root in reversed(source_roots):
        source_root_str = str(source_root)
        if source_root_str not in sys.path:
            sys.path.insert(0, source_root_str)
