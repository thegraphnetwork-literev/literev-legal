from __future__ import annotations

import ast

from pathlib import Path

FORBIDDEN_ROOTS = {
    "django",
    "rest_framework",
    "asgiref",
    "django_stubs_ext",
    "literev",
    "config",
}


def test_root_libs_do_not_import_django_or_app_modules() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    offending_imports: list[str] = []
    for path in (repo_root / "libs").rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                root = module.split(".")[0]
                if root in FORBIDDEN_ROOTS:
                    offending_imports.append(
                        f"{path.relative_to(repo_root)} -> {module}"
                    )
    assert not offending_imports, offending_imports
