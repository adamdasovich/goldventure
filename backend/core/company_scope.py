"""
Which companies a reader means: the one definition of a live company, the
user's watchlist, and the commodity the JMI indexes assign each company.

    live_companies()          active, not deleted, approved: what the profile
                              shows and every export, screen and pipeline reads
    find_default_watchlist()  the one rule for which list is "the" watchlist
    watched_company_ids()     every company on any of the user's lists
    with_commodity()          companies with `active_projects` and `commodity`
                              (index_calc.assign_commodity) attached
    Scope                     the data exports' shared filters over all of it

A watchlist's own pages read `watchlist.companies.filter(is_deleted=False)`,
not live_companies(), on purpose: a watched company that goes inactive or is
unapproved stays on the list, where its owner can see it and remove it.
"""

from django.db.models import Prefetch

from core.index_calc import assign_commodity
from core.models import Company, Project, Watchlist


def live_companies():
    return Company.objects.filter(is_active=True, is_deleted=False, approval_status='approved')


def find_default_watchlist(user):
    """The user's watchlist (the default one, else their first), or None.
    Never creates one: the header badge and the alerts digest read it on
    every page load and every evening, and must not write.
    views/dashboard.py's _get_default_watchlist adds the create."""
    return (
        Watchlist.objects.filter(user=user, is_default=True).first()
        or Watchlist.objects.filter(user=user).first()
    )


def watched_company_ids(user):
    return set(Watchlist.objects.filter(user=user).values_list('companies__id', flat=True)) - {None}


def with_commodity(qs):
    """The companies of `qs`, in its order, each with `active_projects` and
    `commodity` attached."""
    companies = list(qs.prefetch_related(
        Prefetch('projects', queryset=Project.objects.filter(is_active=True), to_attr='active_projects')))
    for c in companies:
        c.commodity = assign_commodity(c, c.active_projects)[0]
    return companies


class Scope:
    """The live companies an export covers after the shared filters
    (watchlist, picked companies, exchange, commodity), each with
    `active_projects` and `commodity` attached."""

    def __init__(self, user, values, *, exchange='exchange', commodity='commodity'):
        qs = live_companies()
        if values.get('watchlist'):
            qs = qs.filter(id__in=watched_company_ids(user))
        if values.get('companies'):
            qs = qs.filter(id__in=values['companies'])
        if exchange and values.get(exchange):
            qs = qs.filter(exchange__in=values[exchange])
        wanted = values.get(commodity) if commodity else None
        self.companies = {c.id: c for c in with_commodity(qs.order_by('name'))
                          if not wanted or c.commodity in wanted}
        self.ids = list(self.companies)

    def __getitem__(self, company_id):
        return self.companies[company_id]
