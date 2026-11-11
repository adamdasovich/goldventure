"""
The public service and dealer directory (Phase 2, 2026-11-10): what
/services, a firm's page and the "who works on this company" panels show.

Rules, the same as the Socrates tools (mcp_servers/services_tools.py):
  * only firms in ServiceProvider.PUBLIC_STATUSES (no drafts, suspended or
    opted-out firms);
  * a mention counts when an admin confirmed it, or the extractor found the
    role in the naming sentence (confidence >= 0.8), never when rejected;
  * the paid tier is never read: order is by how many companies named the
    firm in the last 12 months, then name.

Everything here is cached under a version key that bump_cache() moves on any
admin, claim or member change.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Dict, List, Optional

from django.core.cache import cache
from django.db.models import Count, Max, Q

MENTION_DAYS = 365
PANEL_DAYS = 730
CACHE_TTL = 600
VERSION_KEY = 'services:dir:v'
PAGE_SIZE = 30


def cache_version() -> int:
    v = cache.get(VERSION_KEY)
    if v is None:
        v = 1
        cache.set(VERSION_KEY, v, None)
    return v


def bump_cache() -> None:
    try:
        cache.incr(VERSION_KEY)
    except ValueError:
        cache.set(VERSION_KEY, 2, None)


def cached(key: str, build):
    full = f'services:dir:{cache_version()}:{key}'
    hit = cache.get(full)
    if hit is None:
        hit = build()
        cache.set(full, hit, CACHE_TTL)
    return hit


def visible():
    from .models.services import ServiceProvider
    return ServiceProvider.objects.filter(is_active=True, is_deleted=False,
                                          status__in=ServiceProvider.PUBLIC_STATUSES)


def mention_filter(prefix: str = '') -> Q:
    from .models.services import ServiceMention
    return (~Q(**{f'{prefix}status': 'rejected'})
            & (Q(**{f'{prefix}status': 'confirmed'})
               | Q(**{f'{prefix}confidence__gte': ServiceMention.CONFIRM_THRESHOLD})))


def _since(days: int = MENTION_DAYS):
    from .trading_calendar import today_et
    return today_et() - timedelta(days=days)


def _iso(v) -> Optional[str]:
    return v.isoformat() if v else None


def _kind_label(kind: str) -> str:
    return 'Investment dealer' if kind == 'dealer' else 'Service company'


def _company_path(company_id: int, slug: Optional[str]) -> str:
    return f'/companies/{company_id}-{slug}' if slug else f'/companies/{company_id}'


def _commodity_labels() -> Dict[str, str]:
    from .models import Project
    return {k: str(v) for k, v in Project.COMMODITY_TYPES}


def category_tree() -> List[Dict]:
    """Top-level categories with their children and how many visible firms
    each holds (a firm in a child counts toward its parent)."""
    from .models.services import ServiceCategory

    vis = visible().values_list('id', flat=True)
    counts = dict(ServiceCategory.objects.annotate(
        n=Count('providers', filter=Q(providers__id__in=vis), distinct=True)).values_list('id', 'n'))
    tops = list(ServiceCategory.objects.filter(parent__isnull=True).order_by('sort_order', 'name'))
    kids = list(ServiceCategory.objects.filter(parent__isnull=False).order_by('sort_order', 'name'))
    out = []
    for t in tops:
        children = [c for c in kids if c.parent_id == t.id]
        firm_ids = set(visible().filter(categories__in=[t, *children]).values_list('id', flat=True))
        out.append({
            'slug': t.slug, 'name': t.name, 'kind': t.kind, 'description': t.description,
            'firms': len(firm_ids),
            'children': [{'slug': c.slug, 'name': c.name, 'firms': counts.get(c.id, 0)} for c in children],
        })
    return out


def find_category(slug: str):
    from .models.services import ServiceCategory
    return ServiceCategory.objects.filter(slug=slug).select_related('parent').first()


def _card(p, roles_by_firm: Dict[int, Dict[str, int]], commodity_labels: Dict[str, str]) -> Dict:
    return {
        'id': p.id, 'name': p.name, 'path': p.profile_path, 'kind': p.kind, 'kind_label': _kind_label(p.kind),
        'tagline': p.tagline, 'website': p.website or None, 'logo_url': p.logo_url or None,
        'hq': ', '.join(x for x in (p.hq_city, p.hq_region or p.hq_country) if x) or None,
        'categories': [{'slug': c.slug, 'name': c.name} for c in p.categories.all()],
        'commodities': [commodity_labels.get(c, c) for c in (p.commodities or [])][:8],
        'serves_worldwide': p.serves_worldwide,
        'named_12m': p.named_12m, 'companies_12m': p.companies_12m,
        'roles_12m': roles_by_firm.get(p.id, {}),
        'claimed': p.status in ('claimed', 'published'),
    }


def list_providers(kind: str = '', category: str = '', commodity: str = '', region: str = '',
                   q: str = '', page: int = 1) -> Dict:
    from .models.services import ServiceCategory, ServiceMention

    qs = visible().prefetch_related('categories')
    applied: Dict[str, str] = {}
    if kind in ('service', 'dealer'):
        qs = qs.filter(kind=kind)
        applied['kind'] = kind
    cat = None
    if category:
        cat = ServiceCategory.objects.filter(slug=category).first()
        if cat:
            ids = {cat.id} | set(ServiceCategory.objects.filter(parent=cat).values_list('id', flat=True))
            qs = qs.filter(categories__id__in=ids).distinct()
            applied['category'] = cat.slug
    if commodity:
        qs = qs.filter(commodities__contains=[commodity])
        applied['commodity'] = commodity
    if q:
        term = q.strip()[:80]
        qs = qs.filter(Q(name__icontains=term) | Q(legal_name__icontains=term) | Q(aliases__alias__icontains=term)
                       | Q(tagline__icontains=term) | Q(description__icontains=term)
                       | Q(offerings__name__icontains=term)).distinct()
        applied['q'] = term
    live = mention_filter('mentions__') & Q(mentions__mentioned_on__gte=_since())
    qs = qs.annotate(named_12m=Count('mentions', filter=live, distinct=True),
                     companies_12m=Count('mentions__company', filter=live, distinct=True))
    firms = list(qs.order_by('-companies_12m', '-named_12m', 'name'))
    if region:
        code = region.strip().upper()[:10]

        def works_there(p):
            regions = [r.upper() for r in (p.service_regions or [])]
            if p.serves_worldwide or code in regions or any(r.startswith(code + '-') for r in regions):
                return True
            return (p.hq_region or '').upper().startswith(code)
        firms = [p for p in firms if works_there(p)]
        applied['region'] = code

    total = len(firms)
    page = max(1, int(page or 1))
    chunk = firms[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    labels = dict(ServiceMention.ROLES)
    roles: Dict[int, Dict[str, int]] = {}
    for r in (ServiceMention.objects.filter(mention_filter(), provider__in=[p.id for p in chunk],
                                            mentioned_on__gte=_since())
              .values('provider_id', 'role').annotate(n=Count('id')).order_by('-n')):
        roles.setdefault(r['provider_id'], {})[labels.get(r['role'], r['role'])] = r['n']
    commodity_labels = _commodity_labels()
    return {
        'total': total, 'page': page, 'pages': max(1, -(-total // PAGE_SIZE)), 'filters': applied,
        'category': ({'slug': cat.slug, 'name': cat.name, 'description': cat.description,
                      'parent': {'slug': cat.parent.slug, 'name': cat.parent.name} if cat.parent_id else None}
                     if cat else None),
        'results': [_card(p, roles, commodity_labels) for p in chunk],
    }


def provider_detail(provider_id: int) -> Optional[Dict]:
    from .models.services import ServiceMention

    p = (visible().filter(pk=provider_id)
         .prefetch_related('categories', 'offerings', 'offices', 'certifications').first())
    if p is None:
        return None
    labels = dict(ServiceMention.ROLES)
    commodity_labels = _commodity_labels()
    counted = p.mentions.filter(mention_filter(), mentioned_on__gte=_since())
    by_role = {labels.get(r['role'], r['role']): r['n']
               for r in counted.values('role').annotate(n=Count('id')).order_by('-n')}
    companies = [{
        'id': c['company_id'], 'name': c['company__name'],
        'path': _company_path(c['company_id'], c['company__slug']),
        'ticker': c['company__ticker_symbol'] or None, 'times': c['n'], 'last': _iso(c['last']),
    } for c in (counted.values('company_id', 'company__name', 'company__slug', 'company__ticker_symbol')
                .annotate(n=Count('id'), last=Max('mentioned_on')).order_by('-n', '-last')[:30])]
    recent = []
    for m in (p.mentions.filter(mention_filter()).select_related('company', 'news_release', 'project')
              .order_by('-mentioned_on', '-id')[:25]):
        rel = m.news_release
        recent.append({
            'date': _iso(m.mentioned_on), 'role': labels.get(m.role, m.role),
            'company': m.company.name, 'company_path': m.company.profile_path,
            'project': m.project.name if m.project_id else None,
            'release': rel.title if rel else None, 'release_url': rel.url if rel else None,
            'evidence': m.evidence, 'source': m.source,
        })
    posts = [{'title': r.title, 'date': _iso(r.release_date), 'url': r.url}
             for r in p.releases.order_by('-release_date', '-id')[:6]]
    out = {
        'id': p.id, 'name': p.name, 'legal_name': p.legal_name or None, 'path': p.profile_path,
        'kind': p.kind, 'kind_label': _kind_label(p.kind),
        'website': p.website or None, 'domain': p.domain or None, 'logo_url': p.logo_url or None,
        'tagline': p.tagline, 'description': p.description,
        'founded_year': p.founded_year, 'employee_band': p.get_employee_band_display() if p.employee_band else None,
        'hq': ', '.join(x for x in (p.hq_city, p.hq_region, p.hq_country) if x) or None,
        'listed': f'{p.listed_exchange}:{p.listed_ticker}' if p.listed_ticker else None,
        'categories': [{'slug': c.slug, 'name': c.name} for c in p.categories.all()],
        'commodities': [commodity_labels.get(c, c) for c in (p.commodities or [])],
        'regions': p.service_regions or [], 'serves_worldwide': p.serves_worldwide,
        'qp_count': p.qp_count,
        'contacts': {'email': p.general_email or None, 'phone': p.phone or None,
                     'linkedin': p.linkedin_url or None},
        'offerings': [{'name': o.name, 'description': o.description} for o in p.offerings.all()[:30]],
        'offices': [{'name': o.name, 'city': o.city, 'region': o.region, 'country': o.country,
                     'head_office': o.is_head_office} for o in p.offices.all()[:30]],
        'certifications': [{'standard': c.standard, 'scope': c.scope, 'valid_until': _iso(c.valid_until),
                            'checked': bool(c.verified_at)} for c in p.certifications.all()[:20]],
        'mentions': {'named_12m': counted.count(),
                     'companies_12m': counted.values('company_id').distinct().count(),
                     'by_role_12m': by_role, 'companies': companies, 'recent': recent},
        'posts': posts, 'posts_stored': p.releases.count(),
        'claimed': p.status in ('claimed', 'published'),
        'updated_at': _iso(p.updated_at),
    }
    if p.kind == 'dealer':
        out['registration'] = (
            f'CIRO membership checked by Junior Mining Intelligence on {p.registration_checked_at.date().isoformat()}.'
            if p.registration_checked_at else
            'Registration not checked by Junior Mining Intelligence; see the firm and CIRO for its registration.')
    return out


def company_panel(company_id: int, project_id: Optional[int] = None) -> List[Dict]:
    """Firms the company's releases name in a role over the last two years,
    one row per firm and role: [{provider, role, times, last, release}]."""
    from .models.services import ServiceMention

    labels = dict(ServiceMention.ROLES)
    qs = (ServiceMention.objects.filter(mention_filter(), company_id=company_id,
                                         mentioned_on__gte=_since(PANEL_DAYS),
                                         provider__in=visible())
          .select_related('provider', 'news_release'))
    if project_id:
        qs = qs.filter(project_id=project_id)
    rows: Dict[tuple, Dict] = {}
    for m in qs.order_by('-mentioned_on', '-id'):
        key = (m.provider_id, m.role)
        row = rows.get(key)
        if row is None:
            rel = m.news_release
            rows[key] = {
                'provider': {'id': m.provider.id, 'name': m.provider.name, 'path': m.provider.profile_path,
                             'kind': m.provider.kind},
                'role': labels.get(m.role, m.role), 'times': 1, 'last': _iso(m.mentioned_on),
                'release': rel.title if rel else None, 'release_url': rel.url if rel else None,
            }
        else:
            row['times'] += 1
    return sorted(rows.values(), key=lambda r: (r['last'] or ''), reverse=True)


def financing_dealers(financing_id: int) -> List[Dict]:
    """The dealers a round's lead_agent names (the extractor's 'financing'
    mentions), each linked to its profile."""
    from .models.services import ServiceMention

    labels = dict(ServiceMention.ROLES)
    out, seen = [], set()
    for m in (ServiceMention.objects.filter(mention_filter(), financing_id=financing_id, provider__in=visible())
              .select_related('provider').order_by('role', 'provider__name')):
        if m.provider_id in seen:
            continue
        seen.add(m.provider_id)
        out.append({'id': m.provider.id, 'name': m.provider.name, 'path': m.provider.profile_path,
                    'role': labels.get(m.role, m.role)})
    return out


def sitemap_rows() -> List[Dict]:
    return [{'path': p.profile_path, 'updated_at': _iso(p.updated_at)}
            for p in visible().order_by('id')]
