from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.urls import reverse

from literev.services.frontend import get_frontend_asset_bundle

PUBLIC_PAGE_TITLES: dict[str, str] = {
    "home": "LiteRev Legal",
    "team": "LiteRev Legal | Team",
    "product": "LiteRev Legal | Product",
    "company": "LiteRev Legal | Company",
    "blog": "LiteRev Legal | Blog",
}


def build_public_page_props(
    request: HttpRequest, page_name: str
) -> dict[str, Any]:
    """Build the React props for a public page shell.

    Parameters
    ----------
    request : HttpRequest
        Active Django request.
    page_name : str
        Public frontend page key.

    Returns
    -------
    dict[str, Any]
        Serialized props consumed by the React app.
    """
    page_title = PUBLIC_PAGE_TITLES[page_name]

    return {
        "page": page_name,
        "pageTitle": page_title,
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


def build_public_page_context(
    request: HttpRequest, page_name: str
) -> dict[str, Any]:
    """Build the Django template context for a React-served public page.

    Parameters
    ----------
    request : HttpRequest
        Active Django request.
    page_name : str
        Public frontend page key.

    Returns
    -------
    dict[str, Any]
        Template context for ``react_shell.html``.
    """
    asset_bundle = get_frontend_asset_bundle()
    page_props = build_public_page_props(request, page_name)

    return {
        "frontend_assets_missing": not asset_bundle.is_available,
        "react_page_props": page_props,
        "react_page_title": PUBLIC_PAGE_TITLES[page_name],
        "react_scripts": asset_bundle.scripts,
        "react_stylesheets": asset_bundle.stylesheets,
    }
