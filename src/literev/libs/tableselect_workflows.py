import logging

from typing import Any, Optional

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from literev.libs.project_workflows import (
    validate_project_access,
)
from literev.libs.select_functions import (
    download_finalcsv,
)
from literev.libs.table_choice import (
    get_iteration,
    get_json_iterations_render,
    iterate_check_list,
    render_table_choice,
    reset_table_choice,
    sort_table_choice,
    update_check_list_iteration,
    update_checked_document_page,
)
from literev.models import (
    Project,
    RefinementIteration,
    TableChoice,
)


class TableSelectHandler:
    def __init__(
        self,
        request: HttpRequest,
        project_id: int,
        refinement_id: int,
        iteration_id: int,
        num: int,
        order_by: str,
    ):
        self.request = request
        self.project_id = self._validate_id(project_id, "project_id")
        self.refinement_id = self._validate_id(refinement_id, "refinement_id")
        self.iteration_id = self._validate_id(
            iteration_id, "iteration_id", allow_negative=True
        )
        self.num = max(1, num)
        self.order_by = order_by or "decision_date"
        self.context = {
            "iterations_limit_exceeded": False,
            "processing_filters": False,
            "has_es_scores": False,
        }
        self.project = self._get_project()

    def _validate_id(
        self, value: int, name: str, allow_negative: bool = False
    ) -> int:
        if not value or (not allow_negative and value <= 0):
            logging.error(f"Invalid or missing {name}: {value}")
            raise ValueError(f"{name} is invalid.")
        return value

    def _get_project(self) -> Optional[Project]:
        return validate_project_access(self.request.user, self.project_id)

    def get_context(self) -> dict[str, Any]:
        tablechoice = TableChoice.objects.filter(
            user=self.request.user, project=self.project, to_display=True
        )
        total_documents = tablechoice.count()
        total_pages = max(
            1, -(-total_documents // settings.NUMBER_ARTICLE_BY_PAGE)
        )

        self.num = min(self.num, total_pages)
        first_doc = (self.num - 1) * settings.NUMBER_ARTICLE_BY_PAGE
        last_doc = self.num * settings.NUMBER_ARTICLE_BY_PAGE

        sorted_table_choice = sort_table_choice(
            self.project, tablechoice, self.order_by
        )[first_doc:last_doc]
        tablechoice_list, _, has_es_scores = render_table_choice(
            self.project, sorted_table_choice
        )

        if has_es_scores:
            self.order_by = "-es_score"

        self.context.update(
            {
                "tablechoice_list": tablechoice_list,
                "current_page": self.num,
                "total_page": total_pages,
                "first_page": self.num == 1,
                "last_page": self.num == total_pages,
                "has_es_scores": has_es_scores,
                "sort_by": self.order_by,
            }
        )
        self.context["iterations"] = get_json_iterations_render(
            self.refinement_id, self.iteration_id
        )
        return self.context

    def get_iteration_redirect(self) -> Optional[HttpResponse]:
        """
        Redirects to the first iteration if none is provided.

        Returns
        -------
        Optional[HttpResponse]
            Redirect response if iteration ID is -1, otherwise None.
        """
        last_iteration = RefinementIteration.objects.filter(
            refinement_id=self.refinement_id
        ).last()
        if last_iteration:
            get_iteration(
                self.request.user,
                self.project,
                self.refinement_id,
                last_iteration.id,
            )
            return redirect(
                reverse(
                    "tableselect",
                    kwargs={
                        "project_id": self.project_id,
                        "refinement_id": self.refinement_id,
                        "iteration_id": last_iteration.id,
                        "num": 1,
                        "order_by": self.order_by or "-decision_date",
                    },
                )
            )
        return None

    def handle_post_actions(self) -> Optional[HttpResponse]:
        submit = self.request.POST.get("submit")
        checklist = {
            "yes": [int(i) for i in self.request.POST.getlist("yes_row", [])],
            "no": [int(i) for i in self.request.POST.getlist("no_row", [])],
            "maybe": [
                int(i) for i in self.request.POST.getlist("maybe_row", [])
            ],
        }

        if submit == "iterate":
            self._iterate_action(checklist)
        elif submit == "reset":
            reset_table_choice(
                self.request.user, self.project, self.refinement_id
            )
        elif submit == "finish":
            update_checked_document_page(
                self.request.user, self.project, **checklist
            )
            return download_finalcsv(project=self.project)
        elif submit == "update_order":
            self.order_by = self.request.POST.get(
                "update_order_by", self.order_by
            )
        elif submit in ["previous", "next"]:
            self.num += -1 if submit == "previous" else 1

        return redirect(
            reverse(
                "tableselect",
                kwargs={
                    "project_id": self.project_id,
                    "refinement_id": self.refinement_id,
                    "iteration_id": self.iteration_id,
                    "num": self.num,
                    "order_by": "-es_score",
                },
            )
        )

    def _iterate_action(self, checklist: dict[str, list[int]]) -> None:
        update_checked_document_page(
            self.request.user, self.project, **checklist
        )
        update_check_list_iteration(
            self.request.user, self.project, self.iteration_id
        )
        iterate_check_list(
            self.request.user,
            self.project,
            self.refinement_id,
            self.iteration_id,
        )
