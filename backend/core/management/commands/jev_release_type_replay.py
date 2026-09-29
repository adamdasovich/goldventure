"""
Replay release-type classification through Jev on stored releases and report
how it compares with the stored type and with the keyword classifier.

Read-only: nothing is written to the database, and there is no --apply.
Retyping history moves the weekly report's prior-4-week baselines and the
public signal-to-noise numbers, so the backfill is the owner's decision
(board item b10), not a flag on this command.

It sends exactly the call the scrape tasks make for a new release
(core/release_type_decisions.assess: headline + company name, the three
financing questions and the two release-type questions) to a stratified
sample: random releases of the last --days days plus the failure classes the
2026-09-28 survey found in the keyword classifier:

    other            stored as 'other' (41% of the 180 days to 2026-09-28)
    financing_miss   reviewer-confirmed financings not typed financing (92 of 736)
    name_collision   the issuer's name holds a keyword ("Discovery Announces ...")
    drill_plan       drill_results headlines that describe a plan or a start
    french           French headlines
    keyword_changed  stored type differs from today's keyword classifier
    grant_recap      grants, year-in-review recaps, production and quarterly results

Agreement with the stored column or the keywords is not accuracy; neither is
ground truth. The disagreement list is what to review by hand.

    manage.py jev_release_type_replay                      # 60 random + 15 per stratum
    manage.py jev_release_type_replay --random 200 --per-stratum 0
    manage.py jev_release_type_replay --ids 21555,7034,13006
    manage.py jev_release_type_replay --dry-run            # sample and cost only
    manage.py jev_release_type_replay --json /tmp/rt.json  # per-row answers for labelling
"""
import json
import random
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core import jev
from core.news_classification import classify_release_type, is_material_release_type
from core.release_type_decisions import RESULT_RELEASE_TYPES, assess, decide, thresholds

PRICE_PER_MTOK = 0.042
EST_TOKENS = 1700   # five questions over a headline, measured 2026-09-28
GATES = (0.5, 0.6, 0.7, 0.75, 0.8, 0.9)
POOL = 3000         # rows scanned per stratum before sampling

_PLAN_WORDS = r'commenc|begin|start|mobili|permit|plan|launch|initiat|underway|stak|resum'
_FRENCH_WORDS = r'\m(annonce|résultats|forage|placement privé|financement|entreprend|reçoit|débute)\M'
_GRANT_RECAP = (r'grant from|government|non-dilutive|appui financier|subvention|year[- ]in[- ]review|'
                r'transformational year|recap|review of 20|production|quarter|Q[1-4] 20')
_NAME_WORDS = r'discover|explor|capital|royalt|stream'


class Command(BaseCommand):
    help = "Replay release-type classification through Jev on stored releases (read-only)"

    def add_arguments(self, parser):
        parser.add_argument('--random', type=int, default=60,
                            help='Random releases from the last --days days (default 60)')
        parser.add_argument('--per-stratum', type=int, default=15,
                            help='Releases per known-failure stratum (default 15, 0 = none)')
        parser.add_argument('--days', type=int, default=90, help='Window for the random and date-bound strata')
        parser.add_argument('--ids', default='', help='Comma-separated NewsRelease ids instead of a sample')
        parser.add_argument('--seed', type=int, default=None, help='Sampling seed, for a repeatable sample')
        parser.add_argument('--max-calls', type=int, default=400, help='Refuse a sample larger than this')
        parser.add_argument('--dry-run', action='store_true', help='Show the sample and cost, send nothing')
        parser.add_argument('--show', type=int, default=40, help='Disagreements to print (default 40)')
        parser.add_argument('--json', default='', help='Write every row and answer to this local file')

    # ------------------------------------------------------------------ sample

    def _sample(self, opts):
        from core.models import NewsRelease

        base = (NewsRelease.objects.exclude(title='')
                .filter(company__is_deleted=False).select_related('company'))
        if opts['ids']:
            try:
                ids = [int(x) for x in opts['ids'].split(',') if x.strip()]
            except ValueError:
                raise CommandError('--ids takes comma-separated integers')
            rows = list(base.filter(id__in=ids).order_by('id'))
            return [('ids', r) for r in rows]

        rng = random.Random(opts['seed'])
        since = timezone.localtime().date() - timedelta(days=opts['days'])
        recent = base.filter(release_date__gte=since)
        n = opts['per_stratum']
        strata = [('random', recent, opts['random'], None)]
        if n:
            strata += [
                ('other', recent.filter(release_type='other'), n, None),
                ('financing_miss', base.filter(financing_flag__status='reviewed_financing')
                 .exclude(release_type='financing'), n, None),
                ('name_collision', base.filter(company__name__iregex=_NAME_WORDS), n,
                 lambda r: re.search(_NAME_WORDS, r.title, re.I)),
                ('drill_plan', base.filter(release_type='drill_results', title__iregex=_PLAN_WORDS), n, None),
                ('french', base.filter(title__iregex=_FRENCH_WORDS), n, None),
                ('keyword_changed', recent, n,
                 lambda r: classify_release_type(r.title, r.company.name) != r.release_type),
                ('grant_recap', base.filter(title__iregex=_GRANT_RECAP), n, None),
            ]
        seen, out = set(), []
        for name, qs, want, keep in strata:
            if want <= 0:
                continue
            ids = list(qs.order_by('-id').values_list('id', flat=True)[:POOL])
            rng.shuffle(ids)
            taken = 0
            for chunk_start in range(0, len(ids), 200):
                if taken >= want:
                    break
                chunk = [i for i in ids[chunk_start:chunk_start + 200] if i not in seen]
                by_id = {r.id: r for r in base.filter(id__in=chunk)}
                for i in chunk:
                    r = by_id.get(i)
                    if r is None or (keep and not keep(r)):
                        continue
                    seen.add(i)
                    out.append((name, r))
                    taken += 1
                    if taken >= want:
                        break
        return out

    # ------------------------------------------------------------------ run

    def handle(self, *args, **opts):
        sample = self._sample(opts)
        n = len(sample)
        min_conf, rr_cut = thresholds()
        self.stdout.write(f'Sample: {n} releases ' + str(dict(Counter(s for s, _ in sample))))
        self.stdout.write(f'Gate {min_conf:.2f}, reports_result threshold {rr_cut:.2f}; '
                          f'estimated cost ${n * EST_TOKENS * PRICE_PER_MTOK / 1e6:.4f}')
        if opts['dry_run']:
            for s, r in sample[:opts['show']]:
                self.stdout.write(f'  [{s}] {r.id} {r.release_type:15s} {r.title[:90]}')
            self.stdout.write('Dry run: nothing sent.')
            return
        if n > opts['max_calls']:
            raise CommandError(f'{n} calls exceeds --max-calls {opts["max_calls"]}')
        if not jev.is_enabled():
            raise CommandError('Jev is not configured (TYPESAFE_API_KEY missing or JEV_ENABLED=false)')

        rows, latencies, tokens, failed = [], [], 0, 0
        for stratum, r in sample:
            company = r.company.name if r.company_id else ''
            keywords = classify_release_type(r.title, company)
            t0 = time.monotonic()
            a = assess(r.title, company)
            latencies.append(time.monotonic() - t0)
            if a is None or not a.release_type:
                failed += 1
                if jev.breaker_open():
                    self.stderr.write('Jev circuit breaker open; stopping early.')
                    break
                continue
            tokens += a.input_tokens
            d = decide(a, keywords)
            rows.append({
                'stratum': stratum, 'id': r.id, 'company': company, 'title': r.title,
                'date': r.release_date.isoformat() if r.release_date else '',
                'stored': r.release_type, 'stored_material': r.is_material, 'keywords': keywords,
                'jev': a.release_type, 'confidence': round(a.confidence, 4),
                'reports_result': None if a.reports_result is None else round(a.reports_result, 4),
                'decided': d.release_type, 'decided_material': d.is_material, 'source': d.source,
                'p_financing': None if a.financing is None else round(a.financing.probability, 4),
                'model': a.model,
            })

        self._report(rows, failed, latencies, tokens, opts, min_conf, rr_cut)
        if opts['json']:
            with open(opts['json'], 'w', encoding='utf-8') as fh:
                json.dump(rows, fh, indent=1, ensure_ascii=False)
            self.stdout.write(f'Wrote {len(rows)} rows to {opts["json"]}')

    # ------------------------------------------------------------------ report

    def _report(self, rows, failed, latencies, tokens, opts, min_conf, rr_cut):
        w = self.stdout.write
        n = len(rows)
        w(f'\nAnswered {n}, failed {failed}. Median latency '
          f'{statistics.median(latencies) if latencies else 0:.2f}s; {tokens} input tokens '
          f'(${tokens * PRICE_PER_MTOK / 1e6:.4f}); models {dict(Counter(r["model"] for r in rows))}')
        if not n:
            return

        w('\nAgreement by stratum (agreement is not accuracy: neither column is ground truth)')
        w(f'  {"stratum":16s} {"n":>4s} {"jev=stored":>11s} {"jev=kw":>7s} {"kw=stored":>10s} '
          f'{"decided!=stored":>16s}')
        by = defaultdict(list)
        for r in rows:
            by[r['stratum']].append(r)
        for s, rs in list(by.items()) + [('ALL', rows)]:
            w(f'  {s:16s} {len(rs):4d} {sum(r["jev"] == r["stored"] for r in rs):11d} '
              f'{sum(r["jev"] == r["keywords"] for r in rs):7d} '
              f'{sum(r["keywords"] == r["stored"] for r in rs):10d} '
              f'{sum(r["decided"] != r["stored"] for r in rs):16d}')

        buckets = Counter()
        for r in rows:
            c = r['confidence']
            buckets['<0.5' if c < 0.5 else '0.5-0.7' if c < 0.7 else '0.7-0.9' if c < 0.9 else '>=0.9'] += 1
        w('\nConfidence of the release_type Choice: '
          + ', '.join(f'{k} {buckets[k]}' for k in ('<0.5', '0.5-0.7', '0.7-0.9', '>=0.9')))

        w('\nGate sweep: rows Jev would decide, and how many of those differ from the stored type')
        for g in GATES:
            decided = [r for r in rows if r['confidence'] >= g]
            w(f'  {g:.2f}{" (current)" if abs(g - min_conf) < 1e-9 else "":10s} Jev decides '
              f'{len(decided):4d}/{n}, differs from stored {sum(r["jev"] != r["stored"] for r in decided):4d}, '
              f'from keywords {sum(r["jev"] != r["keywords"] for r in decided):4d}')

        hard = [r for r in rows if r['decided'] in RESULT_RELEASE_TYPES and r['reports_result'] is not None]
        rb = Counter()
        for r in hard:
            p = r['reports_result']
            rb['<0.35' if p < 0.35 else '0.35-0.65' if p < 0.65 else '>=0.65'] += 1
        w(f'\nreports_result on {len(hard)} drill/resource/study rows: '
          + ', '.join(f'{k} {rb[k]}' for k in ('<0.35', '0.35-0.65', '>=0.65'))
          + f'; material at >= {rr_cut:.2f}: {sum(r["reports_result"] >= rr_cut for r in hard)}')

        moves = Counter((r['stored'], r['decided']) for r in rows if r['stored'] != r['decided'])
        mat_on = sum(1 for r in rows if r['decided_material'] and not r['stored_material'])
        mat_off = sum(1 for r in rows if r['stored_material'] and not r['decided_material'])
        w(f'\nWith the current settings, {sum(moves.values())} of {n} rows would change type; '
          f'is_material would turn on for {mat_on} and off for {mat_off}.')
        for (a, b), c in moves.most_common(12):
            w(f'  {a:15s} -> {b:15s} {c}')
        kw_only = sum(1 for r in rows if is_material_release_type(r['keywords']) != r['decided_material'])
        w(f'  (is_material differs from the keyword type-only rule on {kw_only} rows)')

        dis = [r for r in rows if r['jev'] != r['keywords'] or r['decided'] != r['stored']]
        dis.sort(key=lambda r: r['confidence'])
        w(f'\nDisagreements for hand review ({len(dis)}; lowest confidence first, showing {min(len(dis), opts["show"])}):')
        for r in dis[:opts['show']]:
            rr = '  -  ' if r['reports_result'] is None else f'{r["reports_result"]:.2f}'
            w(f'  [{r["id"]}] {r["stratum"]:15s} stored={r["stored"]:15s} kw={r["keywords"]:15s} '
              f'jev={r["jev"]:15s} {r["confidence"]:.2f} rr={rr} -> {r["decided"]}'
              f'{"*" if r["decided_material"] else ""}')
            w(f'      {r["company"][:30]} | {r["title"][:120]}')
        w('\nRead-only: nothing was written. A historical backfill is the owner\'s decision (board item b10).')
