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

IsSuperUser / IsStaffOrSuperUser: the admin endpoints' gates, in place of an
`if not request.user.is_superuser: return 403` at the top of each view
(docs/DATA_EXPORTS.md §5.2 B4). On a viewset that overrides
get_permissions, an action's permission_classes are ignored, so the gate
goes in get_permissions there.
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


class IsSuperUser(BasePermission):
    """Superusers only. DRF's IsAdminUser checks is_staff, which quietly let
    staff-but-not-superuser accounts approve and reject glossary content
    while every docstring said superuser.

    The 403 carries the sentence as both `error` (what the admin pages read,
    as the inline checks these classes replaced answered) and `detail`
    (DRF's own key)."""
    message = {'error': 'Superuser access required.', 'detail': 'Superuser access required.'}

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_superuser)


class IsStaffOrSuperUser(BasePermission):
    """Staff or superusers: onboarding, the property-listing queue. (Not
    publishing a Socrates answer: superusers only since 2026-11-22.) The 403
    body is as IsSuperUser's."""
    message = {'error': 'Admin access required.', 'detail': 'Admin access required.'}

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))
