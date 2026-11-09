"""
Socrates tools over the service and dealer directory (2026-11-09).

  services_search    service companies and investment dealers (labs, drillers,
                     geophysical contractors, consultants, engineers, dealers):
                     by name, category, region or commodity, with how many
                     juniors' releases named each one in the last 12 months
  services_provider  one firm: its profile (its own words), which companies'
                     releases name it and in what role, and its own news or
                     blog posts, the latest or those matching a keyword

Only firms in ServiceProvider.PUBLIC_STATUSES are visible (no drafts,
suspended or opted-out firms). The paid tier is never read here, so payment
cannot change an answer or an order. A mention counts when an admin
confirmed it or the extractor found the role in the same sentence
(confidence >= 0.8); below that, and rejected ones, are left out.
"""

from datetime import timedelta
from typing import Any, Dict, Optional

from django.db.models import Count, Max, Q

from .base import BaseMCPServer
from .data_filter import source_block

MENTION_DAYS = 365
MAX_ROWS = 25

# Names a reader uses for the region codes the directory stores (ISO 3166-2).
REGION_NAMES = {
    'canada': 'CA', 'united states': 'US', 'usa': 'US', 'u.s.': 'US', 'mexico': 'MX', 'peru': 'PE',
    'chile': 'CL', 'argentina': 'AR', 'brazil': 'BR', 'colombia': 'CO', 'ecuador': 'EC', 'australia': 'AU',
    'ontario': 'CA-ON', 'quebec': 'CA-QC', 'québec': 'CA-QC', 'british columbia': 'CA-BC', 'bc': 'CA-BC',
    'yukon': 'CA-YT', 'nunavut': 'CA-NU', 'northwest territories': 'CA-NT', 'manitoba': 'CA-MB',
    'saskatchewan': 'CA-SK', 'alberta': 'CA-AB', 'newfoundland': 'CA-NL', 'labrador': 'CA-NL',
    'new brunswick': 'CA-NB', 'nova scotia': 'CA-NS', 'nevada': 'US-NV', 'alaska': 'US-AK',
    'arizona': 'US-AZ', 'idaho': 'US-ID', 'montana': 'US-MT', 'utah': 'US-UT', 'wyoming': 'US-WY',
}


def _iso(v) -> Optional[str]:
    return v.isoformat() if v else None


def _mention_filter(prefix: str = '') -> Q:
    """Mentions that count: confirmed, or found in the naming sentence."""
    from core.models.services import ServiceMention
    return (~Q(**{f'{prefix}status': 'rejected'})
            & (Q(**{f'{prefix}status': 'confirmed'}) | Q(**{f'{prefix}confidence__gte': ServiceMention.CONFIRM_THRESHOLD})))


def _region_code(text: str) -> str:
    t = (text or '').strip()
    return REGION_NAMES.get(t.lower(), t.upper())


def _snippet(text: str, term: str, width: int = 260) -> str:
    at = text.lower().find(term.lower())
    if at < 0:
        return text[:width * 2]
    start = max(0, at - width)
    return ('…' if start else '') + text[start:at + len(term) + width] + '…'


class ServicesToolsServer(BaseMCPServer):
    """Service companies and dealers."""

    def _register_tools(self):
        self.register_tool(
            'services_search',
            "Service companies and investment dealers that work for junior miners: assay labs, drillers, "
            "geophysical contractors, geological consultants, engineers, environmental firms and dealers "
            "(underwriters, agents, brokers). Filter by words in the name or description, category "
            "('assay', 'drilling', 'geophysics', 'resource estimation', 'dealers'), region ('Ontario', "
            "'Nevada', 'CA-BC', 'Peru') or commodity. Each row says how many juniors' releases named the "
            "firm in the last 12 months and in what role, which is the platform's own evidence; the "
            "description is the firm's. Use services_provider for one firm in full.",
            {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Words in the firm name, alias, description or services'},
                    'category': {'type': 'string', 'description': 'A category name or slug, e.g. assay, drilling, geophysics, dealers'},
                    'region': {'type': 'string', 'description': 'Province, state, country or ISO code where the firm works'},
                    'commodity': {'type': 'string', 'description': 'e.g. gold, copper, lithium, uranium'},
                    'kind': {'type': 'string', 'enum': ['service', 'dealer']},
                    'limit': {'type': 'integer', 'description': 'Firms to return (default 10, max 25)'},
                },
            },
            self._services_search,
        )
        self.register_tool(
            'services_provider',
            "One service company or dealer in full: what it does and where (its own description, "
            "services, offices, the certificates it states), which companies' releases name it and in "
            "what role (lab, driller, report author, lead agent, finder) with the release links, and its "
            "own news or blog posts: the latest, or those matching `query`. The profile and the posts are "
            "the firm's own words: say so. Link the posts and the releases.",
            {
                'type': 'object',
                'properties': {
                    'firm': {'type': 'string', 'description': 'Firm name, alias, website domain or id'},
                    'query': {'type': 'string', 'description': "Optional: words to find in the firm's own posts"},
                    'limit': {'type': 'integer', 'description': 'Posts and mentions to return (default 8, max 20)'},
                },
                'required': ['firm'],
            },
            self._services_provider,
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _visible():
        from core.models.services import ServiceProvider
        return ServiceProvider.objects.filter(is_active=True, is_deleted=False,
                                              status__in=ServiceProvider.PUBLIC_STATUSES)

    @staticmethod
    def _since():
        from core.trading_calendar import today_et
        return today_et() - timedelta(days=MENTION_DAYS)

    def _resolve(self, ref: str):
        """(provider, candidates): one firm, or the names that matched when
        the reference is ambiguous."""
        from core.service_catalog import domain_of

        ref = (ref or '').strip()
        if not ref:
            return None, []
        qs = self._visible()
        if ref.isdigit():
            return qs.filter(id=int(ref)).first(), []
        exact = qs.filter(Q(name__iexact=ref) | Q(legal_name__iexact=ref) | Q(aliases__alias__iexact=ref)).distinct()
        if exact.count() == 1:
            return exact.first(), []
        if '.' in ref and ' ' not in ref:
            by_domain = qs.filter(domain=domain_of(ref)).first()
            if by_domain:
                return by_domain, []
        loose = qs.filter(Q(name__icontains=ref) | Q(aliases__alias__icontains=ref)).distinct()
        n = loose.count()
        if n == 1:
            return loose.first(), []
        pool = exact if exact.exists() else loose
        return None, list(pool.values_list('name', flat=True)[:10])

    # ------------------------------------------------------------------ search
    def _services_search(self, query: str = None, category: str = None, region: str = None,
                         commodity: str = None, kind: str = None, limit: int = 10) -> Dict[str, Any]:
        from core.models import Project
        from core.models.services import ServiceCategory, ServiceMention

        qs = self._visible().prefetch_related('categories')
        applied: Dict[str, Any] = {}
        if kind in ('service', 'dealer'):
            qs = qs.filter(kind=kind)
            applied['kind'] = kind
        if category:
            c = category.strip()
            cats = list(ServiceCategory.objects.filter(Q(slug__iexact=c) | Q(name__icontains=c)
                                                       | Q(slug__icontains=c.replace(' ', '-'))))
            if not cats:
                tops = ServiceCategory.objects.filter(parent__isnull=True).order_by('sort_order')
                return {'found': False, 'error': f'No category "{category}".',
                        'categories': [t.name for t in tops]}
            ids = {x.id for x in cats} | set(ServiceCategory.objects.filter(parent__in=cats).values_list('id', flat=True))
            qs = qs.filter(categories__id__in=ids).distinct()
            applied['category'] = sorted({x.name for x in cats})
        if commodity:
            wanted = commodity.strip().lower()
            code = next((k for k, label in Project.COMMODITY_TYPES
                         if wanted in (k, str(label).lower()) or wanted in str(label).lower()), None)
            if code is None:
                return {'found': False, 'error': f'Unknown commodity "{commodity}".'}
            qs = qs.filter(commodities__contains=[code])
            applied['commodity'] = code
        if query:
            q = query.strip()
            qs = qs.filter(Q(name__icontains=q) | Q(legal_name__icontains=q) | Q(aliases__alias__icontains=q)
                           | Q(tagline__icontains=q) | Q(description__icontains=q)
                           | Q(offerings__name__icontains=q)).distinct()
            applied['query'] = q

        live = _mention_filter('mentions__') & Q(mentions__mentioned_on__gte=self._since())
        qs = qs.annotate(named_12m=Count('mentions', filter=live, distinct=True),
                         companies_12m=Count('mentions__company', filter=live, distinct=True),
                         posts=Count('releases', distinct=True), latest_post=Max('releases__release_date'))
        firms = list(qs.order_by('-companies_12m', 'name')[:300])

        if region:
            code = _region_code(region)
            text = region.strip().lower()

            def works_there(p):
                regions = [r.upper() for r in (p.service_regions or [])]
                if p.serves_worldwide or code in regions or any(r.startswith(code + '-') for r in regions):
                    return True
                return any(text in f'{o.city} {o.region} {o.country}'.lower() or o.region.upper() == code
                           for o in p.offices.all())
            firms = [p for p in firms if works_there(p)]
            applied['region'] = code

        limit = max(1, min(int(limit or 10), MAX_ROWS))
        role_labels = dict(ServiceMention.ROLES)
        rows = []
        for p in firms[:limit]:
            roles = (p.mentions.filter(_mention_filter(), mentioned_on__gte=self._since())
                     .values('role').annotate(n=Count('id')).order_by('-n'))
            rows.append({
                'id': p.id, 'name': p.name,
                'kind': 'Investment dealer' if p.kind == 'dealer' else 'Service company',
                'website': p.website or None,
                'categories': [c.name for c in p.categories.all()],
                'regions': (p.service_regions or [])[:15], 'serves_worldwide': p.serves_worldwide,
                'commodities': p.commodities or [],
                'tagline': p.tagline or None,
                'named_in_releases_12m': p.named_12m, 'companies_12m': p.companies_12m,
                'roles_12m': {role_labels.get(r['role'], r['role']): r['n'] for r in roles},
                'own_posts_stored': p.posts, 'latest_post': _iso(p.latest_post),
            })
        out = {'found': bool(rows), 'returned': len(rows), 'total_matches': len(firms), 'filters': applied,
               'firms': rows,
               'note': ('named_in_releases_12m counts juniors\' releases that name the firm in a role; '
                        'the tagline and categories come from the firm.')}
        if not rows:
            out['message'] = ('No firm in the directory matches. The directory is new and small: say so, '
                              'and do not name firms from general knowledge as if the platform had them.')
        return out

    # ------------------------------------------------------------------ one firm
    def _services_provider(self, firm: str, query: str = None, limit: int = 8) -> Dict[str, Any]:
        from core.models.services import ServiceMention

        p, candidates = self._resolve(firm)
        if p is None:
            if candidates:
                return {'found': False, 'error': f'"{firm}" matches several firms; name one.',
                        'candidates': candidates}
            return {'found': False, 'error': f'No firm "{firm}" in the directory.'}
        limit = max(1, min(int(limit or 8), 20))
        role_labels = dict(ServiceMention.ROLES)

        profile = {
            'id': p.id, 'name': p.name, 'legal_name': p.legal_name or None,
            'kind': 'Investment dealer' if p.kind == 'dealer' else 'Service company',
            'website': p.website or None, 'tagline': p.tagline or None,
            'description': source_block(p.description, url=p.website or None, title=p.name) if p.description else None,
            'categories': [c.name for c in p.categories.all()],
            'services': [{'name': o.name, 'description': o.description or None} for o in p.offerings.all()[:20]],
            'offices': [', '.join(x for x in (o.city, o.region or o.country) if x)
                        + (' (head office)' if o.is_head_office else '') for o in p.offices.all()[:20]],
            'regions': p.service_regions or [], 'serves_worldwide': p.serves_worldwide,
            'commodities': p.commodities or [],
            'certificates': [{'standard': c.standard, 'scope': c.scope or None,
                              'checked_by_platform': bool(c.verified_at)} for c in p.certifications.all()[:15]],
            'founded': p.founded_year, 'qualified_persons_on_staff': p.qp_count,
        }
        if p.kind == 'dealer':
            profile['registration'] = (
                f'CIRO membership checked by the platform on {p.registration_checked_at.date().isoformat()}'
                if p.registration_checked_at else
                'Registration not checked by the platform; '
                + ('the firm states it is a CIRO member' if p.ciro_member else 'the site states none'))

        counted = p.mentions.filter(_mention_filter(), mentioned_on__gte=self._since())
        roles = counted.values('role').annotate(n=Count('id')).order_by('-n')
        companies = (counted.values('company_id', 'company__name', 'company__slug')
                     .annotate(n=Count('id'), last=Max('mentioned_on')).order_by('-n', '-last')[:10])
        recent = (p.mentions.filter(_mention_filter()).select_related('company', 'news_release')
                  .order_by('-mentioned_on')[:limit])
        mentions = {
            'named_in_releases_12m': counted.count(),
            'companies_12m': counted.values('company_id').distinct().count(),
            'by_role_12m': {role_labels.get(r['role'], r['role']): r['n'] for r in roles},
            'companies': [{'company': c['company__name'], 'times': c['n'], 'last': _iso(c['last']),
                           'url': f"/companies/{c['company_id']}-{c['company__slug']}" if c['company__slug']
                           else f"/companies/{c['company_id']}"} for c in companies],
            'recent': [{
                'company': m.company.name, 'company_url': m.company.profile_path,
                'role': role_labels.get(m.role, m.role), 'date': _iso(m.mentioned_on),
                'release': m.news_release.title if m.news_release_id else None,
                'url': (m.news_release.url or m.company.profile_path) if m.news_release_id else m.company.profile_path,
                'evidence': source_block(m.evidence, title=m.company.name),
                'reviewed': m.status == 'confirmed',
            } for m in recent],
        }

        posts_qs = p.releases.all()
        if query:
            q = query.strip()
            posts_qs = posts_qs.filter(Q(title__icontains=q) | Q(full_text__icontains=q))
        posts = []
        for r in posts_qs.order_by('-release_date', '-id')[:limit]:
            text = r.full_text or r.summary or ''
            posts.append({
                'title': r.title, 'date': _iso(r.release_date), 'url': r.url,
                'text': source_block(_snippet(text, query) if query else text[:600], url=r.url, title=r.title)
                if text else None,
            })
        return {
            'found': True, 'firm': p.name, 'profile': profile, 'mentions': mentions,
            'own_posts': {'stored': p.releases.count(), 'matching': posts_qs.count() if query else None,
                          'query': query or None, 'posts': posts,
                          'last_checked': _iso(p.releases_checked_at.date() if p.releases_checked_at else None)},
            'note': ("The profile, services, certificates and posts are the firm's own words, not verified "
                     "by the platform unless marked. The mentions are what issuers' releases say the firm did."),
        }
