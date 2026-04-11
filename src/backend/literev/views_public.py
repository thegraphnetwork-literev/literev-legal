from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from literev.presenters.frontend import build_frontend_shell_context


def public_frontend_app(request: HttpRequest) -> HttpResponse:
    """Render the shared React shell for public frontend routes.

    Parameters
    ----------
    request : HttpRequest
        Active Django request.

    Returns
    -------
    HttpResponse
        Rendered React shell response.
    """
    return render(
        request,
        "react_shell.html",
        build_frontend_shell_context(request),
    )
