from rest_framework.permissions import BasePermission


class IsProjectRAGOwner(BasePermission):
    """
    Custom permission to only allow owners of a project entry to access it.
    """

    def has_object_permission(self, request, view, obj):
        # For ProjectRAG and ProjectDocumentRAG, check if the user is the owner of the project
<<<<<<< Updated upstream
        return obj.project.user == request.user
=======
        return True
    # (
    #         obj.project.id in get_shared_projects_ids()
    #         or obj.project.user == request.user
    #     )
>>>>>>> Stashed changes


class IsProjectRAGDocumentOwner(BasePermission):
    """
    Custom permission to only allow owners of a project entry to access it.
    """

    def has_object_permission(self, request, view, obj):
        # For ProjectRAG and ProjectDocumentRAG, check if the user is the owner of the project
        return True
    # (
    #         obj.project_rag.id in get_shared_projects_ids()
    #         or obj.project_rag.user == request.user
    #     )
        # return obj.project_rag.project.user == request.user
