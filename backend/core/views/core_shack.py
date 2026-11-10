"""
The Core Shack: the paid featured-company card and its admin.

Public:
  GET /api/core-shack/current/          today's feature with its live dossier (cached 10 min)
  GET /api/core-shack/archive/          past features, newest first ("Previously in the Core Shack")

Superuser:
  GET  /api/admin/core-shack/           every feature, newest first
  POST /api/admin/core-shack/           create
  GET/PATCH/DELETE /api/admin/core-shack/<id>/
  POST /api/admin/core-shack/<id>/image/   multipart {file}: the project photo
  GET  /api/admin/core-shack/<id>/preview/ the card payload for any feature, live or not

The dossier is the point of the design: the company's paid copy is a
headline and a pitch; the price, market cap, last financing, insider net,
latest release and flagship project are the platform's own rows and the
buyer cannot remove them.
"""

import logging
import re
import uuid
from datetime import date, timedelta
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.db.models import Count
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..models import (
    Company, CoreShackFeature, Financing, MarketData, NewsRelease, Project,
    SpeakerEvent, StockPrice,
)
from ..models.core_shack import (
    CTA_LABEL_MAX, DEFAULT_STATS, FILINGS_NOTE_MAX, HEADLINE_MAX, PITCH_MAX, STAT_CHOICES,
)
from ..permissions import IsSuperUser
from ..security_utils import is_safe_url

logger = logging.getLogger(__name__)

CACHE_KEY = 'core_shack:current'
CACHE_TTL = 600

# Promotional language the card will not carry. CSA Staff Notice 51-356
# (problematic promotional activities) is the reason the copy is this short
# and this plain; the model's "no recommendations" rule applies here too.
BANNED_PHRASES = [
    r'\bundervalued\b', r'\bguarantee[ds]?\b', r'\bcan\'?t lose\b', r'\bsure thing\b',
    r'\bprice target\b', r'\btarget price\b', r'\bbuy now\b', r'\bstrong buy\b',
    r'\b\d+x\b', r'\b\d{2,}% (upside|return|gain)s?\b', r'\bmoon\b', r'\bexplosive\b',
    r'\bnext (barrick|newmont|agnico)\b', r'\bwill (double|triple|soar|surge)\b',
    r'\brisk[- ]free\b',
]


# --------------------------------------------------------------------------
# Dossier
# --------------------------------------------------------------------------

def _money(v) -> str:
    if v is None:
        return ''
    v = float(v)
    if abs(v) >= 1e9:
        return f"${v / 1e9:.2f}B"
    if abs(v) >= 1e6:
        return f"${v / 1e6:.1f}M"
    if abs(v) >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${v:,.0f}"


def _company_href(c) -> str:
    return c.profile_path


def _logo(c, request=None) -> str:
    if c.logo_file:
        try:
            path = c.logo_file.name
            return f"{settings.SITE_URL.rstrip('/')}/{settings.MEDIA_URL.strip('/')}/{path}"
        except Exception:  # noqa: BLE001
            pass
    return c.logo_url or ''


def _price(c) -> dict:
    """Latest close and the stored day change, StockPrice first, MarketData after."""
    sp = StockPrice.objects.filter(company=c).order_by('-date').first()
    if sp:
        return {
            'close': float(sp.close_price) if sp.close_price is not None else None,
            'change_percent': float(sp.change_percent) if sp.change_percent is not None else None,
            'currency': sp.currency or 'CAD',
            'date': sp.date.isoformat(),
        }
    md = MarketData.objects.filter(company=c).order_by('-date').first()
    if md:
        close = getattr(md, 'close_price', None)
        return {
            'close': float(close) if close is not None else None,
            'change_percent': None,
            'currency': 'CAD',
            'date': md.date.isoformat() if getattr(md, 'date', None) else None,
        }
    return {'close': float(c.current_price) if c.current_price is not None else None,
            'change_percent': None, 'currency': 'CAD', 'date': None}


def _insiders(c) -> dict:
    try:
        from ..tasks_insiders import company_insider_summary
        s = company_insider_summary(c.id)
        w = (s.get('windows') or {}).get('90') or {}
        buys = w.get('buys') or {}
        sells = w.get('sells') or {}
        return {
            'net_value': w.get('net_value'),
            'buy_count': buys.get('count', 0),
            'sell_count': sells.get('count', 0),
            'insiders_buying': buys.get('insiders', 0),
            'filings_count': s.get('filings_count', 0),
            'url': _company_href(c) + '?tab=insiders',
        }
    except Exception:  # noqa: BLE001
        logger.exception("core shack: insider summary failed for %s", c.id)
        return {'net_value': None, 'buy_count': 0, 'sell_count': 0, 'insiders_buying': 0,
                'filings_count': 0, 'url': _company_href(c) + '?tab=insiders'}


def _last_financing(c) -> dict | None:
    f = (Financing.objects.filter(company=c, is_deleted=False)
         .exclude(status='cancelled').order_by('-announced_date', '-id').first())
    if not f:
        return None
    return {
        'amount': float(f.amount_raised_usd) if f.amount_raised_usd is not None else None,
        'amount_text': _money(f.amount_raised_usd),
        'type': f.get_financing_type_display(),
        'status': f.status,
        'is_closed': bool(f.is_closed),
        'announced_date': f.announced_date.isoformat() if f.announced_date else None,
        'closing_date': f.closing_date.isoformat() if f.closing_date else None,
        'price_per_share': float(f.price_per_share) if getattr(f, 'price_per_share', None) else None,
        'url': f.press_release_url or (_company_href(c) + '?tab=financings'),
    }


def _latest_release(c) -> dict | None:
    nr = NewsRelease.objects.filter(company=c).order_by('-release_date', '-id').first()
    if not nr:
        return None
    return {
        'title': nr.title,
        'date': nr.release_date.isoformat(),
        'type': nr.get_release_type_display(),
        'url': nr.url or (_company_href(c) + '?tab=news'),
    }


def _releases_90d(c) -> int:
    return NewsRelease.objects.filter(company=c, release_date__gte=timezone.localdate() - timedelta(days=90)).count()


def _flagship(c, override=None) -> dict | None:
    p = override or Project.objects.filter(company=c).order_by('-is_flagship', 'name').first()
    if not p:
        return None
    return {
        'id': p.id,
        'name': p.name,
        'stage': p.get_project_stage_display() if p.project_stage else '',
        'stage_code': p.project_stage or '',
        'commodity': p.get_primary_commodity_display() if p.primary_commodity else '',
        'url': _company_href(c) + '?tab=projects',
    }


def _next_event(c, f) -> dict | None:
    if f.event_label and f.event_date and f.event_date >= timezone.localdate():
        return {'label': f.event_label, 'date': f.event_date.isoformat(), 'url': f.event_url or None}
    ev = (SpeakerEvent.objects.filter(company=c, status__in=['scheduled', 'live'],
                                      scheduled_start__gte=timezone.now() - timedelta(hours=1))
          .order_by('scheduled_start').first())
    if ev:
        return {'label': ev.title, 'date': ev.scheduled_start.date().isoformat(), 'url': '/events'}
    return None


def _stat_rows(keys, c, price, fin, ins, flagship, releases_90d) -> list:
    rows = []
    for k in keys:
        if k == 'market_cap':
            # Price x shares in the listing currency, as the profile page
            # shows it. The stored market_cap_usd is an FX conversion to USD
            # (backfill_market_cap) and only the fallback.
            close, shares = price.get('close'), c.shares_outstanding
            if close is not None and shares:
                rows.append({'key': k, 'label': 'Market cap', 'value': _money(close * shares),
                             'note': f"{price.get('currency', 'CAD')}, price x shares"})
            else:
                rows.append({'key': k, 'label': 'Market cap', 'value': _money(c.market_cap_usd) or '—',
                             'note': 'USD' if c.market_cap_usd else ''})
        elif k == 'price':
            v = price.get('close')
            chg = price.get('change_percent')
            rows.append({'key': k, 'label': 'Share price',
                         'value': f"{price.get('currency', 'CAD')} {v:.2f}" if v is not None else '—',
                         'note': f"{chg:+.1f}% on the day" if chg is not None else (price.get('date') or '')})
        elif k == 'last_financing':
            rows.append({'key': k, 'label': 'Last financing',
                         'value': fin['amount_text'] if fin and fin['amount_text'] else '—',
                         'note': (f"{fin['type']}, {'closed' if fin['is_closed'] else fin['status']} "
                                  f"{fin['announced_date'][:7] if fin['announced_date'] else ''}").strip()
                         if fin else 'none on record'})
        elif k == 'insider_net_90d':
            nv = ins.get('net_value')
            rows.append({'key': k, 'label': 'Insiders, 90 days',
                         'value': (('+' if nv > 0 else '−') + _money(abs(nv))) if nv else ('quiet' if ins.get('filings_count') else '—'),
                         'note': f"{ins.get('buy_count', 0)} buys, {ins.get('sell_count', 0)} sells (SEDI)"})
        elif k == 'flagship_stage':
            rows.append({'key': k, 'label': 'Flagship stage', 'value': flagship['stage'] if flagship else '—',
                         'note': f"{flagship['name']}" if flagship else ''})
        elif k == 'releases_90d':
            rows.append({'key': k, 'label': 'Releases, 90 days', 'value': str(releases_90d), 'note': 'press releases'})
        elif k == 'shares_outstanding':
            so = c.shares_outstanding
            rows.append({'key': k, 'label': 'Shares out', 'value': f"{so / 1e6:.0f}M" if so else '—', 'note': ''})
    return rows


def build_card(f: CoreShackFeature) -> dict:
    """The whole card payload: the feature's paid copy plus the live dossier."""
    c = f.company
    price = _price(c)
    fin = _last_financing(c)
    ins = _insiders(c)
    flagship = _flagship(c, f.flagship_project)
    releases_90d = _releases_90d(c)
    keys = [k for k in (f.stats or []) if k in dict(STAT_CHOICES)] or DEFAULT_STATS
    company_name = c.name
    return {
        'id': f.id,
        'status': f.status,
        'start_date': f.start_date.isoformat(),
        'end_date': f.end_date.isoformat(),
        'company': {
            'id': c.id, 'name': company_name, 'slug': c.slug, 'ticker': c.ticker_symbol,
            'exchange': c.exchange, 'logo': _logo(c), 'website': c.website,
            'url': _company_href(c),
        },
        'headline': f.headline,
        'pitch': f.pitch,
        'profile_url': c.profile_path,
        'cta': ({'label': f.cta_label or 'More from the company', 'url': f.cta_url}
                if f.cta_url else None),
        'disclosure': f.disclosure_text or f"Paid placement. {company_name} paid for this position.",
        'image_url': f.image_url or None,
        'video_url': f.video_url or None,
        'filings': ({'note': f.filings_note, 'url': f.filings_url} if f.filings_note else None),
        'price': price,
        'stats': _stat_rows(keys[:3], c, price, fin, ins, flagship, releases_90d),
        'dossier': {
            'latest_release': _latest_release(c),
            'last_financing': fin,
            'flagship': flagship,
            'insiders': ins,
            'next_event': _next_event(c, f),
            'releases_90d': releases_90d,
        },
        'ask_socrates_url': '/ask-socrates?' + urlencode({
            'company': c.id,
            'q': f"What has {company_name} announced in the last 90 days, and how is it funded?",
        }),
    }


# --------------------------------------------------------------------------
# Public
# --------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([AllowAny])
def core_shack_current(request):
    """Today's feature with its dossier, or {} when the shack is empty."""
    card = cache.get(CACHE_KEY)
    if card is None:
        f = CoreShackFeature.current()
        card = build_card(f) if f else {}
        cache.set(CACHE_KEY, card, CACHE_TTL if card else 120)
    return Response(card)


@api_view(['GET'])
@permission_classes([AllowAny])
def core_shack_archive(request):
    """Past features, newest first: the record that keeps the slot honest."""
    rows = cache.get('core_shack:archive')
    if rows is None:
        today = timezone.localdate()
        qs = (CoreShackFeature.objects.filter(is_active=True, end_date__lt=today)
              .select_related('company').order_by('-end_date')[:52])
        rows = [{
            'id': f.id,
            'start_date': f.start_date.isoformat(),
            'end_date': f.end_date.isoformat(),
            'headline': f.headline,
            'company': {'id': f.company.id, 'name': f.company.name, 'slug': f.company.slug,
                        'ticker': f.company.ticker_symbol, 'exchange': f.company.exchange,
                        'logo': _logo(f.company), 'url': _company_href(f.company)},
        } for f in qs]
        cache.set('core_shack:archive', rows, CACHE_TTL)
    return Response({'results': rows})


# --------------------------------------------------------------------------
# Admin
# --------------------------------------------------------------------------



def _row(f: CoreShackFeature) -> dict:
    return {
        'id': f.id,
        'status': f.status,
        'company': {'id': f.company.id, 'name': f.company.name, 'slug': f.company.slug,
                    'ticker': f.company.ticker_symbol, 'exchange': f.company.exchange,
                    'website': f.company.website, 'logo': _logo(f.company)},
        'headline': f.headline,
        'pitch': f.pitch,
        'cta_label': f.cta_label,
        'cta_url': f.cta_url,
        'start_date': f.start_date.isoformat(),
        'end_date': f.end_date.isoformat(),
        'is_active': f.is_active,
        'paid_by': f.paid_by,
        'disclosure_text': f.disclosure_text,
        'image_url': f.image_url,
        'video_url': f.video_url,
        'stats': f.stats or [],
        'event_label': f.event_label,
        'event_date': f.event_date.isoformat() if f.event_date else None,
        'event_url': f.event_url,
        'flagship_project': f.flagship_project_id,
        'filings_note': f.filings_note,
        'filings_url': f.filings_url,
        'created_at': f.created_at.isoformat(),
        'updated_at': f.updated_at.isoformat(),
    }


def _banned(text: str) -> str | None:
    low = (text or '').lower()
    for pat in BANNED_PHRASES:
        m = re.search(pat, low)
        if m:
            return m.group(0)
    return None


def _check_cta_url(url: str, company: Company) -> str | None:
    """A platform path, the company's own domain, or a document hosted here.
    Empty is fine: the link is optional."""
    url = (url or '').strip()
    if not url:
        return None
    if url.startswith('//'):
        # Protocol-relative: an off-site URL dressed as a path.
        return 'cta_url must be https:// or a path on this site'
    if url.startswith('/'):
        return None
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return 'cta_url must be https:// or a path on this site'
    host = parsed.netloc.lower().split(':')[0]
    site = urlparse(settings.SITE_URL).netloc.lower()
    allowed = {site, f"www.{site}"}
    if company.website:
        chost = urlparse(company.website if '://' in company.website else f"https://{company.website}").netloc.lower()
        if chost:
            allowed.update({chost, chost.removeprefix('www.'), f"www.{chost.removeprefix('www.')}"})
    if host not in allowed:
        return f"cta_url must be on the company's own site ({company.website or 'no website on record'}) or this site"
    ok, reason = is_safe_url(url, resolve_dns=False)
    if not ok:
        return f"cta_url rejected: {reason}"
    return None


def _parse_date(v, field):
    if v in (None, ''):
        return None, None
    try:
        return date.fromisoformat(str(v)[:10]), None
    except ValueError:
        return None, f"{field} must be YYYY-MM-DD"


def _apply(f: CoreShackFeature, data: dict, creating: bool):
    """Validate and copy the body onto the row. Returns an error message or None."""
    if creating or 'company_id' in data:
        try:
            cid = int(data.get('company_id'))
        except (TypeError, ValueError):
            return 'company_id is required'
        company = Company.objects.filter(pk=cid).first()
        if company is None:
            return 'Company not found'
        if not creating and company.pk != f.company_id:
            # A new company: the old one's flagship override is meaningless
            # and the CTA must be checked against the new domain, whether or
            # not the body repeats it.
            f.flagship_project = None
            data = {**data, 'cta_url': data.get('cta_url', f.cta_url)}
        f.company = company

    for field, limit in (('headline', HEADLINE_MAX), ('pitch', PITCH_MAX)):
        if creating or field in data:
            val = re.sub(r'\s+', ' ', str(data.get(field) or '')).strip()
            if not val:
                return f'{field} is required'
            if len(val) > limit:
                return f'{field} must be {limit} characters or fewer ({len(val)})'
            hit = _banned(val)
            if hit:
                return f'{field} contains promotional language the card will not carry: "{hit}"'
            setattr(f, field, val)

    if creating or 'cta_label' in data:
        val = str(data.get('cta_label') or 'More from the company').strip()[:CTA_LABEL_MAX]
        f.cta_label = val or 'More from the company'
    if creating or 'cta_url' in data:
        err = _check_cta_url(str(data.get('cta_url') or ''), f.company)
        if err:
            return err
        f.cta_url = str(data.get('cta_url') or '').strip()

    for field in ('start_date', 'end_date', 'event_date'):
        if creating or field in data:
            val, err = _parse_date(data.get(field), field)
            if err:
                return err
            if field != 'event_date' and val is None:
                return f'{field} is required'
            setattr(f, field, val)
    if f.end_date < f.start_date:
        return 'end_date must be on or after start_date'

    if 'paid_by' in data:
        if data.get('paid_by') not in dict(CoreShackFeature.PAID_BY):
            return f"paid_by must be one of {', '.join(dict(CoreShackFeature.PAID_BY))}"
        f.paid_by = data['paid_by']
    # A plan week is checked against the annual plan's allowance whenever
    # what it counts against changes; editing the copy of a past plan week
    # whose plan has since lapsed is not refused.
    if f.paid_by == 'company_plan' and (
            creating or any(k in data for k in ('paid_by', 'start_date', 'end_date', 'company_id'))):
        from ..advertising import check_plan_week
        err = check_plan_week(f.company, f.start_date, f.end_date, exclude_feature_id=f.pk)
        if err:
            return err

    if 'is_active' in data:
        f.is_active = bool(data.get('is_active'))
    if 'disclosure_text' in data:
        f.disclosure_text = str(data.get('disclosure_text') or '').strip()[:200]
    for field, limit in (('image_url', 500), ('video_url', 500), ('event_label', 120),
                         ('event_url', 500), ('filings_url', 500)):
        if field in data:
            val = str(data.get(field) or '').strip()[:limit]
            if val.startswith('//'):
                return f'{field} must be https:// or a path on this site'
            if val and not val.startswith('/') and field != 'event_label':
                ok, reason = is_safe_url(val, resolve_dns=False)
                if not ok:
                    return f'{field} rejected: {reason}'
            setattr(f, field, val)
    if 'filings_note' in data:
        f.filings_note = str(data.get('filings_note') or '').strip()[:FILINGS_NOTE_MAX]
    if 'stats' in data:
        keys = [k for k in (data.get('stats') or []) if k in dict(STAT_CHOICES)]
        f.stats = keys[:3]
    if 'flagship_project' in data:
        pid = data.get('flagship_project')
        if pid in (None, '', 0):
            f.flagship_project = None
        else:
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                return 'flagship_project must be an integer'
            p = Project.objects.filter(pk=pid, company=f.company).first()
            if p is None:
                return 'flagship_project must be one of the company\'s projects'
            f.flagship_project = p
    return None


def _invalidate():
    cache.delete(CACHE_KEY)
    cache.delete('core_shack:archive')


@api_view(['GET', 'POST'])
@permission_classes([IsSuperUser])
def admin_core_shack(request):
    if request.method == 'POST':
        f = CoreShackFeature(created_by=request.user)
        err = _apply(f, request.data, creating=True)
        if err:
            return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
        f.save()
        _invalidate()
        return Response(_row(f), status=status.HTTP_201_CREATED)
    qs = CoreShackFeature.objects.select_related('company').order_by('-start_date', '-id')[:200]
    return Response({
        'results': [_row(f) for f in qs],
        'stat_choices': [{'key': k, 'label': v} for k, v in STAT_CHOICES],
        'paid_by_choices': [{'key': k, 'label': v} for k, v in CoreShackFeature.PAID_BY],
        'limits': {'headline': HEADLINE_MAX, 'pitch': PITCH_MAX, 'cta_label': CTA_LABEL_MAX,
                   'filings_note': FILINGS_NOTE_MAX},
    })


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsSuperUser])
def admin_core_shack_detail(request, feature_id):
    f = CoreShackFeature.objects.select_related('company').filter(pk=feature_id).first()
    if f is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    if request.method == 'DELETE':
        f.delete()
        _invalidate()
        return Response(status=status.HTTP_204_NO_CONTENT)
    if request.method == 'PATCH':
        err = _apply(f, request.data, creating=False)
        if err:
            return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
        f.save()
        _invalidate()
    return Response(_row(f))


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_core_shack_preview(request, feature_id):
    """The card as the homepage would render it, for any feature."""
    f = (CoreShackFeature.objects.select_related('company', 'flagship_project')
         .filter(pk=feature_id).first())
    if f is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(build_card(f))


IMAGE_TYPES = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp'}
IMAGE_MAX_BYTES = 2 * 1024 * 1024


@api_view(['POST'])
@permission_classes([IsSuperUser])
def admin_core_shack_image(request, feature_id):
    """Multipart {file}: the project photo. JPEG/PNG/WebP, 2 MB."""
    f = CoreShackFeature.objects.filter(pk=feature_id).first()
    if f is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    upload = request.FILES.get('file')
    if upload is None:
        return Response({'error': 'file is required'}, status=status.HTTP_400_BAD_REQUEST)
    ext = IMAGE_TYPES.get(upload.content_type)
    if not ext:
        return Response({'error': 'JPEG, PNG or WebP only'}, status=status.HTTP_400_BAD_REQUEST)
    if upload.size > IMAGE_MAX_BYTES:
        return Response({'error': 'Image must be 2 MB or smaller'}, status=status.HTTP_400_BAD_REQUEST)
    head = upload.read(12)
    upload.seek(0)
    if not (head.startswith(b'\xff\xd8') or head.startswith(b'\x89PNG') or head[:4] == b'RIFF'):
        return Response({'error': 'That file is not an image'}, status=status.HTTP_400_BAD_REQUEST)
    path = default_storage.save(f"core_shack/{f.id}/{uuid.uuid4().hex}{ext}", upload)
    f.image_url = f"{settings.SITE_URL.rstrip('/')}/{settings.MEDIA_URL.strip('/')}/{path}"
    f.save(update_fields=['image_url', 'updated_at'])
    _invalidate()
    return Response({'image_url': f.image_url})


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_core_shack_projects(request, company_id):
    """The company's projects, for the flagship override picker."""
    rows = Project.objects.filter(company_id=company_id).order_by('-is_flagship', 'name').values(
        'id', 'name', 'project_stage', 'primary_commodity', 'is_flagship')[:50]
    return Response({'results': list(rows)})


@api_view(['GET'])
@permission_classes([IsSuperUser])
def admin_core_shack_plan(request, company_id):
    """The annual company plan's Core Shack weeks for the company this plan
    year (core/advertising.py plan_weeks). ?feature=<id> leaves that
    feature out of the count, for the form editing it."""
    from ..advertising import plan_weeks

    company = Company.objects.filter(pk=company_id).first()
    if company is None:
        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
    try:
        exclude = int(request.query_params.get('feature') or 0) or None
    except ValueError:
        exclude = None
    return Response(plan_weeks(company, exclude_feature_id=exclude))
