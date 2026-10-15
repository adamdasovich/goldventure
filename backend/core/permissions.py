"""
Permission classes shared by the viewsets.

IsStaffOrReadOnly: anyone may read, only staff may write. The company
viewset ran on IsAuthenticatedOrReadOnly until 2026-10-15, which let any
registered account (a free investor signup included) create, update or
delete any company through the API; no page on the site does that for a
non-staff user, and company representatives edit their own company through
the company-portal views, which check `request.user.company`.
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsStaffOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)
