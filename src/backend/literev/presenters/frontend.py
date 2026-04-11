from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.urls import reverse

from literev.services.frontend import get_frontend_asset_bundle

PAGE_TITLES = {
    "/": "LiteRev Legal",
    "/team/": "LiteRev Legal | Team",
    "/product/": "LiteRev Legal | Product",
    "/company/": "LiteRev Legal | Company",
    "/blog/": "LiteRev Legal | Blog",
}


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
