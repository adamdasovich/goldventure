"""
Wire releases not on file: a weekly read-only report to the editor.

Some companies put a release on a newswire and never on their own site, so
the news crawl (company sites only) never stores it. Measured on 2026-12-02
over 90 days: 27 releases at 18 companies were on a wire and on no company
page, among them Axo's C$63.25M bought deal and Silver Tiger's C$100M
closing; the owner chose a weekly list over a wire source (W3 of
claude.ai/artifact/2c3HXc5D2MSiHqbrDpv3V6). Nothing here is stored or shown
to readers: it is a list for a person to act on.

Source: TMX Money's GraphQL `getNewsForSymbol` (the endpoint and headers of
mcp_servers/tmx_insider_client.py), which lists a symbol's headlines from
every wire through QuoteMedia. Its terms are non-commercial; the insider
feed relies on the same service by the owner's choice of 2026-09-24.

For each active TSX / TSX-V / CSE company, the headlines of the window
(`days` ending `lag` days ago: the crawl stores a release a day or two after
it is out) are:
  - set apart as media pieces (interviews, market features);
  - matched against the company's stored releases (headline words, within
    5 days): on file;
  - set aside by `noise_reason` (halt and resumption notices, conferences,
    paid features, law-firm notices, holders' early-warning reports,
    exchange items, research coverage, wire corrections);
  - set aside when the headline does not name the company. TMX returns
    other issuers' news for some symbols (AAR Corp's for Clean Air Metals,
    AIR; Terex's for Targa, TEX) and tags sector features with symbols; a
    company's own release that does not name it is lost here, which the
    report counts.
What is left is listed, financing headlines first, the same headline on two
wires once.

Entry points: `run()` builds the report, `render()` the mail,
`send()` mails it to the report recipients (socrates_quality.report_recipients).
`manage.py wire_watch` is the dry run; the beat task sends it Monday 6:30 AM ET.
"""

from __future__ import annotations

import html
import logging
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

DAYS = 7
LAG_DAYS = 2
MATCH_DAYS = 5
REQUEST_GAP_S = 1.2
SITE = 'https://juniorminingintelligence.com'

QUERY = ('query getNewsForSymbol($symbol: String!, $page: Int!, $limit: Int!, $locale: String!) '
         '{ news: getNewsForSymbol(symbol: $symbol, page: $page, limit: $limit, locale: $locale) '
         '{ headline datetime source newsid } }')

MEDIA_RE = re.compile(r'ellis martin|interview|podcast|webinar|video|stockhouse|\bcrux\b|reports? on|discusses|'
                      r'sits down|talks with|market (?:update|wrap)|in the news', re.I)
FINANCING_RE = re.compile(r'placement|financing|tranche|offering|bought deal|flow[- ]through|\bunits?\b|warrants?|'
                          r'debenture|credit facility|\bloan\b|royalty|closes|closing', re.I)

NOISE = [
    ('halt or resumption notice', r'trading halt|trade resumption|trading resum|halt(?:ed)? - |resumption - |'
                                  r'investment regulatory organization|\bciro\b|\biiroc\b'),
    ('conference or presentation', r'conference|to present|presenting|to participate|participat|to attend|'
                                   r'attending|showcase|summit|forum|symposium|webcast|virtual investor|'
                                   r'investor day|presentations? now available|agenda announced|'
                                   r'schedule announced|roadshow|mining show|\bpdac\b|\bexpo\b|keynote|fireside'),
    ('paid feature', r'ceo\.ca|inside the boardroom|\bbtv\b|market one|marketone|baystreet|investorideas|'
                     r'sponsored|spotlight|featured on|proactive|stocks? to watch|\btop \d+\b|is heating up|'
                     r'gains strategic importance|networknews|audio press release'),
    ('law-firm notice', r'class action|shareholder alert|investor alert|lawsuit|rosen law|pomerantz|'
                        r'levi & korsinsky|investigation notice|investigation on behalf|securities fraud'),
    ("holder's early-warning report", r'changes to (?:his|her|its|their) holdings|early warning|'
                                      r'acquires shares of|acquisition of common shares of|passive dilution'),
    ('exchange or research item', r'opens the market|closes the market|view from the c-suite|'
                                  r'upcoming meeting dates|(?:updates|initiates) coverage|'
                                  r'c o r r e c t i o n'),
]
NOISE = [(name, re.compile(p, re.I)) for name, p in NOISE]

STOP = {'the', 'a', 'an', 'of', 'and', 'to', 'in', 'on', 'at', 'for', 'its', 'with', 'from', 'by', 'inc', 'corp',
        'ltd', 'limited', 'corporation', 'announces', 'announce', 'reports', 'provides', 'update', 'is', 'as'}
NAME_STOP = {'the', 'inc', 'corp', 'corporation', 'ltd', 'limited', 'resources', 'mining', 'mines', 'metals',
             'minerals', 'exploration', 'gold', 'silver', 'copper', 'co', 'company', 'group', 'and', 'plc'}


def words(text: str) -> set:
    text = html.unescape(text or '').lower()
    return {w for w in re.findall(r'[a-z0-9]+', text) if w not in STOP and len(w) > 1}


def same_release(a: str, b: str) -> bool:
    """The measure's test: half the words of both, or four shared words that are
    80% of the shorter headline."""
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    shared = len(wa & wb)
    return shared / len(wa | wb) >= 0.5 or (shared >= 4 and shared / min(len(wa), len(wb)) >= 0.8)


def near_release(a: str, b: str) -> bool:
    """Looser, for a stored release a few days away: 60% of the shorter headline's
    words, at least three."""
    wa, wb = words(a), words(b)
    if len(wa) < 3 or len(wb) < 3:
        return False
    shared = len(wa & wb)
    return shared >= 3 and shared / min(len(wa), len(wb)) >= 0.6


def on_file(headline: str, when: date, stored: Iterable) -> bool:
    """stored: (title, release_date) pairs of the company's releases. Only a release
    within MATCH_DAYS counts: headlines recur ("Filing of Final Short Form
    Prospectus" for two of Silver Tiger's deals, Orosur's monthly "Total Voting
    Rights"), so a match at any date would hide a new one."""
    for title, day in stored:
        if day and abs((day - when).days) <= MATCH_DAYS and (same_release(headline, title)
                                                              or near_release(headline, title)):
            return True
    return False


def _name_core(company_name: str) -> str:
    core = re.sub(r'[\s,]+(corp(?:oration)?|inc|ltd|limited)\.?$', '', (company_name or '').strip(), flags=re.I)
    return re.sub(r'[\s,]+(minerals|metals|resources|mining|exploration)$', '', core, flags=re.I)


def noise_reason(headline: str, company_name: str) -> Optional[str]:
    """The class a headline is set aside under, judged with the company's own name
    taken out ('Sun Summit' is no summit), or None."""
    core = _name_core(company_name)
    text = re.sub(re.escape(core), ' ', headline or '', flags=re.I) if core else (headline or '')
    financing = bool(FINANCING_RE.search(text))
    for name, rx in NOISE:
        # "...Private Placement with Participation of Eric Sprott" is a financing, not a conference.
        if name == 'conference or presentation' and financing:
            continue
        if rx.search(text):
            return name
    return None


def names_company(headline: str, company_name: str, symbol: str = '') -> bool:
    """The headline names the company: the first distinctive word of its name, its
    first two words, or a ticker of three letters or more."""
    h = html.unescape(headline or '').lower()
    tokens = re.findall(r"[a-z0-9][a-z0-9'\-]*", (company_name or '').lower())
    keys = {' '.join(tokens[:2])}
    core = [t for t in tokens if t not in NAME_STOP]
    if core:
        keys.add(core[0])
    if any(len(k) >= 3 and re.search(r'\b' + re.escape(k) + r'\b', h) for k in keys):
        return True
    sym = (symbol or '').split(':')[0].lower()
    return len(sym) >= 3 and re.search(r'\b' + re.escape(sym) + r'\b', h) is not None


def classify(item: dict, company_name: str, symbol: str, stored, second_opinion=None) -> str:
    """'media', 'on_file', a noise class, 'unnamed', or 'listed'.

    `second_opinion(item, company_name, symbol) -> bool` (the weekly run
    passes jev_reads_as_release) is asked only of a headline the media
    pattern took on its words alone (not its source) that names the
    company: Epic Gold's "Announces SEDAR+ Filing of Mineral Resource
    Technical Report on the Hawkins" and "Resouro reports on advancements at
    Tiros" were set aside as media ("reports? on") in the four weeks to
    2026-12-04."""
    head, source = item.get('headline') or '', item.get('source') or ''
    if MEDIA_RE.search(head) or MEDIA_RE.search(source):
        if not (second_opinion and not MEDIA_RE.search(source) and names_company(head, company_name, symbol)
                and second_opinion(item, company_name, symbol)):
            return 'media'
    if on_file(head, item['date'], stored):
        return 'on_file'
    reason = noise_reason(head, company_name)
    if reason:
        return reason
    if not names_company(head, company_name, symbol):
        return 'unnamed'
    return 'listed'


# Jev's reading of a wire headline (2026-12-08). Replayed over the 676
# headlines of four weeks: on the regex's noise classes it agreed (halts
# 21 of 21, conferences 33 of 35); of the 27 headlines that do not name the
# company it called 11 the company's own, most of them media pieces ("A New
# Zealand Gold Mine That Closed in 2016 Has a New Underground Resource" under
# four companies), so it is not asked about those; of the 8 the media pattern
# set aside it called 2 the company's release, both right. It is asked only
# there (classify's second_opinion), at JEV['WIRE_RELEASE_MIN'].
WIRE_KINDS = {
    'company_release': "An announcement issued by `company` about its own business: results, drilling, a "
                       "financing, a deal, a filing, a meeting's outcome, a management change, a corporate update.",
    'other_issuer': 'News issued by or about another company in which `company` takes no part.',
    'media_or_interview': 'An article, interview, podcast, video or commentary about `company` or its sector, '
                          'not issued by it.',
    'halt_or_regulator_notice': "A regulator's or exchange's trading halt, resumption or cease trade notice.",
    'conference_or_event': 'A notice that the company will present at, attend or host a conference, webinar or event.',
    'paid_promotion': 'A paid or sponsored feature, a stock promotion, or an advertorial.',
    'law_firm_notice': "A law firm's class action, investigation or shareholder alert.",
    'holder_report': "A shareholder's early warning report or a filing about another holder's position.",
    'research_or_exchange': "An analyst's coverage note or an exchange item (market open ceremony, listing notice).",
}


def jev_reads_as_release(item: dict, company_name: str, symbol: str) -> bool:
    """Whether Jev reads a wire headline as the company's own release at the
    gate. False with no answer. Never raises."""
    from django.conf import settings
    try:
        from core import jev
        if not jev.is_enabled():
            return False
        from typesafe_sdk import Choice
        r = jev.ask({'company': company_name, 'symbol': symbol, 'headline': item.get('headline') or '',
                     'source': item.get('source') or ''},
                    {'wire_kind': Choice(instructions='What is `headline`, a news item listed on a newswire under '
                                                      "`company`'s trading symbol `symbol`?",
                                         criteria=dict(WIRE_KINDS))}, purpose='wire_watch')
        if r is None:
            return False
        a = r.answers['wire_kind']
        cut = float(getattr(settings, 'JEV', {}).get('WIRE_RELEASE_MIN', 0.95))
        return str(a.choice) == 'company_release' and float(a.confidence) >= cut
    except Exception:  # noqa: BLE001
        return False


RETRANSMISSION_RE = re.compile(r'^\s*retransmission\s*:\s*', re.I)


def is_repeat(item: dict, seen: List[dict]) -> bool:
    """The same release on a second wire: the same headline within a day, or a
    "RETRANSMISSION:" of it within five. A headline that recurs on other days
    (Orosur's "Director Purchase of Shares") is a new release each time."""
    key = words(RETRANSMISSION_RE.sub('', item['headline']))
    retrans = bool(RETRANSMISSION_RE.match(item['headline']))
    for other in seen:
        gap = abs((other['date'] - item['date']).days)
        other_retrans = bool(RETRANSMISSION_RE.match(other['headline']))
        if key == words(RETRANSMISSION_RE.sub('', other['headline'])) and \
                gap <= (5 if (retrans or other_retrans) else 1):
            return True
    return False


def window(today: date, days: int = DAYS, lag: int = LAG_DAYS):
    end = today - timedelta(days=lag)
    return end - timedelta(days=days - 1), end


def fetch_headlines(symbol: str, session=None) -> Optional[List[dict]]:
    """The 50 newest TMX headlines for a symbol: [{date, source, headline, newsid}],
    [] when TMX has none, None on a transport error."""
    import requests

    from mcp_servers.tmx_insider_client import GRAPHQL_URL, _HEADERS
    http = session or requests
    try:
        r = http.post(GRAPHQL_URL, json={'operationName': 'getNewsForSymbol', 'query': QUERY,
                                         'variables': {'symbol': symbol, 'page': 1, 'limit': 50, 'locale': 'en'}},
                      headers=_HEADERS, timeout=30)
        if r.status_code != 200:
            return None
        items = (r.json().get('data') or {}).get('news') or []
    except Exception as exc:  # noqa: BLE001 - one company's failure is counted, not raised
        logger.info('[WIRE WATCH] %s: %s', symbol, exc)
        return None
    out = []
    for it in items:
        try:
            day = datetime.fromisoformat(it['datetime']).date()
        except (KeyError, TypeError, ValueError):
            continue
        out.append({'date': day, 'source': (it.get('source') or '').replace(' via QuoteMedia', ''),
                    'headline': html.unescape(it.get('headline') or '').strip(), 'newsid': it.get('newsid')})
    return out


def run(days: int = DAYS, lag: int = LAG_DAYS, company_ids: Optional[Iterable[int]] = None,
        today: Optional[date] = None, gap: float = REQUEST_GAP_S, report=None) -> Dict:
    """Build the report. Reads TMX and the database; writes nothing."""
    import requests

    from core.models import Company, NewsRelease
    from core.tasks_share_counts import tmx_symbols_for
    from core.trading_calendar import today_et

    start, end = window(today or today_et(), days, lag)
    qs = Company.objects.filter(is_active=True, is_deleted=False, exchange__in=['tsx', 'tsxv', 'cse'])
    if company_ids:
        qs = qs.filter(id__in=list(company_ids))
    stats, classes = Counter(), Counter()
    rows = []
    session = requests.Session()
    for company in qs.order_by('id'):
        news, used = None, ''
        for symbol in tmx_symbols_for(company):
            time.sleep(gap)
            got = fetch_headlines(symbol, session=session)
            if got:
                news, used = got, symbol
                break
            if got is None:
                stats['tmx errors'] += 1
        if news is None:
            stats['companies with no TMX news'] += 1
            continue
        stats['companies read'] += 1
        stored = list(NewsRelease.objects.filter(company=company,
                                                 release_date__gte=start - timedelta(days=MATCH_DAYS))
                      .values_list('title', 'release_date'))
        seen = []
        for item in news:
            if not (start <= item['date'] <= end):
                continue
            if is_repeat(item, seen):
                stats['same headline on another wire'] += 1
                continue
            seen.append(item)
            cls = classify(item, company.name, used, stored, second_opinion=jev_reads_as_release)
            classes[cls] += 1
            if cls == 'listed':
                rows.append({'company_id': company.id, 'company': company.name, 'symbol': used,
                             'date': item['date'], 'source': item['source'], 'headline': item['headline'],
                             'financing': bool(FINANCING_RE.search(item['headline'])), 'newsid': item['newsid']})
        if report and stats['companies read'] % 50 == 0:
            report(f"{stats['companies read']} companies read")
    rows.sort(key=lambda r: (not r['financing'], r['company'].lower(), r['date']))
    return {'start': start, 'end': end, 'stats': dict(stats), 'classes': dict(classes), 'rows': rows}


def render(result: Dict):
    """(subject, text, html) of the mail."""
    rows = result['rows']
    fin = [r for r in rows if r['financing']]
    span = f"{result['start']:%b %d} to {result['end']:%b %d, %Y}"
    subject = (f"Wire releases not on file, {span}: {len(rows)} at {len({r['company_id'] for r in rows})} "
               f"companies ({len(fin)} financing)")
    c = result['classes']
    set_aside = {k: v for k, v in c.items() if k not in ('listed', 'on_file')}
    lines = [subject, '',
             f"TMX Money's headlines for {result['stats'].get('companies read', 0)} TSX / TSX-V / CSE companies, "
             f"{span}: {sum(c.values())} headlines, {c.get('on_file', 0)} on file, {c.get('listed', 0)} listed here.",
             'Set aside: ' + ('; '.join(f'{k} {v}' for k, v in sorted(set_aside.items(), key=lambda kv: -kv[1]))
                              or 'none') + '.',
             "A release listed here is on a wire and not in the release table: on the company's site and missed "
             "by the crawl (a crawler fix), or on no company page at all (record it by hand if it matters).", '']
    for title, group in (('Financings', fin), ('Other releases', [r for r in rows if not r['financing']])):
        if not group:
            continue
        lines.append(f'{title} ({len(group)})')
        for r in group:
            lines.append(f"  {r['date']:%b %d}  {r['company']} ({r['company_id']}, {r['symbol']})  "
                         f"[{r['source']}]  {r['headline']}")
        lines.append('')
    if not rows:
        lines.append('Nothing to list this week.')
    text = '\n'.join(lines)

    e = html.escape
    parts = [f'<p style="font:14px/1.5 sans-serif">{e(lines[2])}<br>{e(lines[3])}<br>{e(lines[4])}</p>']
    for title, group in (('Financings', fin), ('Other releases', [r for r in rows if not r['financing']])):
        if not group:
            continue
        parts.append(f'<h3 style="font:600 15px sans-serif">{e(title)} ({len(group)})</h3>'
                     '<table style="border-collapse:collapse;font:13px/1.4 sans-serif">')
        for r in group:
            parts.append(
                f'<tr><td style="padding:3px 10px 3px 0;white-space:nowrap">{r["date"]:%b %d}</td>'
                f'<td style="padding:3px 10px 3px 0"><a href="{SITE}/companies/{r["company_id"]}">'
                f'{e(r["company"])}</a></td>'
                f'<td style="padding:3px 10px 3px 0;color:#666;white-space:nowrap">{e(r["source"])}</td>'
                f'<td style="padding:3px 0">{e(r["headline"])}</td></tr>')
        parts.append('</table>')
    if not rows:
        parts.append('<p style="font:14px sans-serif">Nothing to list this week.</p>')
    return subject, text, '\n'.join(parts)


def send(result: Dict) -> int:
    """Mail the report to the report recipients; the number of copies delivered."""
    from core.notifications import _deliver
    from core.socrates_quality import report_recipients

    subject, text, body = render(result)
    delivered = 0
    for email in report_recipients():
        try:
            _deliver(subject, text, body, email)
            delivered += 1
        except Exception:  # noqa: BLE001
            logger.exception('[WIRE WATCH] could not mail %s', email)
    return delivered
