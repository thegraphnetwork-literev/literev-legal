from django.urls import path
from django.http import HttpResponse
from literev.views import HomePageView, search, running, projectpage, generate_summary, tableselect, contentdocument, historicalpage

from rest_framework.routers import DefaultRouter
from literev.api import views as views_api

router = DefaultRouter()
router.register(r'research-rags', views_api.ResearchRAGViewSet, basename='researchrag')
router.register(r'research-documents-rag', views_api.ProjectDocumentRAGViewSet, basename='researchdocumentsrag')
router.register(r'research', views_api.ResearchViewSet, basename='research')

api_urlpatterns = [
    path(r"", include(router.urls)),
]


urlpatterns = [
    # enable these for celery
    path("status/", lambda request: HttpResponse("OK", status=200), name="status-view"),
    path('', HomePageView.as_view(), name='home'),
    path('search/', search, name='search'),
    path('running/', running, name='running'),
    path('historicalpage/', historicalpage, name='historicalpage'),
    path('project/<int:project_id>/', projectpage, name='projectpage'),
    path("tableselect/<int:project_id>/<int:refinement_id>/<int:iteration_id>/page=<int:num>/order_by=<str:order_by>/", tableselect, name="tableselect"),
    path("tableselect/<int:project_id>/<int:refinement_id>/", tableselect, name="tableselect-default"),
    path('contentdocument/<int:document_id>', contentdocument, name='contentdocument'),
    path("generatesummary/<int:cluster_id>/", generate_summary, name="generate-summary"),
    path("api/research-rags-by-research/<int:research_id>/", views_api.ResearchRAGbyResearchIdAPIView.as_view(), name="researchrag-by-research"),
]
