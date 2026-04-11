from __future__ import annotations

import json

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.urls import reverse

PAGE_TITLES = {
    "/": "LiteRev Legal",
    "/team/": "LiteRev Legal | Team",
    "/product/": "LiteRev Legal | Product",
    "/company/": "LiteRev Legal | Company",
    "/blog/": "LiteRev Legal | Blog",
}


@dataclass(frozen=True, slots=True)
class FrontendAssetBundle:
    """Frontend assets resolved from the React build manifest.

    Parameters
    ----------
    stylesheets : tuple[str, ...]
        CSS asset paths relative to Django's static root.
    scripts : tuple[str, ...]
        JavaScript asset paths relative to Django's static root.
    is_available : bool
        Whether the build manifest was found and parsed successfully.
    """

    stylesheets: tuple[str, ...]
    scripts: tuple[str, ...]
    is_available: bool

    @classmethod
    def empty(cls) -> FrontendAssetBundle:
        """Return an empty asset bundle."""
        return cls(stylesheets=(), scripts=(), is_available=False)


_manifest_cache: tuple[float | None, FrontendAssetBundle] | None = None


def reset_frontend_asset_bundle_cache() -> None:
    """Reset the cached frontend asset bundle."""
    global _manifest_cache
    _manifest_cache = None


def _get_manifest_path() -> Path:
    """Return the asset manifest path configured for the React build."""
    return Path(str(settings.FRONTEND_ASSET_MANIFEST_PATH))


def _normalize_asset_path(asset_path: str) -> str:
    """Normalize a CRA asset path for Django's static tag."""
    normalized_path = asset_path.lstrip("/")
    if normalized_path.startswith("static/"):
        return normalized_path.removeprefix("static/")
    return normalized_path


def _build_asset_bundle(manifest_data: dict[str, Any]) -> FrontendAssetBundle:
    """Create a normalized asset bundle from manifest data.

    Parameters
    ----------
    manifest_data : dict[str, Any]
        Parsed React asset manifest data.

    Returns
    -------
    FrontendAssetBundle
        Normalized static asset paths.
    """
    raw_entrypoints = manifest_data.get("entrypoints", [])
    if not isinstance(raw_entrypoints, list):
        return FrontendAssetBundle.empty()

    stylesheets: list[str] = []
    scripts: list[str] = []

    for entrypoint in raw_entrypoints:
        if not isinstance(entrypoint, str):
            continue
        normalized_path = _normalize_asset_path(entrypoint)
        if normalized_path.endswith(".css"):
            stylesheets.append(normalized_path)
        elif normalized_path.endswith(".js"):
            scripts.append(normalized_path)

    return FrontendAssetBundle(
        stylesheets=tuple(stylesheets),
        scripts=tuple(scripts),
        is_available=bool(stylesheets or scripts),
    )


def get_frontend_asset_bundle() -> FrontendAssetBundle:
    """Return the React asset bundle resolved from ``asset-manifest.json``.

    Returns
    -------
    FrontendAssetBundle
        Static assets for the Django-served React shell.
    """
    global _manifest_cache

    manifest_path = _get_manifest_path()
    if not manifest_path.exists():
        _manifest_cache = None
        return FrontendAssetBundle.empty()

    manifest_mtime = manifest_path.stat().st_mtime
    if _manifest_cache and _manifest_cache[0] == manifest_mtime:
        return _manifest_cache[1]

    try:
        manifest_data = json.loads(manifest_path.read_text())
    except json.JSONDecodeError:
        bundle = FrontendAssetBundle.empty()
    else:
        bundle = _build_asset_bundle(manifest_data)

    _manifest_cache = (manifest_mtime, bundle)
    return bundle


def _normalize_public_path(path: str) -> str:
    """Normalize a public route path for frontend shell lookups.

    Parameters
    ----------
    path : str
        Request path to normalize.

    Returns
    -------
    str
        Normalized path with a trailing slash.
    """
    if not path:
        return "/"

    return path if path.endswith("/") else f"{path}/"


def build_frontend_app_config(request: HttpRequest) -> dict[str, Any]:
    """Build the generic React app config for the Django shell.

    Parameters
    ----------
    request : HttpRequest
        Active Django request.

    Returns
    -------
    dict[str, Any]
        Serialized app config consumed by the React frontend.
    """
    return {
        "appName": "LiteRev Legal",
        "currentPath": request.path,
        "user": {
            "isAuthenticated": bool(request.user.is_authenticated),
            "email": getattr(request.user, "email", ""),
        },
        "urls": {
            "home": reverse("home"),
            "search": reverse("search"),
            "team": reverse("team"),
            "product": reverse("product"),
            "company": reverse("company"),
            "blog": reverse("blog"),
            "login": reverse("account_login"),
            "logout": reverse("account_logout"),
        },
    }


def build_frontend_page_title(request: HttpRequest) -> str:
    """Build the initial document title for the React shell.

    Parameters
    ----------
    request : HttpRequest
        Active Django request.

    Returns
    -------
    str
        Initial HTML document title for the current public route.
    """
    normalized_path = _normalize_public_path(request.path)
    return PAGE_TITLES.get(normalized_path, PAGE_TITLES["/"])


def build_frontend_shell_context(request: HttpRequest) -> dict[str, Any]:
    """Build the Django template context for the shared React shell.

    Parameters
    ----------
    request : HttpRequest
        Active Django request.

    Returns
    -------
    dict[str, Any]
        Template context for ``react_shell.html``.
    """
    asset_bundle = get_frontend_asset_bundle()

    return {
        "frontend_assets_missing": not asset_bundle.is_available,
        "react_app_config": build_frontend_app_config(request),
        "react_page_title": build_frontend_page_title(request),
        "react_scripts": asset_bundle.scripts,
        "react_stylesheets": asset_bundle.stylesheets,
    }
