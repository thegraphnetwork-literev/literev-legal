from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from literev.presenters.frontend import build_public_page_context


def _render_public_react_page(
    request: HttpRequest, page_name: str
) -> HttpResponse:
    """Render a public route through the shared React shell.

    Parameters
    ----------
    request : HttpRequest
        Active Django request.
    page_name : str
        Public frontend page key.

    Returns
    -------
    HttpResponse
        Rendered React shell response.
    """
    return render(
        request,
        "react_shell.html",
        build_public_page_context(request, page_name),
    )


def home(request: HttpRequest) -> HttpResponse:
    """Render the home page via the React shell."""
    return _render_public_react_page(request, "home")


def product(request: HttpRequest) -> HttpResponse:
    """Render the product page via the React shell."""
    return _render_public_react_page(request, "product")


def company(request: HttpRequest) -> HttpResponse:
    """Render the company page via the React shell."""
    return _render_public_react_page(request, "company")


def blog(request: HttpRequest) -> HttpResponse:
    """Render the blog page via the React shell."""
    return _render_public_react_page(request, "blog")


def team(request: HttpRequest) -> HttpResponse:
    """Render the team page via the React shell."""
    return _render_public_react_page(request, "team")
