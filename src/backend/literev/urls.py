from django.http import HttpResponse
from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from literev.api import project_lists as project_lists_api
from literev.api import project_overview as project_overview_api
from literev.api import search as search_api
from literev.api import views as views_api
from literev.views import (
    contentdocument,
    contentdocumenthl,
    rag,
    tableselect,
)
from literev.views_public import (
    authenticated_frontend_app,
    public_frontend_app,
)

URL = URLPattern | URLResolver

router = DefaultRouter()
router.register(
    r"project-rags", views_api.ProjectRAGViewSet, basename="projectrag"
)
router.register(
    r"project-documents-rag",
    views_api.ProjectDocumentRAGViewSet,
    basename="projectdocumentsrag",
)
# router.register(r'project', views_api.ProjectViewSet, basename='project')

api_urlpatterns: list[URL] = [
    path(r"", include(router.urls)),
    path(
        "search/convert-query/",
        search_api.ConvertToBooleanQueryAPIView.as_view(),
        name="api-search-convert-query",
    ),
    path(
        "search/validate/",
        search_api.SearchValidationAPIView.as_view(),
        name="api-search-validate",
    ),
    path(
        "search/preview/",
        search_api.SearchPreviewAPIView.as_view(),
        name="api-search-preview",
    ),
    path(
        "search/projects/",
        search_api.SearchProjectAPIView.as_view(),
        name="api-search-projects",
    ),
    path(
        "running/",
        project_lists_api.RunningProjectsAPIView.as_view(),
        name="api-running-projects",
    ),
    path(
        "running/<int:project_id>/restart/",
        project_lists_api.RunningProjectRestartAPIView.as_view(),
        name="api-running-project-restart",
    ),
    path(
        "projects/<int:project_id>/",
        project_lists_api.ProjectDeleteAPIView.as_view(),
        name="api-project-delete",
    ),
    path(
        "projects/<int:project_id>/overview/",
        project_overview_api.ProjectOverviewAPIView.as_view(),
        name="api-project-overview",
    ),
    path(
        "projects/<int:project_id>/filters/preview/",
        project_overview_api.ProjectFilterPreviewAPIView.as_view(),
        name="api-project-filter-preview",
    ),
    path(
        "projects/<int:project_id>/refinements/",
        project_overview_api.ProjectRefinementsAPIView.as_view(),
        name="api-project-refinements",
    ),
    path(
        "projects/<int:project_id>/refinements/<int:refinement_id>/",
        project_overview_api.ProjectRefinementDetailAPIView.as_view(),
        name="api-project-refinement-detail",
    ),
    path(
        "projects/<int:project_id>/clusters/<int:cluster_id>/summary/",
        project_overview_api.ProjectClusterSummaryAPIView.as_view(),
        name="api-project-cluster-summary",
    ),
    path(
        "projects/<int:project_id>/ask-top-docs/",
        project_overview_api.ProjectAskTopDocumentsAPIView.as_view(),
        name="api-project-ask-top-docs",
    ),
    path(
        "historical/",
        project_lists_api.HistoricalProjectsAPIView.as_view(),
        name="api-historical-projects",
    ),
    path(
        "historical/delete-all/",
        project_lists_api.HistoricalProjectsDeleteAllAPIView.as_view(),
        name="api-historical-delete-all",
    ),
]


urlpatterns: list[URL] = [
    # enable these for celery
    path(
        "status/",
        lambda request: HttpResponse("OK", status=200),
        name="status-view",
    ),
    path("", public_frontend_app, name="home"),
    path("search/", authenticated_frontend_app, name="search"),
    path("running/", authenticated_frontend_app, name="running"),
    path(
        "historicalpage/",
        authenticated_frontend_app,
        name="historicalpage",
    ),
    path(
        "project/<int:project_id>/",
        authenticated_frontend_app,
        name="projectpage",
    ),
    path(
        (
            "tableselect/<int:project_id>/<int:refinement_id>/"
            "<int:iteration_id>/page=<int:num>/order_by=<str:order_by>/"
        ),
        tableselect,
        name="tableselect",
    ),
    path(
        "tableselect/<int:project_id>/<int:refinement_id>/",
        tableselect,
        name="tableselect-default",
    ),
    path(
        "contentdocument/<int:document_id>",
        contentdocument,
        name="contentdocument",
    ),
    path(
        "contentdocument_highlighted/<int:document_rag_id>/",
        contentdocumenthl,
        name="contentdocument_highlighted",
    ),
    path("rag/<int:project_id>/", rag, name="project-rag-page"),
    path("rag/<int:project_id>/<int:rag_id>", rag, name="project-rag-id-page"),
    path(
        "api/project-rags-by-project/<int:project_id>/<int:rag_id>/",
        views_api.ProjectRAGbyProjectIdAPIView.as_view(),
        name="projectrag-by-project-rag-id",
    ),
    path(
        "api/project-rags-by-project/<int:project_id>/",
        views_api.ProjectRAGbyProjectIdAPIView.as_view(),
        name="projectrag-by-project",
    ),
    path(
        (
            "project/<int:project_id>/tablechoice/iteration/"
            "<int:iteration_id>/page/<int:page>/"
        ),
        views_api.UpdateTableChoiceAPIView.as_view(),
        name="update-table-choice",
    ),
    path("product/", public_frontend_app, name="product"),
    path("company/", public_frontend_app, name="company"),
    path("blog/", public_frontend_app, name="blog"),
    path("team/", public_frontend_app, name="team"),
]
