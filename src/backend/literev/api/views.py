"""API views."""

from __future__ import annotations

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
from literev.libs.rag_job_control import (
    ACTIVE_RAG_STATUSES,
    project_rag_task_id,
)
from literev.libs.utils import get_shared_projects_ids
from literev.models import Document, Project, ProjectDocumentRAG, ProjectRAG


class ProjectRAGbyProjectIdAPIView(APIView):
    """Handle ProjectRAG by Project ID."""

    permission_classes = [IsAuthenticated]

    def get(
        self, request: Request, project_id: int, rag_id: int = 0
    ) -> Response:
        """Handle GET requests to fetch ProjectRAG data based on project_id or rag_id."""
        project = get_object_or_404(Project, pk=project_id)

        if (
            project.user != request.user
            and project.id not in get_shared_projects_ids()
        ):
            raise PermissionDenied(
                "You do not have permission to access this project."
            )

        project_rag: ProjectRAG | None
        if rag_id:
            project_rag = get_object_or_404(
                ProjectRAG, project=project, id=rag_id
            )
        else:
            project_rag = ProjectRAG.objects.filter(project=project).last()

        if not project_rag:
            return Response({}, status=status.HTTP_404_NOT_FOUND)

        serializer = ProjectRAGSerializer(project_rag)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request: Request, project_id: int) -> Response:
        """Create a new ProjectRAG entry for the provided document list."""
        query = request.data.get("query", "")
        document_ids = request.data.get("documents_ids", [])

        if (
            not project_id
            or not isinstance(document_ids, list)
            or not document_ids
            or not query
        ):
            return Response(
                {
                    "error": (
                        "project_id, query, and a non-empty list of document ids are required."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        project = get_object_or_404(Project, pk=project_id)
        if (
            project.user != request.user
            and project_id not in get_shared_projects_ids()
        ):
            raise PermissionDenied(
                "You do not have permission to access this project."
            )

        active_project_rag = (
            ProjectRAG.objects.filter(
                project=project,
                status__in=ACTIVE_RAG_STATUSES,
            )
            .order_by("-created_at")
            .first()
        )
        if active_project_rag:
            return Response(
                {
                    "detail": (
                        "A RAG job is already running for this project. "
                        "Please wait for it to finish or remove it before "
                        "starting another one."
                    ),
                    "active_rag_id": active_project_rag.id,
                    "status": active_project_rag.status,
                    "status_display": active_project_rag.get_status_display(),
                },
                status=status.HTTP_409_CONFLICT,
            )

        try:
            normalized_document_ids = list(
                dict.fromkeys(int(doc_id) for doc_id in document_ids)
            )
        except (TypeError, ValueError):
            return Response(
                {"error": "documents_ids must contain valid document ids."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        valid_document_ids = set(
            Document.objects.filter(
                project=project, id__in=normalized_document_ids
            ).values_list("id", flat=True)
        )
        if len(valid_document_ids) != len(normalized_document_ids):
            return Response(
                {
                    "error": (
                        "documents_ids must all belong to the requested "
                        "project."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        project_rag = ProjectRAG.objects.create(
            query=query.strip(),
            project=project,
            status="in-progress",
        )

        from literev.tasks import task_rag_result_table

        task_rag_result_table.s(
            project_rag.id, normalized_document_ids
        ).apply_async(task_id=project_rag_task_id(project_rag.id))

        serializer = ProjectRAGSerializer(project_rag)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProjectRAGViewSet(viewsets.ModelViewSet):
    """ViewSet for managing ProjectRAG entries."""

    permission_classes = [IsAuthenticated]
    queryset = ProjectRAG.objects.all()
    serializer_class = ProjectRAGSerializer


class ProjectDocumentRAGViewSet(viewsets.ModelViewSet):
    """ViewSet for managing ProjectDocumentRAG entries."""

    permission_classes = [IsAuthenticated]
    queryset = ProjectDocumentRAG.objects.select_related("document").all()
    serializer_class = ProjectDocumentRAGSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["project_rag"]
