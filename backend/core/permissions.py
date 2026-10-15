"""
Permission classes shared by the viewsets.

StaffEditsOrReadOnly: anyone may read; a registered account may use the
viewset's `create` action (the "Submit a company" page posts a row that
waits for approval, see CompanyViewSet.create); every other write, an
update, a delete, or a POST action added later, needs staff. The company
viewset ran on IsAuthenticatedOrReadOnly until 2026-10-15, which let any
registered account (a free investor signup included) update or delete any
company through the API; no page on the site does that for a non-staff
user, and company representatives edit their own company through the
company-portal views, which check `request.user.company`. The first cut
of this class refused the create too and broke the submit page for a few
hours the same day; the second opened every POST, which a future action
would have inherited.
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission


class StaffEditsOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if getattr(view, 'action', None) == 'create':
            return True
        return bool(user.is_staff)
