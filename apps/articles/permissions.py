from rest_framework.permissions import BasePermission

from apps.core.permissions import is_admin


class IsArticleAdmin(BasePermission):
    def has_permission(self, request, view):
        return is_admin(request.user)
