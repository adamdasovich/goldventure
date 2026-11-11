"""
The public service and dealer directory (Phase 2, 2026-11-10).

GET  /api/services/                         firms (?kind ?category ?commodity ?region ?q ?page) + categories
GET  /api/services/<id>/                    one firm's profile, mentions and posts; 404 when not public
GET  /api/companies/<id>/service-providers/ firms the company's releases name in a role (2 years)
GET  /api/projects/<id>/service-providers/  the same for one project
GET  /api/services/sitemap/                 every public profile path, for sitemap.ts
GET  /api/financings/<id>/dealers/          the directory's dealers named in the round's lead_agent
POST /api/services/<id>/claim/              (signed in) claim the profile or ask for its removal
POST /api/services/claims/verify/           the emailed link's token
GET  /api/account/service-listings/         (signed in) the firms you manage and your open requests
PATCH /api/account/service-listings/<id>/   (member) edit the profile's basics

Rules and ordering live in core/service_directory.py; the claim steps in
core/service_claims.py.
"""

import re

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .. import service_directory as sd


class ClaimThrottle(UserRateThrottle):
    rate = '10/hour'


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


@api_view(['GET'])
@permission_classes([AllowAny])
def services_directory(request):
    qp = request.query_params
    args = {
        'kind': (qp.get('kind') or '')[:10], 'category': (qp.get('category') or '')[:80],
        'commodity': (qp.get('commodity') or '')[:30], 'region': (qp.get('region') or '')[:10],
        'q': (qp.get('q') or '')[:80], 'page': max(1, min(_int(qp.get('page'), 1), 100)),
    }
    key = 'list:' + '|'.join(f'{k}={v}' for k, v in sorted(args.items()))

    def build():
        data = sd.list_providers(**args)
        data['categories'] = sd.category_tree()
        return data
    return Response(sd.cached(key, build))


@api_view(['GET'])
@permission_classes([AllowAny])
def services_provider_detail(request, provider_id):
    data = sd.cached(f'detail:{provider_id}', lambda: sd.provider_detail(provider_id) or {})
    if not data:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def company_service_providers(request, company_id):
    return Response({'results': sd.cached(f'company:{company_id}', lambda: sd.company_panel(company_id))})


@api_view(['GET'])
@permission_classes([AllowAny])
def project_service_providers(request, project_id):
    from ..models import Project
    company_id = Project.objects.filter(pk=project_id).values_list('company_id', flat=True).first()
    if company_id is None:
        return Response({'results': []})
    return Response({'results': sd.cached(f'project:{project_id}',
                                          lambda: sd.company_panel(company_id, project_id=project_id))})


@api_view(['GET'])
@permission_classes([AllowAny])
def financing_dealers(request, financing_id):
    return Response({'results': sd.cached(f'financing:{financing_id}', lambda: sd.financing_dealers(financing_id))})


@api_view(['GET'])
@permission_classes([AllowAny])
def services_sitemap(request):
    return Response({'results': sd.cached('sitemap', sd.sitemap_rows),
                     'categories': [c['slug'] for c in sd.cached('categories', sd.category_tree) if c['firms']]})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([ClaimThrottle])
def services_claim(request, provider_id):
    from ..service_claims import create_claim

    p = sd.visible().filter(pk=provider_id).first()
    if p is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    body = request.data or {}
    claim, err = create_claim(request.user, p, str(body.get('intent') or ''), str(body.get('work_email') or ''),
                              str(body.get('job_title') or ''), str(body.get('message') or ''))
    if err:
        return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'status': claim.status, 'work_email': claim.work_email}, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([ClaimThrottle])
def services_claim_verify(request):
    from ..service_claims import verify

    claim, err = verify(str((request.data or {}).get('token') or ''))
    if err:
        return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'status': claim.status, 'intent': claim.intent,
                     'provider': {'name': claim.provider.name, 'path': claim.provider.profile_path}})


# Member editing ----------------------------------------------------------

TEXT_FIELDS = {  # field: max length
    'tagline': 120, 'description': 2000, 'hq_city': 100, 'hq_region': 10, 'hq_country': 100,
    'phone': 40,
}
URL_FIELDS = ('linkedin_url',)
EMAIL_FIELDS = ('general_email',)


def _listing(p, user) -> dict:
    return {
        'id': p.id, 'name': p.name, 'path': p.profile_path, 'status': p.status, 'kind': p.kind,
        'website': p.website, 'tagline': p.tagline, 'description': p.description,
        'hq_city': p.hq_city, 'hq_region': p.hq_region, 'hq_country': p.hq_country,
        'phone': p.phone, 'general_email': p.general_email, 'linkedin_url': p.linkedin_url,
        'founded_year': p.founded_year, 'employee_band': p.employee_band,
        'employee_bands': [{'value': v, 'label': lbl} for v, lbl in p.EMPLOYEE_BANDS],
        'commodities': p.commodities or [], 'service_regions': p.service_regions or [],
        'serves_worldwide': p.serves_worldwide,
        'categories': [c.name for c in p.categories.all()],
        'updated_at': p.updated_at.isoformat() if p.updated_at else None,
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def account_service_listings(request):
    from ..models import Project
    from ..models.services import ServiceClaimRequest

    members = request.user.service_memberships.select_related('provider').prefetch_related('provider__categories')
    claims = (ServiceClaimRequest.objects.filter(user=request.user).select_related('provider')
              .order_by('-created_at')[:20])
    return Response({
        'listings': [_listing(m.provider, request.user) for m in members if not m.provider.is_deleted],
        'requests': [{'id': c.id, 'provider': c.provider.name, 'path': c.provider.profile_path,
                      'intent': c.intent, 'status': c.status, 'status_label': c.get_status_display(),
                      'created_at': c.created_at.isoformat()} for c in claims],
        'commodity_choices': [{'value': k, 'label': str(v)} for k, v in Project.COMMODITY_TYPES],
    })


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def account_service_listing_detail(request, provider_id):
    from django.core.validators import URLValidator, validate_email
    from django.core.exceptions import ValidationError

    from ..email_service import EmailService
    from ..models import Project
    from ..models.services import ServiceProvider

    m = request.user.service_memberships.select_related('provider').filter(provider_id=provider_id).first()
    if m is None or m.provider.is_deleted:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    p = m.provider
    body = request.data or {}
    errors, changed = {}, []
    for field, limit in TEXT_FIELDS.items():
        if field in body:
            val = str(body.get(field) or '').strip()
            val = val if field == 'description' else re.sub(r'\s+', ' ', val)
            if len(val) > limit:
                errors[field] = f'{limit} characters at most.'
                continue
            setattr(p, field, val.upper() if field == 'hq_region' else val)
            changed.append(field)
    for field in URL_FIELDS:
        if field in body:
            val = str(body.get(field) or '').strip()
            if val:
                try:
                    URLValidator(schemes=['https', 'http'])(val)
                except ValidationError:
                    errors[field] = 'A web address starting with https://'
                    continue
            setattr(p, field, val)
            changed.append(field)
    for field in EMAIL_FIELDS:
        if field in body:
            val = str(body.get(field) or '').strip()
            if val:
                try:
                    validate_email(val)
                except ValidationError:
                    errors[field] = 'An email address.'
                    continue
            setattr(p, field, val)
            changed.append(field)
    if 'founded_year' in body:
        v = body.get('founded_year')
        if v in (None, ''):
            p.founded_year = None
            changed.append('founded_year')
        elif 1800 <= _int(v) <= 2100:
            p.founded_year = _int(v)
            changed.append('founded_year')
        else:
            errors['founded_year'] = 'A year, e.g. 1998.'
    if 'employee_band' in body:
        v = str(body.get('employee_band') or '')
        if v and v not in dict(ServiceProvider.EMPLOYEE_BANDS):
            errors['employee_band'] = 'Pick one of the bands.'
        else:
            p.employee_band = v
            changed.append('employee_band')
    if 'commodities' in body:
        valid = {k for k, _ in Project.COMMODITY_TYPES}
        vals = body.get('commodities') or []
        if not isinstance(vals, list) or any(v not in valid for v in vals):
            errors['commodities'] = 'Pick from the list.'
        else:
            p.commodities = list(dict.fromkeys(vals))[:20]
            changed.append('commodities')
    if 'service_regions' in body:
        vals = body.get('service_regions') or []
        if isinstance(vals, str):
            vals = [x for x in re.split(r'[\s,;]+', vals) if x]
        cleaned = [str(v).strip().upper() for v in vals if re.fullmatch(r'[A-Za-z]{2}(-[A-Za-z0-9]{1,3})?', str(v).strip())]
        if len(cleaned) != len(vals):
            errors['service_regions'] = 'Codes like CA-ON, US-NV or PE, separated by commas.'
        else:
            p.service_regions = list(dict.fromkeys(cleaned))[:60]
            changed.append('service_regions')
    if 'serves_worldwide' in body:
        p.serves_worldwide = bool(body.get('serves_worldwide'))
        changed.append('serves_worldwide')
    if errors:
        return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)
    if changed:
        p.save()
        sd.bump_cache()
        EmailService.send_admin_notice(
            f'Directory profile edited: {p.name}',
            f'{request.user.email} edited {", ".join(sorted(set(changed)))} on {p.name}.\n'
            f'Page: {p.profile_path}')
    return Response(_listing(p, request.user))
