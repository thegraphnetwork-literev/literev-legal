import logging
import math

from typing import Any, Optional

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from literev.libs.project_workflows import validate_project_access
from literev.libs.table_choice import (
    get_iteration,
    get_json_iterations_render,
    iterate_check_list,
    render_table_choice,
    reset_table_choice,
    sort_table_choice,
    update_checked_document_page,
)
from literev.models import Project, RefinementIteration, TableChoice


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
            "error_message": "",
        }
        self.project = self._get_project()
        self.tablechoice = self._get_tablechoice()
        self.total_documents = (
            self.tablechoice.count() if self.tablechoice else 0
        )

    def _validate_id(
        self, value: int, name: str, allow_negative: bool = False
    ) -> int:
        if value is None or (not allow_negative and value <= 0):
            logging.error(f"Invalid or missing {name}: {value}")
            raise ValueError(f"{name} is invalid.")
        return value

    def _get_project(self) -> Optional[Project]:
        project = validate_project_access(self.request.user, self.project_id)
        if not project:
            logging.warning(
                f"Unauthorized access attempt for project ID: {self.project_id}"
            )
        return project

    def _get_tablechoice(self) -> Optional[TableChoice]:
        return TableChoice.objects.filter(
            user=self.request.user, project=self.project
        )

    def _handle_iterate_action(
        self,
        check_list_yes: list[int],
        check_list_no: list[int],
        check_list_maybe: list[int],
    ) -> Optional[HttpResponse]:
        iteration_limit = getattr(settings, "LIMIT_NUMBER_ITERATIONS", 10)
        current_iterations = RefinementIteration.objects.filter(
            refinement_id=self.refinement_id
        ).count()

        if current_iterations >= iteration_limit:
            self.context["iterations_limit_exceeded"] = True
            logging.warning(
                f"Iteration limit reached for refinement ID: {self.refinement_id}"
            )
        else:
            update_checked_document_page(
                self.request.user,
                self.project,
                check_list_yes,
                check_list_no,
                check_list_maybe,
            )
            iterate_check_list(
                self.request.user,
                self.project,
                self.refinement_id,
                self.iteration_id,
            )
            return redirect(
                reverse(
                    "tableselect-default",
                    kwargs={
                        "project_id": self.project_id,
                        "refinement_id": self.refinement_id,
                    },
                )
            )
        return None

    def get_context(self) -> dict[str, Any]:
        total_pages = max(
            1,
            math.ceil(
                self.total_documents
                / getattr(settings, "NUMBER_ARTICLE_BY_PAGE", 10)
            ),
        )
        self.num = min(self.num, total_pages)
        first_doc = (self.num - 1) * getattr(
            settings, "NUMBER_ARTICLE_BY_PAGE", 10
        )
        last_doc = self.num * getattr(settings, "NUMBER_ARTICLE_BY_PAGE", 10)

        sorted_table_choice = sort_table_choice(
            self.project, self.tablechoice, self.order_by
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
                "iterations": get_json_iterations_render(
                    self.refinement_id, self.iteration_id
                ),
                "number_Article_initial": self.tablechoice.filter(
                    is_initial=True
                ).count(),
                "number_Article_neighbour": self.tablechoice.filter(
                    is_initial=False
                ).count(),
                "number_Article_chosen": self.tablechoice.filter(
                    is_check=True
                ).count(),
            }
        )

        return self.context

    def get_iteration_redirect(self) -> Optional[HttpResponse]:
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
        check_list_yes = [
            int(table_id)
            for table_id in self.request.POST.getlist("yes_row", [])
        ]
        check_list_no = [
            int(table_id)
            for table_id in self.request.POST.getlist("no_row", [])
        ]
        check_list_maybe = [
            int(table_id)
            for table_id in self.request.POST.getlist("maybe_row", [])
        ]

        if submit == "iterate":
            return self._handle_iterate_action(
                check_list_yes, check_list_no, check_list_maybe
            )

        if submit == "reset":
            reset_table_choice(
                self.request.user, self.project, self.refinement_id
            )
            return redirect(
                reverse(
                    "tableselect-default",
                    kwargs={
                        "project_id": self.project_id,
                        "refinement_id": self.refinement_id,
                    },
                )
            )

        if submit == "finish":
            update_checked_document_page(
                self.request.user,
                self.project,
                check_list_yes,
                check_list_no,
                check_list_maybe,
            )
            return None

        return None
