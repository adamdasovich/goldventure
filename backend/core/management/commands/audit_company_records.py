"""
Audit the company records the price and insider feeds depend on.

    python manage.py audit_company_records                  # report only
    python manage.py audit_company_records --days 5         # stale threshold, trading days

Report sections:

  stale       active listed companies with no close for N trading days. That
              is the one symptom shared by an acquisition, a rename or ticker
              change, a consolidation the price check rejects and a delisting:
              26 of 376 on 2026-09-28, among them G2 Goldfields (arrangement
              closed ~07-29, frozen at 9.68 since 08-06), Dolly Varden (merged,
              frozen since 04-06), Urano (renamed Manhattan Uranium) and
              CopperEx (10:1, every new quote rejected). Each row carries the
              reason the nightly fetch recorded, if any, and the newest release
              whose title reads like an identity event.
  renames     releases of the last year announcing a name change, for
              companies whose record has no former name (RPX Gold, Axo
              Metals, 55 North Gold, Transpacific and Manhattan Uranium were
              all still under their old names).
  duplicates  active companies sharing a ticker or a normalised name (Omega
              Pacific: rows 194 and 216).
  exchange    companies the insider feed matched only under the other
              exchange's symbol form, so the stored exchange is likely wrong
              (Omega Pacific, Roxmore).

Changes are named one company at a time and need --apply:

    --deactivate ID [ID ...]      is_active=False: hides the company site-wide
    --rename ID "New Name"        via save(), which files the old name in
                                  former_names and re-derives the slug
    --add-former-name ID "Name"   a former name the record lacks
    --set-ticker ID TICKER
    --set-exchange ID EXCHANGE

--apply writes backend/data_backups/audit_company_records-<timestamp>.json
with every field it will change, before changing it. Duplicates are only
reported: merging companies moves financings and news, which is
repair_financing_records' job. Price history is split-adjusted by
adjust_price_history. The rest of a rename (description text, Chroma profile,
price rows after the new-ticker day) follows the rename checklist.
"""
import json
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.models import Company, InsiderCoverageState, NewsRelease

# Titles that announce a change to the company's own identity or listing.
IDENTITY_RE = re.compile(
    r"\b(?:name change|change (?:of|its) (?:corporate )?name|changes? (?:its )?(?:corporate )?name|"
    r"to be renamed|renamed|new (?:corporate )?name|new (?:trading )?symbol|(?:ticker|symbol) change|"
    r"share consolidation|consolidat(?:e|es|ion of) (?:its )?(?:common )?shares|"
    r"compl\w* (?:of )?(?:the |its )?(?:plan of )?(?:acquisition|arrangement|merger|business combination|amalgamation)|"
    r"closing of (?:the |its )?(?:plan of )?(?:arrangement|acquisition|merger)|"
    r"delist\w*|de-list\w*|cease trade)\b",
    re.IGNORECASE,
)
NAME_CHANGE_RE = re.compile(
    r"\b(?:name change|change (?:of|its) (?:corporate )?name|changes? (?:its )?(?:corporate )?name|"
    r"to be renamed|renamed|new (?:corporate )?name)\b",
    re.IGNORECASE,
)
_SUFFIX_RE = re.compile(r"\b(?:inc|incorporated|corp|corporation|ltd|limited|co|company|plc)\b\.?", re.I)


def normalise_name(name: str) -> str:
    name = _SUFFIX_RE.sub(' ', (name or '').lower())
    return ' '.join(re.sub(r'[^a-z0-9 ]+', ' ', name).split())


def write_backup(payload) -> Path:
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'audit_company_records-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(payload, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    return path


def find_rename_candidates(days: int = 365, today=None) -> list:
    today = today or timezone.localdate()
    since = today - timedelta(days=days)
    seen = set()
    out = []
    qs = (NewsRelease.objects
          .filter(release_date__gte=since, company__is_deleted=False, company__is_active=True)
          .select_related('company')
          .order_by('-release_date'))
    for r in qs.iterator():
        if r.company_id in seen or not NAME_CHANGE_RE.search(r.title or ''):
            continue
        seen.add(r.company_id)
        if r.company.former_names.strip():
            continue
        out.append({
            'company_id': r.company_id, 'name': r.company.name, 'ticker': r.company.ticker_symbol,
            'release_date': r.release_date.isoformat(), 'title': r.title, 'url': r.url,
        })
    return out


def find_duplicates() -> list:
    by_ticker, by_name = defaultdict(list), defaultdict(list)
    for c in Company.objects.filter(is_deleted=False, is_active=True).only(
            'id', 'name', 'ticker_symbol', 'exchange'):
        if c.ticker_symbol:
            by_ticker[c.ticker_symbol.strip().upper()].append(c)
        key = normalise_name(c.name)
        if key:
            by_name[key].append(c)
    groups, seen = [], set()
    for kind, index in (('ticker', by_ticker), ('name', by_name)):
        for key, rows in index.items():
            ids = tuple(sorted(c.id for c in rows))
            if len(rows) < 2 or ids in seen:
                continue
            seen.add(ids)
            groups.append({'match': kind, 'key': key, 'companies': [
                {'id': c.id, 'name': c.name, 'ticker': c.ticker_symbol, 'exchange': c.exchange}
                for c in sorted(rows, key=lambda c: c.id)]})
    return groups


def find_exchange_mismatches() -> list:
    out = []
    qs = (InsiderCoverageState.objects
          .filter(company__is_deleted=False, company__is_active=True, symbol_override='')
          .exclude(tmx_symbol='')
          .select_related('company'))
    for st in qs:
        c = st.company
        cse_form = st.tmx_symbol.upper().endswith(':CNX')
        if c.exchange == 'cse' and not cse_form:
            out.append({'company_id': c.id, 'name': c.name, 'exchange': c.exchange,
                        'tmx_symbol': st.tmx_symbol, 'suggests': 'tsx or tsxv'})
        elif c.exchange in ('tsx', 'tsxv') and cse_form:
            out.append({'company_id': c.id, 'name': c.name, 'exchange': c.exchange,
                        'tmx_symbol': st.tmx_symbol, 'suggests': 'cse'})
    return out


class Command(BaseCommand):
    help = "Report stale, renamed, duplicated and mis-listed companies; apply named fixes with --apply."

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=3,
                            help='Trading days without a close before a company counts as stale (default 3)')
        parser.add_argument('--rename-days', type=int, default=365,
                            help='How far back to look for name-change releases (default 365)')
        parser.add_argument('--deactivate', type=int, nargs='+', default=[], metavar='ID')
        parser.add_argument('--rename', nargs=2, action='append', default=[], metavar=('ID', 'NAME'))
        parser.add_argument('--add-former-name', nargs=2, action='append', default=[],
                            metavar=('ID', 'NAME'))
        parser.add_argument('--set-ticker', nargs=2, action='append', default=[], metavar=('ID', 'TICKER'))
        parser.add_argument('--set-exchange', nargs=2, action='append', default=[],
                            metavar=('ID', 'EXCHANGE'))
        parser.add_argument('--apply', action='store_true',
                            help='Write the named changes, after a JSON backup. Default is a dry run.')
        parser.add_argument('--no-report', action='store_true', help='Skip the report sections')

    # ------------------------------------------------------------------ report

    def _report(self, opts):
        from mcp_servers.stock_price_scraper import find_stale_prices

        w = self.stdout.write
        stale = find_stale_prices(trading_days=opts['days'])
        w(self.style.MIGRATE_HEADING(f"Stale prices: {len(stale)} active listed companies with no close "
                                     f"for {opts['days']}+ trading days"))
        since = timezone.localdate() - timedelta(days=365)
        coverage = {s.company_id: s for s in InsiderCoverageState.objects.filter(
            company_id__in=[r['company_id'] for r in stale])}
        for r in stale:
            seen = (f"last close {r['last_close']:g} on {r['last_date']} ({r['trading_days']} trading days)"
                    if r['last_date'] else 'no close ever stored')
            w(f"  #{r['company_id']} {r['name']} ({(r['exchange'] or '').upper()}:{r['ticker']}): {seen}")
            if r['problem']:
                p = r['problem']
                w(f"      fetch: {p['detail']} ({p['days']} day(s) since {p['first_seen']})")
            hint = next((n for n in NewsRelease.objects
                         .filter(company_id=r['company_id'], release_date__gte=since)
                         .order_by('-release_date').only('title', 'release_date')
                         if IDENTITY_RE.search(n.title or '')), None)
            if hint:
                w(f"      release {hint.release_date}: {hint.title[:140]}")
            st = coverage.get(r['company_id'])
            if st:
                w(f"      insiders: {st.status}, {st.last_result[:100]}")

        renames = find_rename_candidates(opts['rename_days'])
        w('')
        w(self.style.MIGRATE_HEADING(f"Name-change releases with no former name on the record: {len(renames)}"))
        for r in renames:
            w(f"  #{r['company_id']} {r['name']} ({r['ticker'] or 'no ticker'}): "
              f"{r['release_date']} {r['title'][:140]}")

        dups = find_duplicates()
        w('')
        w(self.style.MIGRATE_HEADING(f"Possible duplicate companies: {len(dups)}"))
        for g in dups:
            rows = '; '.join(f"#{c['id']} {c['name']} ({c['exchange']}:{c['ticker']})" for c in g['companies'])
            w(f"  same {g['match']} '{g['key']}': {rows}")

        mism = find_exchange_mismatches()
        w('')
        w(self.style.MIGRATE_HEADING(f"Exchange disagrees with the insider feed's match: {len(mism)}"))
        for m in mism:
            w(f"  #{m['company_id']} {m['name']}: stored {m['exchange']}, TMX matched "
              f"{m['tmx_symbol']} (suggests {m['suggests']})")
        w('')

    # ----------------------------------------------------------------- changes

    def _planned_changes(self, opts):
        """[(company, field, new_value)] from the command line, validated."""
        exchanges = {code for code, _ in Company.EXCHANGE_CHOICES}
        plan = []

        def company(raw):
            try:
                return Company.objects.get(id=int(raw))
            except (ValueError, Company.DoesNotExist):
                raise CommandError(f'No company with id {raw!r}')

        for cid in opts['deactivate']:
            plan.append((company(cid), 'is_active', False))
        for cid, name in opts['rename']:
            if not name.strip():
                raise CommandError('--rename needs a non-empty name')
            plan.append((company(cid), 'name', name.strip()))
        for cid, name in opts['add_former_name']:
            plan.append((company(cid), 'former_names', name.strip()))
        for cid, ticker in opts['set_ticker']:
            if len(ticker.strip()) > 10:
                raise CommandError(f'Ticker {ticker!r} is longer than 10 characters')
            plan.append((company(cid), 'ticker_symbol', ticker.strip().upper()))
        for cid, exchange in opts['set_exchange']:
            if exchange not in exchanges:
                raise CommandError(f'Unknown exchange {exchange!r}; one of {sorted(exchanges)}')
            plan.append((company(cid), 'exchange', exchange))
        return plan

    def _apply(self, plan, apply):
        w = self.stdout.write
        backup = []
        for c, field, value in plan:
            old = getattr(c, field)
            shown = f"append {value!r}" if field == 'former_names' else f"{old!r} -> {value!r}"
            w(f"  #{c.id} {c.name}: {field} {shown}")
            backup.append({'company_id': c.id, 'field': field, 'old': old, 'new': value,
                           'former_names': c.former_names, 'slug': c.slug})
        if not apply:
            w(f"{len(plan)} change(s) would be made. Re-run with --apply to write.")
            return
        path = write_backup(backup)
        w(f"Backup: {path}")
        with transaction.atomic():
            for c, field, value in plan:
                c.refresh_from_db()
                if field == 'name':
                    c.name = value
                    c.save()   # files the old name in former_names, re-derives the slug
                elif field == 'former_names':
                    if c.add_former_name(value):
                        c.save(update_fields=['former_names', 'updated_at'])
                else:
                    setattr(c, field, value)
                    c.save(update_fields=[field, 'updated_at'])
        w(self.style.SUCCESS(f"{len(plan)} change(s) written."))

    def handle(self, *args, **opts):
        if not opts['no_report']:
            self._report(opts)
        plan = self._planned_changes(opts)
        if plan:
            self.stdout.write(self.style.MIGRATE_HEADING('Changes'))
            self._apply(plan, opts['apply'])
        elif opts['apply']:
            self.stdout.write('Nothing named to change: --apply only writes the --deactivate/--rename/'
                              '--add-former-name/--set-ticker/--set-exchange changes given.')
