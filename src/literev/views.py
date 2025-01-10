from __future__ import annotations

import datetime
import json
import logging

from http import HTTPStatus
from typing import Any, cast

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.generic import TemplateView

from literev.forms import HistoricalForm, SearchForm
from literev.libs.data_files import get_es_scores
from literev.libs.historical_functions import (
    filter_and_sort_projects,
    sort_all_projects,
)
from literev.libs.nlp import nlp_topic_description
from literev.libs.pipeline import (
    running_restart,
)
from literev.libs.project_workflows import (
    handle_filters_submission,
    prepare_update_context,
    projectpage_load_final_results,
    validate_project_access,
)
from literev.libs.select_functions import (
    create_refinement,
    get_filters,
    get_rendered_filters,
    remove_refinement,
)
from literev.libs.table_choice import (
    create_iteration,
    get_iteration,
    remove_iteration_get_parent,
    update_new_table_choice,
)
from literev.libs.tableselect_workflows import TableSelectHandler
from literev.libs.utils import (
    get_number_documents,
)
from literev.models import (
    Cluster,
    Document,
    Project,
    ProjectRAG,
    ProjectRefinement,
    TableChoice,
    User,
)
from literev.tasks import (
    get_shared_projects_ids,
    launch_process,
    remove_all_finished_projects,
    running_delete,
)

logging.basicConfig(level=logging.INFO)


class HomePageView(TemplateView):
    template_name = "home.html"


def search_search(
    request: HttpRequest, context: dict[str, Any]
) -> dict[str, Any]:
    """
    Handles the search functionality and initiates project creation based on the selected indices.

    Parameters
    ----------
    request : HttpRequest
        The request object containing form data.
    context : dict[str, Any]
        The context dictionary to be passed to the template.

    Returns
    -------
    dict[str, Any]
        The updated context dictionary.
    """
    search_form = SearchForm(request.POST)
    context["search_form"] = search_form

    # Capture the selected indices from the POST request
    selected_indices = request.POST.get("selected_indices", "").split(",")
    context["selected_indices"] = selected_indices

    if search_form.is_valid():
        project_name = search_form.cleaned_data["project_name"]
        query = search_form.cleaned_data["query"]
        range_begin_date = search_form.cleaned_data["range_begin_date"]
        range_end_date = search_form.cleaned_data["range_end_date"]

        # Calculate total documents for each selected index
        total_documents = sum(
            get_number_documents(
                index_name, query, range_begin_date, range_end_date
            )
            for index_name in selected_indices
        )

        # Enable the continue message box if criteria are met
        context["continue_message_box"] = True

        # Update context and session with the new data
        new_data = {
            "project_name": project_name,
            "query": query,
            "range_begin_date": range_begin_date.strftime("%Y/%m/%d"),
            "range_end_date": range_end_date.strftime("%Y/%m/%d"),
            "total_documents": total_documents,
            "selected_indices": selected_indices,  # Store selected indices in session
        }

        logging.info(
            "Updating request session with project details and selected indices."
        )
        context.update(new_data)
        request.session.update(new_data)

    return context


def search_continue(
    request: HttpRequest, context: dict[str, Any]
) -> dict[str, Any]:
    # use when implement login
    user = request.user
    project_name = request.session["project_name"]
    query = request.session["query"]
    range_begin_date = datetime.datetime.strptime(
        request.session["range_begin_date"], "%Y/%m/%d"
    ).date()
    range_end_date = datetime.datetime.strptime(
        request.session["range_end_date"], "%Y/%m/%d"
    ).date()

    total_documents = request.session["total_documents"]

    selected_indices = request.session["selected_indices"]

    project = Project.objects.create(
        user=user,
        name=project_name,
        creation_date=datetime.datetime.now(),
        query=query,
        range_begin_date=range_begin_date,
        range_end_date=range_end_date,
        total_documents=total_documents,
        selected_indices=selected_indices,
    )

    result = launch_process(project)

    if result:
        context["message_project_created"] = (
            "You project has been created and is running"
        )
    else:
        context["message_project_created"] = "error in launching project"

    return context


def search_evaluate(
    request: HttpRequest, context: dict[str, Any]
) -> dict[str, Any]:
    """
    Evaluate the search form and update the context with the total number of
    documents and selected indices.

    Parameters
    ----------
    request : HttpRequest
        The request object.
    context : dict[str, Any]
        The context dictionary.

    Returns
    -------
    dict[str, Any]
        The updated context.
    """
    search_form = SearchForm(request.POST)
    context["search_form"] = search_form

    # Capture the selected indices from the POST request
    selected_indices = request.POST.get("selected_indices", "").split(",")
    context["selected_indices"] = selected_indices

    if search_form.is_valid():
        query = search_form.cleaned_data["query"]
        range_begin_date = search_form.cleaned_data["range_begin_date"]
        range_end_date = search_form.cleaned_data["range_end_date"]

        # Calculate total documents for each selected index
        total_documents = sum(
            get_number_documents(
                index_name, query, range_begin_date, range_end_date
            )
            for index_name in selected_indices
        )

        context["total_documents"] = total_documents

    return context


@login_required(login_url="/accounts/login/")
def search(request: HttpRequest) -> HttpResponse:
    context: dict[str, Any] = {}

    # Actual form
    search_form = SearchForm()
    context["search_form"] = search_form

    # Aditional variables
    context["continue_message_box"] = False
    context["project_created_message"] = ""

    # if there no click in evaluate or create project
    # total documents = -1
    context["total_documents"] = -1

    if request.method != "POST":
        context["search_form"] = SearchForm()
        return render(request, "search.html", context)

    submit = request.POST["submit"]

    if submit == "search":
        context = search_search(request, context)

    elif submit == "evaluate":
        # TODO: Implement this
        # return to the saved variables from
        # request session
        context = search_evaluate(request, context)

    elif submit == "continue":
        context = search_continue(request, context)

    elif submit == "cancel":
        # TODO: Implement this
        # return to the saved variables from
        # request session
        pass

    return render(request, "search.html", context)


@login_required(login_url="/accounts/login/")
def running(request: HttpRequest) -> HttpResponse:
    context: dict[str, Any] = {}
    context["delete_message"] = False
    user = request.user

    if request.method == "POST":
        submit = request.POST["submit"]

        if submit in ["reload", "cancel"]:
            pass

        if submit == "restart":
            logging.info("Restarting project")
            logging.info(request.POST)
            project_id = request.POST["project_id"]
            running_restart(project_id)

        if submit == "delete":
            project_id = request.POST["project_id"]
            project = Project.objects.filter(pk=project_id).first()
            context["project"] = project
            context["delete_message"] = True

        if submit == "confirm_delete":
            project_id = request.POST["project_id"]
            logging.info(f"Removing project: {project_id}")
            running_delete(project_id)

    # Include always the first project
    projects = (
        Project.objects.filter(
            Q(user=user) | Q(id__in=get_shared_projects_ids())
        )
        .exclude(is_finish=True)
        .order_by("-id")
    )

    context["projects"] = projects

    return render(request, "running.html", context)


@login_required(login_url="/accounts/login/")
def projectpage(
    request: HttpRequest, project_id: int | None = None
) -> HttpResponse:
    """
    Display the Refine project page.

    This view handles project refinement operations, including filtering,
    updates, and deletion.

    Parameters
    ----------
    request : HttpRequest
        The HTTP request object.
    project_id : int | None
        The ID of the project.

    Returns
    -------
    HttpResponse
        Rendered response for the project page.
    """
    user = request.user
    context = {"errors": []}
    actual_user = request.user

    project = validate_project_access(user, project_id)
    if not project:
        context["errors"].append("Project not found or access denied.")
        return redirect(reverse("search"))

    if not (project.is_finish or project.step in ["clustering", "plotting"]):
        return redirect(reverse("search"))

    context["is_finish"] = project.is_finish

    if request.method == "POST":
        if request.POST.get("get-refinement"):
            refinement_id = request.POST.get("get-refinement")

            if refinement_id:
                # get refinement and go the table select
                return redirect(
                    reverse(
                        "tableselect-default",
                        kwargs={
                            "project_id": project.id,
                            "refinement_id": int(refinement_id),
                        },
                    )
                )

        if request.POST.get("remove-refinement"):
            refinement_id = request.POST.get("remove-refinement")

            if refinement_id:
                remove_refinement(actual_user, project, int(refinement_id))

        submit = request.POST.get("submit")

        if submit == "filters":
            filters = get_filters(request.POST)
            context.update(handle_filters_submission(user, project, filters))

        elif submit == "update":
            context.update(prepare_update_context(project))

        elif submit == "remove-refinement":
            refinement_id = request.POST.get("remove-refinement")
            if refinement_id:
                remove_refinement(user, project, int(refinement_id))

        elif submit == "confirm_delete_project":
            running_delete(request.POST["project_id"])
            return redirect(reverse("running"))

        elif submit == "continue":
            document_pk_list_str = request.POST.get("document_pk_list", "")
            document_pk_list = [int(pk) for pk in document_pk_list_str.split()]

            filters_json = json.loads(request.POST.get("filters", ""))

            update_new_table_choice(
                user=actual_user,
                project=project,
                document_id_list=document_pk_list,
            )

            refinement_name = request.POST.get("refinement-name", "No name")

            number_documents = len(document_pk_list)

            new_refinement_id = create_refinement(
                actual_user,
                project,
                refinement_name,
                number_documents,
                filters_json,
            )

            create_iteration(actual_user, project, new_refinement_id)

            return redirect(
                reverse(
                    "tableselect-default",
                    kwargs={
                        "project_id": project_id,
                        "refinement_id": new_refinement_id,
                    },
                )
            )

    context.update(projectpage_load_final_results(user, project))

    return render(request, "projectpage.html", context)


def generate_summary(request: HttpRequest, cluster_id: int) -> HttpResponse:
    """Generate a cluster topic summary text by calling openAI API"""

    # check if the request is ajax
    is_ajax = request.headers.get("X-Requested-With", None) == "XMLHttpRequest"

    # fails if request is not ajax
    if not is_ajax:
        return JsonResponse(
            {
                "message": (
                    "Invalid Request. X-Requested-With header "
                    "not found or not equal to XMLHttpRequest"
                )
            },
            status=HTTPStatus.BAD_REQUEST,
        )

    # resolves POST requests only
    if request.method == "POST":
        # try to get cluster object
        try:
            cluster = Cluster.objects.get(pk=cluster_id)
        except Cluster.DoesNotExist:
            return JsonResponse(
                {"message": f"Cluster with id={cluster_id} does not exist"},
                status=HTTPStatus.NOT_FOUND,
            )

        summary_text = nlp_topic_description(cluster)

        if not summary_text:
            # in case the openai service is still not
            # working and returning an empty string
            return JsonResponse(
                {
                    "message": "Service Unavailable",
                    "content": "It seems the service is still not available. Please, try again later.",
                },
                status=HTTPStatus.SERVICE_UNAVAILABLE,
            )
        else:
            # update cluster summary text
            cluster.summary = summary_text
            cluster.save()
            return JsonResponse(
                {"message": "Success. Created.", "content": summary_text},
                status=HTTPStatus.CREATED,
            )
    else:
        # fails if request http method is not POST
        return JsonResponse(
            {"message": "Invalid Request. Http method should be POST"},
            status=HTTPStatus.BAD_REQUEST,
        )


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
        Sorting criteria (default is "decision_date").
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
        # check for get and remove iterations
        if request.POST.get("get-iteration") is not None:
            dest_iteration_id = request.POST.get("get-iteration")

            if dest_iteration_id is not None:
                get_iteration(
                    request.user,
                    project,
                    refinement_id,
                    int(dest_iteration_id),
                )
                # add a redirect tableselect
                return redirect(
                    reverse(
                        "tableselect",
                        kwargs={
                            "project_id": project_id,
                            "refinement_id": refinement_id,
                            "iteration_id": int(dest_iteration_id),
                            "num": 1,
                            "order_by": "es_scores",
                        },
                    )
                )

        if request.POST.get("remove-iteration") is not None:
            removed_iteration_id = request.POST.get("remove-iteration")

            if removed_iteration_id is not None:
                parent_id = remove_iteration_get_parent(
                    request.user,
                    project,
                    refinement_id,
                    int(removed_iteration_id),
                )

                if parent_id and iteration_id == int(removed_iteration_id):
                    get_iteration(
                        request.user, project, refinement_id, parent_id
                    )

                    return redirect(
                        reverse(
                            "tableselect",
                            kwargs={
                                "project_id": project_id,
                                "refinement_id": refinement_id,
                                "iteration_id": parent_id,
                                "num": 1,
                                "order_by": "es_scores",
                            },
                        )
                    )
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

    # Add project details to the context
    context.update(
        {
            "project_id": project_id,
            "iteration_id": iteration_id,
            "project": project,
            "sort_by": order_by,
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

    return render(request, "contentdocument.html", context)


def historicalpage(request: HttpRequest) -> HttpResponse:
    context: dict[str, Any] = {}

    historical_form = HistoricalForm()
    context["historical_form"] = historical_form
    context["filter_by_query"] = False

    user = cast(User, request.user)

    if request.method == "POST":
        submit = request.POST["submit"]

        if submit == "historical":
            historical_form = HistoricalForm(request.POST)
            context["historical_form"] = historical_form
            context["filter_by_query"] = True
            context["query_filter"] = ""

            if historical_form.is_valid():
                search = historical_form.cleaned_data["search"]

                keywords = search.split()
                sort_type = request.POST.get("sort_type", "")

                # filter according to keyword otherwise return
                # all project projects
                if keywords:
                    context["query_filter"] = search

                    context["projects_list"] = filter_and_sort_projects(
                        user, keywords, sort_type
                    )
                else:
                    context["projects_list"] = sort_all_projects(
                        user, sort_type
                    )

                return render(request, "historicalpage.html", context)

        if submit == "delete":
            project_id = int(request.POST["project_id"])
            project_name = request.POST["project_name"]
            project_query = request.POST["project_query"]
            context["delete_message"] = True
            context["project_id"] = project_id
            context["project_name"] = project_name
            context["project_query"] = project_query

        if submit == "confirm_delete":
            project_id = int(request.POST["project_id"])
            running_delete(project_id)

        if submit == "delete_all_finished":
            remove_all_finished_projects(user)

    if not context["filter_by_query"]:
        # get all finished project
        project_list = Project.objects.filter(
            (Q(user=user) & Q(is_finish=True))
            | Q(id__in=get_shared_projects_ids())
        ).order_by("-id")

        if project_list.exists():
            context["projects_list"] = project_list

    return render(request, "historicalpage.html", context)


@login_required(login_url="/accounts/login/")
def rag(
    request: HttpRequest,
    project_id: int,
) -> HttpResponse:
    context: dict[str, Any] = dict(
        project_id=project_id,
    )

    project = Project.objects.filter(id=project_id).first()

    if not project:
        return redirect(reverse("search"))

    table_choice = TableChoice.objects.filter(
        project=project,
        user=cast(User, request.user),
        is_check=True,
    )

    documents_ids = list(table_choice.values_list("document_id", flat=True))

    project_rag = ProjectRAG.objects.filter(project=project).last()

    context["project_rag_id"] = project_rag.id if project_rag else None
    context["documents_ids"] = documents_ids
    context["number_documents"] = len(documents_ids)

    return render(request, "rag.html", context)


# Menu section
def product(request: HttpRequest) -> HttpResponse:
    return render(request, "product.html")


def company(request: HttpRequest) -> HttpResponse:
    return render(request, "company.html")


def blog(request: HttpRequest) -> HttpResponse:
    return render(request, "blog.html")


def team(request: HttpRequest) -> HttpResponse:
    return render(request, "team.html")
