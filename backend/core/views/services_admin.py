"""
Superuser API for the service and dealer directory (Phase 1).

  GET  /api/admin/services/providers/                 firms with their mention counts
  POST /api/admin/services/providers/                 add a firm by hand {name, kind, website?, categories?, aliases?}
  GET/PATCH/DELETE /api/admin/services/providers/<id>/
  POST /api/admin/services/providers/<id>/extract/    re-run the extractor for one firm (12 months)
  GET  /api/admin/services/onboard/                   recent onboarding runs
  POST /api/admin/services/onboard/                   {urls: "one per line" | [..], kind, publish}
  GET  /api/admin/services/onboard/<id>/              one run's checklist
  GET  /api/admin/services/mentions/                  the review queue (?status, ?provider, ?max_confidence, ?offset)
  POST /api/admin/services/mentions/review/           {ids: [..], status: confirmed | rejected | pending}
  GET  /api/admin/services/categories/                the category tree
  GET  /api/admin/services/review/                    the firm-level review: one card per firm
  POST /api/admin/services/providers/<id>/trust/      {trusted: bool}: confirm its 0.8 mentions, now and later
  POST /api/admin/services/providers/<id>/releases/   crawl its own news or blog posts (24 months)
  GET  /api/admin/services/claims/                    claim and removal requests (?status)
  POST /api/admin/services/claims/<id>/               {action: approve | reject, notes}

Every change here moves the public directory's cache version
(core/service_directory.bump_cache), so /services shows it at once.
"""

import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from ..models.services import (KINDS, ServiceCategory, ServiceMention, ServiceOnboardingRun, ServiceProvider,
                               ServiceProviderAlias)
from ..permissions import IsSuperUser
from ..service_catalog import domain_of
from ..service_directory import bump_cache
from ..trading_calendar import today_et

logger = logging.getLogger(__name__)

MAX_URLS_PER_POST = 50
EDITABLE_FIELDS = (
    'name', 'legal_name', 'website', 'logo_url', 'tagline', 'description', 'hq_city', 'hq_region',
    'hq_country', 'listed_ticker', 'listed_exchange', 'general_email', 'phone', 'linkedin_url',
    'inquiry_email', 'registration_note', 'employee_band', 'news_url',
)
BOOL_FIELDS = ('serves_worldwide', 'ciro_member', 'offers_retail_accounts', 'is_active')
STATUS_VALUES = {k for k, _ in ServiceProvider.STATUS}
KIND_VALUES = {k for k, _ in KINDS}


def _counts(qs):
    since = today_et() - timedelta(days=365)
    live = Q(mentions__mentioned_on__gte=since) & ~Q(mentions__status='rejected')
    return qs.annotate(
        mentions_12m=Count('mentions', filter=live, distinct=True),
        companies_12m=Count('mentions__company', filter=live, distinct=True),
        pending=Count('mentions', filter=Q(mentions__status='pending'), distinct=True),
        alias_count=Count('aliases', distinct=True),
    )


def _row(p) -> dict:
    return {
        'id': p.id, 'name': p.name, 'kind': p.kind, 'website': p.website, 'domain': p.domain,
        'status': p.status, 'source': p.source, 'tier': p.tier,
        'categories': [c.slug for c in p.categories.all()],
        'mentions_12m': getattr(p, 'mentions_12m', None), 'companies_12m': getattr(p, 'companies_12m', None),
        'pending': getattr(p, 'pending', None), 'alias_count': getattr(p, 'alias_count', None),
        'mentions_trusted_at': p.mentions_trusted_at.isoformat() if p.mentions_trusted_at else None,
        'updated_at': p.updated_at.isoformat() if p.updated_at else None,
    }


def _detail(p) -> dict:
    d = _row(p)
    d.update({f: getattr(p, f) for f in EDITABLE_FIELDS})
    d.update({f: getattr(p, f) for f in BOOL_FIELDS})
    d.update({
        'founded_year': p.founded_year, 'qp_count': p.qp_count, 'commodities': p.commodities,
        'service_regions': p.service_regions,
        'registration_checked_at': p.registration_checked_at.isoformat() if p.registration_checked_at else None,
        'aliases': [{'id': a.id, 'alias': a.alias, 'case_sensitive': a.case_sensitive}
                    for a in p.aliases.order_by('alias')],
        'offerings': [{'name': o.name, 'category': o.category.slug if o.category else '',
                       'description': o.description} for o in p.offerings.select_related('category')],
        'offices': [{'name': o.name, 'city': o.city, 'region': o.region, 'country': o.country,
                     'is_head_office': o.is_head_office} for o in p.offices.all()],
        'certifications': [{'standard': c.standard, 'scope': c.scope, 'number': c.number,
                            'issued_by': c.issued_by,
                            'valid_until': c.valid_until.isoformat() if c.valid_until else None,
                            'verified': bool(c.verified_at)} for c in p.certifications.all()],
        'recent_mentions': [_mention(m) for m in p.mentions.select_related('provider', 'company', 'news_release')
                            .exclude(status='rejected').order_by('-mentioned_on')[:15]],
        'runs': [_run(r) for r in p.onboarding_runs.order_by('-created_at')[:5]],
        'releases_checked_at': p.releases_checked_at.isoformat() if p.releases_checked_at else None,
        'release_count': p.releases.count(),
        'releases': [{'id': r.id, 'title': r.title, 'url': r.url,
                      'date': r.release_date.isoformat() if r.release_date else None,
                      'chars': len(r.full_text or ''), 'body_status': r.body_status}
                     for r in p.releases.order_by('-release_date', '-id')[:10]],
    })
    return d


def _mention(m) -> dict:
    r = m.news_release
    return {
        'id': m.id, 'provider_id': m.provider_id, 'provider_name': m.provider.name,
        'role': m.role, 'role_label': m.get_role_display(), 'source': m.source, 'alias': m.alias,
        'evidence': m.evidence, 'mentioned_on': m.mentioned_on.isoformat(), 'confidence': m.confidence,
        'status': m.status,
        'company': {'id': m.company_id, 'name': m.company.name, 'path': m.company.profile_path},
        'release': ({'id': r.id, 'title': r.title, 'url': r.url} if r else None),
        'financing_id': m.financing_id,
    }


def _run(r) -> dict:
    return {
        'id': r.id, 'url': r.url, 'kind': r.kind, 'publish': r.publish, 'status': r.status,
        'steps': r.steps or {}, 'provider_id': r.provider_id,
        'provider_name': r.provider.name if r.provider_id and r.provider else None,
        'pages_read': r.pages_read or [], 'used_browser': r.used_browser,
        'cost_usd': float(r.cost_usd or 0), 'error': r.error,
        'notes': (r.extracted or {}).get('notes') or [],
        'created_at': r.created_at.isoformat(), 'finished_at': r.finished_at.isoformat() if r.finished_at else None,
    }


def _apply_aliases(p, aliases) -> None:
    """Replace the firm's aliases with `aliases` ([{alias, case_sensitive}])."""
    wanted = {}
    for a in aliases or []:
        text = str((a or {}).get('alias') or '').strip()[:200]
        if len(text) >= 2:
            wanted[text] = bool((a or {}).get('case_sensitive'))
    p.aliases.exclude(alias__in=list(wanted)).delete()
    for text, cs in wanted.items():
        ServiceProviderAlias.objects.update_or_create(provider=p, alias=text, defaults={'case_sensitive': cs})


@api_view(['GET', 'POST'])
@permission_classes([IsSuperUser])
def admin_service_providers(request):
    if request.method == 'POST':
        name = str(request.data.get('name') or '').strip()[:200]
        kind = request.data.get('kind') or 'service'
        if not name:
            return Response({'error': 'name is required'}, status=status.HTTP_400_BAD_REQUEST)
        if kind not in KIND_VALUES:
            return Response({'error': 'kind must be service or dealer'}, status=status.HTTP_400_BAD_REQUEST)
        website = str(request.data.get('website') or '').strip()[:200]
        if website and ServiceProvider.objects.filter(domain=domain_of(website), is_deleted=False).exists():
            return Response({'error': f'A firm already has {domain_of(website)}'}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            p = ServiceProvider.objects.create(name=name, kind=kind, website=website, source='admin')
            cats = ServiceCategory.objects.filter(slug__in=request.data.get('categories') or [])
            p.categories.add(*cats)
            _apply_aliases(p, request.data.get('aliases') or [{'alias': name, 'case_sensitive': False}])
        bump_cache()
        return Response(_detail(p), status=status.HTTP_201_CREATED)

    qs = ServiceProvider.objects.filter(is_deleted=False).prefetch_related('categories')
    if q := (request.GET.get('q') or '').strip():
        qs = qs.filter(Q(name__icontains=q) | Q(domain__icontains=q) | Q(aliases__alias__icontains=q)).distinct()
    if (kind := request.GET.get('kind')) in KIND_VALUES:
        qs = qs.filter(kind=kind)
    if (st := request.GET.get('status')) in STATUS_VALUES:
        qs = qs.filter(status=st)
    rows = [_row(p) for p in _counts(qs).order_by('-companies_12m', 'name')[:500]]
    totals = ServiceMention.objects.aggregate(
        pending=Count('id', filter=Q(status='pending')), confirmed=Count('id', filter=Q(status='confirmed')),
        rejected=Count('id', filter=Q(status='rejected')))
    return Response({'results': rows, 'mention_totals': totals,
                     'statuses': [{'key': k, 'label': v} for k, v in ServiceProvider.STATUS]})


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsSuperUser])
def admin_service_provider_detail(request, provider_id):
    p = _counts(ServiceProvider.objects.filter(pk=provider_id, is_deleted=False)).first()
    if p is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    if request.method == 'DELETE':
        p.soft_delete()
        bump_cache()
        return Response(status=status.HTTP_204_NO_CONTENT)
    if request.method == 'PATCH':
        data = request.data
        if 'website' in data:
            dom = domain_of(str(data.get('website') or ''))
            if dom and ServiceProvider.objects.filter(domain=dom, is_deleted=False).exclude(pk=p.pk).exists():
                return Response({'error': f'Another firm already has {dom}'}, status=status.HTTP_400_BAD_REQUEST)
        if 'kind' in data and data['kind'] not in KIND_VALUES:
            return Response({'error': 'kind must be service or dealer'}, status=status.HTTP_400_BAD_REQUEST)
        if 'status' in data and data['status'] not in STATUS_VALUES:
            return Response({'error': 'unknown status'}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            bands = {k for k, _ in ServiceProvider.EMPLOYEE_BANDS}
            for f in EDITABLE_FIELDS:
                if f in data:
                    max_len = ServiceProvider._meta.get_field(f).max_length or 2000
                    value = str(data.get(f) or '').strip()[:max_len]
                    if f == 'employee_band' and value not in bands:
                        value = ''
                    setattr(p, f, value)
            for f in BOOL_FIELDS:
                if f in data:
                    setattr(p, f, bool(data.get(f)))
            for f in ('kind', 'status'):
                if f in data:
                    setattr(p, f, data[f])
            if data.get('registration_checked'):
                p.registration_checked_at = timezone.now()
            elif data.get('registration_checked') is False:
                p.registration_checked_at = None
            p.save()
            if 'categories' in data:
                p.categories.set(ServiceCategory.objects.filter(slug__in=data.get('categories') or []))
            if 'aliases' in data:
                _apply_aliases(p, data.get('aliases'))
        bump_cache()
        p = _counts(ServiceProvider.objects.filter(pk=p.pk)).first()
    return Response(_detail(p))


@api_view(['POST'])
@permission_classes([IsSuperUser])
def admin_service_provider_extract(request, provider_id):
    from ..tasks_services import extract_service_mentions_task

    if not ServiceProvider.objects.filter(pk=provider_id, is_deleted=False).exists():
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    res = extract_service_mentions_task.apply_async(kwargs={'days': 365, 'provider_ids': [provider_id]})
    return Response({'queued': res.id}, status=status.HTTP_202_ACCEPTED)


@api_view(['GET', 'POST'])
@permission_classes([IsSuperUser])
def admin_service_onboard(request):
    from ..service_onboarding import normalise_url
    from ..tasks_services import onboard_service_provider_task

    if request.method == 'GET':
        runs = ServiceOnboardingRun.objects.select_related('provider').order_by('-created_at')[:50]
        return Response({'results': [_run(r) for r in runs]})

    raw = request.data.get('urls') or ''
    urls = raw if isinstance(raw, list) else str(raw).replace(',', '\n').splitlines()
    # One run per domain: two runs for the same site on parallel workers
    # would both pass the duplicate check and create the firm twice.
    by_domain = {}
    for u in urls:
        u = normalise_url(str(u))
        if u and domain_of(u) and domain_of(u) not in by_domain:
            by_domain[domain_of(u)] = u
    urls = list(by_domain.values())
    if not urls:
        return Response({'error': 'Give at least one URL'}, status=status.HTTP_400_BAD_REQUEST)
    if len(urls) > MAX_URLS_PER_POST:
        return Response({'error': f'At most {MAX_URLS_PER_POST} URLs at a time'}, status=status.HTTP_400_BAD_REQUEST)
    kind = request.data.get('kind') or 'auto'
    if kind not in KIND_VALUES | {'auto'}:
        return Response({'error': 'kind must be auto, service or dealer'}, status=status.HTTP_400_BAD_REQUEST)
    publish = request.data.get('publish', True) is not False
    # One URL: someone is watching, so the interactive worker. A list: the
    # scrape worker, which is built for a queue of crawls.
    queue = 'interactive' if len(urls) == 1 else 'scrape'
    runs = []
    for url in urls:
        run = ServiceOnboardingRun.objects.create(url=url[:500], kind=kind, publish=publish, created_by=request.user)
        transaction.on_commit(lambda rid=run.id: onboard_service_provider_task.apply_async(args=[rid], queue=queue))
        runs.append(run)
    return Response({'results': [_run(r) for r in runs]}, status=status.HTTP_202_ACCEPTED)


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_service_onboard_detail(request, run_id):
    run = ServiceOnboardingRun.objects.select_related('provider').filter(pk=run_id).first()
    if run is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(_run(run))


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_service_mentions(request):
    qs = ServiceMention.objects.select_related('provider', 'company', 'news_release')
    st = request.GET.get('status') or 'pending'
    if st in {k for k, _ in ServiceMention.STATUS}:
        qs = qs.filter(status=st)
    if (pid := request.GET.get('provider')) and pid.isdigit():
        qs = qs.filter(provider_id=int(pid))
    if (role := request.GET.get('role')) in {k for k, _ in ServiceMention.ROLES}:
        qs = qs.filter(role=role)
    try:
        max_conf = float(request.GET['max_confidence']) if request.GET.get('max_confidence') else None
    except ValueError:
        max_conf = None
    if max_conf is not None:
        qs = qs.filter(confidence__lte=max_conf)
    total = qs.count()
    try:
        offset = max(0, int(request.GET.get('offset') or 0))
    except ValueError:
        offset = 0
    # Least confident first: those are the ones the review is for.
    rows = qs.order_by('confidence', '-mentioned_on', 'id')[offset:offset + 50]
    return Response({'results': [_mention(m) for m in rows], 'total': total, 'offset': offset,
                     'roles': [{'key': k, 'label': v} for k, v in ServiceMention.ROLES]})


@api_view(['POST'])
@permission_classes([IsSuperUser])
def admin_service_mention_review(request):
    ids = [i for i in (request.data.get('ids') or []) if isinstance(i, int)][:500]
    new_status = request.data.get('status')
    if new_status not in {k for k, _ in ServiceMention.STATUS} or not ids:
        return Response({'error': 'ids and a status (confirmed, rejected, pending) are required'},
                        status=status.HTTP_400_BAD_REQUEST)
    reviewed = {'reviewed_by': request.user, 'reviewed_at': timezone.now()} if new_status != 'pending' \
        else {'reviewed_by': None, 'reviewed_at': None}
    n = ServiceMention.objects.filter(id__in=ids).update(status=new_status, **reviewed)
    bump_cache()
    return Response({'updated': n})


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_service_categories(request):
    tops = ServiceCategory.objects.filter(parent__isnull=True).prefetch_related('children').order_by('sort_order')
    return Response({'results': [
        {'slug': t.slug, 'name': t.name, 'kind': t.kind,
         'children': [{'slug': c.slug, 'name': c.name} for c in t.children.order_by('sort_order')]}
        for t in tops]})


@api_view(['POST'])
@permission_classes([IsSuperUser])
def admin_service_provider_trust(request, provider_id):
    """{trusted: true}: the admin has read a sample of the firm's matches.
    Its pending mentions at or above the threshold are confirmed now, and
    later extraction runs confirm its new ones (service_mentions.save_found).
    {trusted: false} stops that; what is confirmed stays confirmed."""
    p = ServiceProvider.objects.filter(pk=provider_id, is_deleted=False).first()
    if p is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    confirmed = 0
    with transaction.atomic():
        if request.data.get('trusted', True) is not False:
            p.mentions_trusted_at, p.mentions_trusted_by = timezone.now(), request.user
            confirmed = p.mentions.filter(status='pending', confidence__gte=ServiceMention.CONFIRM_THRESHOLD).update(
                status='confirmed', reviewed_by=request.user, reviewed_at=timezone.now())
        else:
            p.mentions_trusted_at, p.mentions_trusted_by = None, None
        p.save(update_fields=['mentions_trusted_at', 'mentions_trusted_by', 'updated_at'])
    bump_cache()
    return Response({'trusted': bool(p.mentions_trusted_at), 'confirmed': confirmed,
                     'mentions_trusted_at': p.mentions_trusted_at.isoformat() if p.mentions_trusted_at else None})


@api_view(['POST'])
@permission_classes([IsSuperUser])
def admin_service_provider_releases(request, provider_id):
    from ..tasks_services import crawl_service_releases_task

    p = ServiceProvider.objects.filter(pk=provider_id, is_deleted=False).first()
    if p is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    if not p.website:
        return Response({'error': 'The firm has no website'}, status=status.HTTP_400_BAD_REQUEST)
    res = crawl_service_releases_task.apply_async(args=[p.id], kwargs={'months': 24}, queue='scrape')
    return Response({'queued': res.id}, status=status.HTTP_202_ACCEPTED)


REVIEW_SAMPLES = 5
REVIEW_LOW_ROWS = 25


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_service_review(request):
    """The firm-level review: one card per firm with something left to
    decide. A firm needs a decision while it is untrusted and has pending
    mentions at or above the threshold; its pending mentions below the
    threshold are listed one by one, trusted or not."""
    threshold = ServiceMention.CONFIRM_THRESHOLD
    high = Q(mentions__status='pending', mentions__confidence__gte=threshold)
    low = Q(mentions__status='pending', mentions__confidence__lt=threshold)
    firms = (ServiceProvider.objects.filter(is_deleted=False)
             .annotate(pending_high=Count('mentions', filter=high, distinct=True),
                       pending_low=Count('mentions', filter=low, distinct=True),
                       confirmed=Count('mentions', filter=Q(mentions__status='confirmed'), distinct=True),
                       companies=Count('mentions__company', filter=~Q(mentions__status='rejected'), distinct=True))
             .filter(Q(pending_high__gt=0, mentions_trusted_at__isnull=True) | Q(pending_low__gt=0))
             .order_by('-pending_high', '-pending_low', 'name'))
    role_labels = dict(ServiceMention.ROLES)
    cards = []
    for p in firms[:100]:
        live = p.mentions.exclude(status='rejected')
        roles = {r['role']: r['n'] for r in live.values('role').annotate(n=Count('id'))}
        samples = (p.mentions.filter(status='pending', confidence__gte=threshold)
                   .select_related('provider', 'company', 'news_release').order_by('?')[:REVIEW_SAMPLES])
        lows = (p.mentions.filter(status='pending', confidence__lt=threshold)
                .select_related('provider', 'company', 'news_release').order_by('-mentioned_on')[:REVIEW_LOW_ROWS])
        cards.append({
            'id': p.id, 'name': p.name, 'kind': p.kind, 'domain': p.domain,
            'trusted': bool(p.mentions_trusted_at),
            'pending_high': p.pending_high, 'pending_low': p.pending_low, 'confirmed': p.confirmed,
            'companies': p.companies,
            'roles': [{'role': k, 'label': role_labels.get(k, k), 'n': n}
                      for k, n in sorted(roles.items(), key=lambda kv: -kv[1])],
            'aliases': list(p.aliases.values_list('alias', flat=True)),
            'samples': [_mention(m) for m in samples],
            'low': [_mention(m) for m in lows],
        })
    trusted = ServiceProvider.objects.filter(is_deleted=False, mentions_trusted_at__isnull=False).count()
    return Response({
        'cards': cards,
        'firms_to_decide': sum(1 for c in cards if not c['trusted'] and c['pending_high']),
        'low_to_read': ServiceMention.objects.filter(status='pending', confidence__lt=threshold).count(),
        'trusted_firms': trusted,
        'threshold': threshold,
    })


def _claim(c) -> dict:
    p = c.provider
    return {
        'id': c.id, 'intent': c.intent, 'intent_label': c.get_intent_display(),
        'status': c.status, 'status_label': c.get_status_display(),
        'provider': {'id': p.id, 'name': p.name, 'path': p.profile_path, 'domain': p.domain or None,
                     'status': p.status, 'members': p.members.count()},
        'user': {'id': c.user_id, 'email': c.user.email, 'name': c.user.get_full_name() or c.user.username},
        'work_email': c.work_email, 'email_domain': c.email_domain, 'domain_matches': c.domain_matches,
        'job_title': c.job_title, 'message': c.message,
        'email_verified_at': c.email_verified_at.isoformat() if c.email_verified_at else None,
        'review_notes': c.review_notes, 'reviewed_at': c.reviewed_at.isoformat() if c.reviewed_at else None,
        'created_at': c.created_at.isoformat(),
    }


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_service_claims(request):
    from ..models.services import ServiceClaimRequest

    qs = ServiceClaimRequest.objects.select_related('provider', 'user')
    st = request.GET.get('status') or 'open'
    if st == 'open':
        qs = qs.filter(status__in=ServiceClaimRequest.OPEN)
    elif st in {k for k, _ in ServiceClaimRequest.STATUS}:
        qs = qs.filter(status=st)
    counts = dict(ServiceClaimRequest.objects.values_list('status').annotate(n=Count('id')))
    return Response({'results': [_claim(c) for c in qs.order_by('-created_at')[:200]], 'counts': counts})


@api_view(['POST'])
@permission_classes([IsSuperUser])
def admin_service_claim_decide(request, claim_id):
    from ..models.services import ServiceClaimRequest
    from ..service_claims import decide

    c = ServiceClaimRequest.objects.select_related('provider', 'user').filter(pk=claim_id).first()
    if c is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    action = request.data.get('action')
    if action not in ('approve', 'reject'):
        return Response({'error': 'action must be approve or reject'}, status=status.HTTP_400_BAD_REQUEST)
    err = decide(c, request.user, action == 'approve', str(request.data.get('notes') or ''))
    if err:
        return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
    c.refresh_from_db()
    return Response(_claim(c))
