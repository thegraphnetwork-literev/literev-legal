from __future__ import annotations

import json
import logging

from typing import Any, cast

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import (
    HttpRequest,
    HttpResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from literev.libs.data_files import get_es_scores
from literev.libs.document_content import highlight_sentences_fuzzy
from literev.libs.project_workflows import remove_rag_history
from literev.libs.select_functions import get_rendered_filters
from literev.libs.tableselect_workflows import TableSelectHandler
from literev.models import (
    Document,
    Project,
    ProjectDocumentRAG,
    ProjectRAG,
    ProjectRefinement,
    RefinementIteration,
    TableChoice,
    User,
)
from literev.tasks import get_shared_projects_ids

logging.basicConfig(level=logging.INFO)


@login_required(login_url="/accounts/login/")
def tableselect(
    request: HttpRequest,
    project_id: int,
    refinement_id: int,
    iteration_id: int = -1,
    num: int = 1,
    order_by: str = "es_score",
) -> HttpResponse:
    """
    Handles table selection for a given project, refinement, and iteration.

    Parameters
    ----------
    request : HttpRequest
        The HTTP request object.
    project_id : int
        The project ID.
    refinement_id : int
        The refinement ID.
    iteration_id : int, optional
        The iteration ID (default is -1 for the latest iteration).
    num : int, optional
        Page number for pagination (default is 1).
    order_by : str, optional
        Sorting criteria (default is "es_score").
    """
    project = Project.objects.filter(
        Q(id=project_id)
        & (Q(user=request.user) | Q(id__in=get_shared_projects_ids()))
    ).first()

    if not project:
        logging.warning(
            f"Project not found or unauthorized access: {project_id}"
        )
        return redirect(reverse("search"))

    if project.step_number == 50:
        return render(
            request,
            "tableselect.html",
            {"processing_filters": True, "project": project},
        )

    if order_by == "es_scores" and not get_es_scores(project):
        return redirect(
            reverse(
                "tableselect",
                kwargs={
                    "project_id": project_id,
                    "refinement_id": refinement_id,
                    "iteration_id": iteration_id,
                    "num": 1,
                    "order_by": "-decision_date",
                },
            )
        )

    handler = TableSelectHandler(
        request, project_id, refinement_id, iteration_id, num, order_by
    )

    context = handler.get_context()

    if iteration_id == -1:
        iteration_redirect = handler.get_iteration_redirect()
        if iteration_redirect:
            return iteration_redirect

    if request.method == "POST":
        response = handler.handle_post_actions()

        if response:
            return response

    # Process refinement filters
    refinement = ProjectRefinement.objects.filter(id=refinement_id).first()
    if refinement:
        try:
            raw_filter = json.loads(refinement.filters)
            if raw_filter and not isinstance(raw_filter, str):
                context["union_sets_str"], context["excluded_set_str"] = (
                    get_rendered_filters(raw_filter)
                )
        except Exception as e:
            logging.error(f"Error processing refinement filters: {e}")
            context["error_message"] = (
                "An error occurred while processing filters. Please try again later."
            )
    step_not_valid_to_iterate = [
        "getting_documents",
        "question-answering",
        "preparing",
        "preprocessing",
    ]
    # Add project details to the context
    context.update(
        {
            "project_id": project_id,
            "iteration_id": iteration_id,
            "project": project,
            "sort_by": order_by,
            "step_not_valid_to_iterate": step_not_valid_to_iterate,
        }
    )
    return render(request, "tableselect.html", context)


@login_required(login_url="/accounts/login/")
def contentdocument(request: HttpRequest, document_id: int) -> HttpResponse:
    context: dict[str, Any] = {}

    if not document_id:
        return redirect(reverse("search"))

    document = Document.objects.get(pk=document_id)

    context["document"] = document
    context["html_text"] = document.document_html_text

    return render(request, "contentdocument.html", context)


@login_required(login_url="/accounts/login/")
def contentdocumenthl(
    request: HttpRequest, document_rag_id: int
) -> HttpResponse:
    context: dict[str, Any] = {}

    if not document_rag_id:
        return redirect(reverse("search"))

    document_rag = get_object_or_404(ProjectDocumentRAG, id=document_rag_id)

    highlight_sents = document_rag.citation_context.get("Mineure-Faits", [])
    highlight_sents += document_rag.citation_context.get(
        "Mineure-Subsommation", []
    )
    raw_document_text = cast(str, document_rag.document.raw_document_text)
    html_text = cast(str, document_rag.document.document_html_text)

    document_text: str
    if highlight_sents:
        document_text = cast(
            str,
            highlight_sentences_fuzzy(
                raw_document_text.replace("\n", "<br>"), highlight_sents
            ),
        )
    else:
        document_text = raw_document_text

    context["document"] = document_rag.document
    context = {
        "document": document_rag.document,
        "document_text": document_text.replace("\n", "<br>"),
        "html_text": html_text,
    }

    return render(request, "hldocument.html", context)


def rag(
    request: HttpRequest, project_id: int, rag_id: int = 0
) -> HttpResponse:
    user = cast(User, request.user)

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return redirect(reverse("search"))

    if request.method == "POST" and "remove-rag-id" in request.POST:
        rag_to_remove_id = int(request.POST["remove-rag-id"])
        remove_rag_history(project, rag_to_remove_id)
        return redirect(
            reverse("project-rag-page", kwargs={"project_id": project_id})
        )

    has_section_ans = False
    regle_droit = ""

    project_rag = None
    show_closed_stats = False
    counts = {"oui": 0, "non": 0, "peut_etre": 0, "mixte": 0}
    percentages = {"oui": 0, "non": 0, "peut_etre": 0, "mixte": 0}

    key_elements = ""
    law_articles = ""

    if rag_id:
        project_rag = get_object_or_404(
            ProjectRAG, project_id=project_id, id=rag_id
        )

        if (
            "chambre_penale" in project.selected_indices
            or "chambre_civile" in project.selected_indices
            or "chambre_administrative" in project.selected_indices
        ):
            has_section_ans = True
            project_rag.summary_answer
            answer_block = (
                json.loads(project_rag.summary_answer)
                if project_rag.summary_answer
                else {}
            )

            regle_droit = answer_block.get("regle_droit", "")

            key_elements = answer_block.get("key_elements", [])

            law_articles = answer_block.get("law_articles", [])

        stats = getattr(project_rag, "stats", None)

        if stats and stats.classification_stats:
            if "counts" in stats.classification_stats:
                show_closed_stats = True
                counts = stats.classification_stats.get("counts", {})
                percentages = stats.classification_stats.get("percentages", {})
            else:
                counts = {"oui": 0, "non": 0, "peut_etre": 0, "mixte": 0}
                percentages = {"oui": 0, "non": 0, "peut_etre": 0, "mixte": 0}

    table_choices = TableChoice.objects.filter(
        project=project, user=user, is_check=True
    )
    documents_ids = list(table_choices.values_list("document_id", flat=True))

    project_rags = ProjectRAG.objects.filter(project=project).order_by(
        "-created_at"
    )

    last_refinement = (
        ProjectRefinement.objects.filter(project=project)
        .order_by("-id")
        .first()
    )
    last_iteration = (
        RefinementIteration.objects.filter(refinement=last_refinement)
        .order_by("-id")
        .first()
        if last_refinement
        else None
    )

    first_document_rag = ProjectDocumentRAG.objects.filter(
        project_rag=project_rag
    ).first()

    has_confidence_score = False

    if first_document_rag:
        has_confidence_score = (
            True if first_document_rag.confidence_score is not None else False
        )

    summary_data = {}
    summary_text = ""
    considerations = []

    if project_rag and project_rag.summary_answer:
        try:
            summary_data = (
                json.loads(project_rag.summary_answer)
                if isinstance(project_rag.summary_answer, str)
                else project_rag.summary_answer
            )
        except json.JSONDecodeError:
            summary_data = {"summary": "", "considerations": []}

        summary_text = summary_data.get("summary", "")
        raw_considerations = summary_data.get("considerations", [])

        # Normalize considerations
        for c in raw_considerations:
            if isinstance(c, dict):
                considerations.append(
                    {
                        "text": c.get("text", "").strip(),
                        "frequency": c.get("frequency", 0),
                        "percent": c.get("percent", 0.0),
                        "procedure_types": c.get("procedure_types", []),
                    }
                )

    considerations.sort(
        key=lambda c: float(c.get("percent", 0.0) or 0.0), reverse=True
    )

    context = {
        "project": project,
        "project_rags": project_rags,
        "project_rag": project_rag,
        "project_rag_id": project_rag.id if project_rag else 0,
        "project_id": project_id,
        "documents_ids": documents_ids,
        "number_documents": len(documents_ids),
        "refinement_id": last_refinement.id if last_refinement else 0,
        "iteration_id": last_iteration.id if last_iteration else 0,
        "natural_language_query": project.natural_language_query or "",
        "classification_total": sum(counts.values()),
        "oui_count": counts.get("oui", 0),
        "non_count": counts.get("non", 0),
        "peut_etre_count": counts.get("peut_etre", 0),
        "mixte_count": counts.get("mixte", 0),
        "oui_percent": percentages.get("oui", 0),
        "non_percent": percentages.get("non", 0),
        "peut_etre_percent": percentages.get("peut_etre", 0),
        "mixte_percent": percentages.get("mixte", 0),
        "show_closed_stats": show_closed_stats,
        "has_confidence_score": has_confidence_score,
        "has_section_ans": has_section_ans,
        "summary_text": summary_text,
        "regle_droit": regle_droit,
        "considerations": considerations,
        "key_elements": key_elements,
        "law_articles": law_articles,
    }

    return render(request, "rag.html", context)
