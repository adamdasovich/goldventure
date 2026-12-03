"""An RNS list drawn by irtools' news widget (2026-12-02, Orosur Mining).

Orosur (TSX-V and AIM) publishes its releases as RNS announcements. Its
"Regulatory News & Alerts" page carries them in an iframe,

    <iframe src="https://irtools.co.uk/tools/news/<uuid>?version=<uuid>">

whose script asks, once loaded, for the whole list as JSON:

    https://irtools.co.uk/tools/rns/<uuid>
    [{"timestamp": "20 Nov 2026", "time": "07:00", "headline": "Director Purchase of shares",
      "story_id": "3f7ecb24-...", "pdf_url": "https://cdn.irtools.co.uk/pdf/3f7ecb24-....pdf"}, ...]

(566 announcements, newest first). The crawl stored Orosur's releases from a
BrighterIR list until 2026-05-13 and nothing after: the site had moved to
this widget. Each item is stored at its PDF on irtools' CDN.

RNS lists also carry the regulator's forms. As ASX's are kept out by the
owner's rule (asx_announcements.is_form: substantial holder and director's
interest notices, quotation and capital forms), so are these: holdings in
company and TR-1 notices, total voting rights, block listing returns, and
director / PDMR dealings. Results, meetings, placements, operations stay.

No Django, no network: a page in, addresses and items out.
"""
import re
from datetime import datetime
from typing import Dict, List

LIST_HOST = 'irtools.co.uk'
PDF_HOST = 'cdn.irtools.co.uk'
_WIDGET_RE = re.compile(r'https?://(?:www\.)?irtools\.co\.uk/tools/(?:news|rns)/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                        r'[0-9a-f]{4}-[0-9a-f]{12})', re.IGNORECASE)
_FORM_RE = re.compile(
    r'\bholding\(?s\)? in company\b|\btr-?1\b|notification of major holdings|\btotal voting rights\b|'
    r'\bblock ?listing\b|\bdirector(?:/pdmr)?\s+(?:purchase|dealing|shareholding|share purchase)|\bpdmr\b|'
    r'\bform 8\b|\btransaction in own shares\b', re.IGNORECASE)
_DATE_FORMATS = ('%d %b %Y', '%d %B %Y')


def list_urls(html) -> List[str]:
    """The irtools RNS lists a page embeds (the news tool's iframe), each as the
    address of its JSON list: https://irtools.co.uk/tools/rns/<uuid>. The
    alerts sign-up tool (tools/news_alerts/<uuid>) is not a list."""
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    if not html or 'irtools.co.uk' not in html.lower():
        return []
    out = []
    for uuid in _WIDGET_RE.findall(html):
        address = f'https://{LIST_HOST}/tools/rns/{uuid.lower()}'
        if address not in out:
            out.append(address)
    return out


def is_form(title: str) -> bool:
    return bool(_FORM_RE.search(title or ''))


def _day(text: str) -> str:
    text = ' '.join((text or '').split())
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return ''


def items(payload) -> List[Dict]:
    """[{'title', 'href', 'date', 'is_form'}] from the JSON list, in its order. A
    row without a date, a headline or a PDF on irtools' CDN is left out."""
    if not isinstance(payload, list):
        return []
    out = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        title = ' '.join(str(row.get('headline') or '').split())
        day = _day(str(row.get('timestamp') or ''))
        href = str(row.get('pdf_url') or '').strip()
        if not title or not day or not href.lower().startswith(f'https://{PDF_HOST}/'):
            continue
        out.append({'title': title, 'href': href, 'date': day, 'is_form': is_form(title)})
    return out
