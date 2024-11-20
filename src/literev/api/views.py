"""API views."""

from __future__ import annotations

# import datetime
# import logging
# from typing import cast
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from literev.api.serializers import (
    ProjectDocumentRAGSerializer,
    ProjectRAGSerializer,
)

# from literev.libs.welcome_functions import (
#     word_list,
# )
# from literev.models import CustomUser as User
from literev.models import Project, ProjectDocumentRAG, ProjectRAG

# from workflow.tasks.projects import (
#     create_project,
# )
from literev.tasks import task_rag_result_table


class ProjectRAGbyProjectIdAPIView(APIView):
    """Handle ProjectRAG by Project ID."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request, project_id: int) -> Response:
        """
        Handle GET requests to fetch data based on project_id.

        Parameters:
            project_id (int): The ID of the project.

        Returns:
            Response: A JSON response with the project_id.
        """

        project = get_object_or_404(Project, pk=project_id)

        if project.user != request.user:
            raise PermissionDenied(
                "You do not have permission to access this project."
            )

        project_rag = ProjectRAG.objects.filter(project=project).last()

        serializer = ProjectRAGSerializer(project_rag)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request: Request, project_id: int) -> Response:
        """
        Handle POST requests to process a project_id and a list of IDs.

        Expects:
            project_id (int): The ID of the project.
            documents_ids (list[int]): A list of IDs (e.g., document or entity IDs).

        Returns:
            Response: A JSON response with the provided project_id and list of IDs.
        """
        # Parse data from the request body
        query = request.data.get("query")
        document_ids = request.data.get("documents_ids", [])

        if not project_id or not isinstance(document_ids, list) or not query:
            return Response(
                {
                    "error": (
                        "project_id, query, and a list of "
                        "document ids are required."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        project = get_object_or_404(Project, pk=project_id)
        if project.user != request.user:
            raise PermissionDenied(
                "You do not have permission to access this project."
            )

        project_rag = ProjectRAG.objects.create(
            query=query,
            project=project,
            status="in-progress",
        )

        task_rag_result_table.s(
            project_rag.id,
            document_ids,
        ).apply_async()

        serializer = ProjectRAGSerializer(project_rag)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProjectRAGViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing ProjectRAG entries.
    """

    permission_classes = [IsAuthenticated]
    queryset = ProjectRAG.objects.all()
    serializer_class = ProjectRAGSerializer


class ProjectDocumentRAGViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing ProjectDocumentRAG entries.
    """

    permission_classes = [IsAuthenticated]
    queryset = ProjectDocumentRAG.objects.select_related("document").all()
    serializer_class = ProjectDocumentRAGSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["project_rag"]


# TODO: make a review of this
# class ProjectViewSet(viewsets.ViewSet):
#     """
#     ViewSet for creating and managing Project instances.
#     """

#     permission_classes = [IsAuthenticated]

#     def create(self, request: Request) -> Response:
#         user = cast(User, request.user)

#         # Parse form data from request.data (DRF convention)
#         date_begin = datetime.datetime.strptime(
#             request.data["date_begin"], "%Y-%m-%d"
#         ).date()
#         date_end = datetime.datetime.strptime(
#             request.data["date_end"], "%Y-%m-%d"
#         ).date()
#         project_name = request.data["project_name"]
#         search = request.data["search"]

#         preprint_collectors_ids = request.data.get(
#             "preprint_collectors_ids", []
#         )
#         open_access_collectors_ids = request.data.get(
#             "open_access_collectors_ids", []
#         )

#         collectors_ids = preprint_collectors_ids + open_access_collectors_ids
#         files_path = request.session.pop("files_path", 0)
#         keywords = word_list(search)

#         try:
#             project = create_project(
#                 user,
#                 date_begin,
#                 date_end,
#                 project_name,
#                 search,
#                 [int(collector_id) for collector_id in collectors_ids],
#                 files_path,
#                 keywords,
#             )
#         except Exception as e:
#             logging.error(str(e))
#             return Response(
#                 {
#                     "status": False,
#                     "message": "Failed to create a project",
#                 },
#                 status=status.HTTP_400_BAD_REQUEST,
#             )

#         return Response(
#             {
#                 "status": True,
#                 "id": project.id,
#                 "message": "Your project has been created and is running",
#             },
#             status=status.HTTP_200_OK,
#         )
