"""
Replay the report hunter's Jev pick over technical-report flags whose stored
shortlist the regex gates blocked, and print what it would queue. Read-only:
nothing is saved, no job is created, nothing is queued, ever.

    manage.py jev_report_pick_replay                    # dismissed / exhausted / not_found flags
    manage.py jev_report_pick_replay --include-found    # plus pending flags the nightly hunt
                                                        # will re-run with Jev live
    manage.py jev_report_pick_replay --flag-ids 197 116 # these flags, any status
    manage.py jev_report_pick_replay --head             # size an unsized pick with one HEAD
    manage.py jev_report_pick_replay --dry-run          # count and estimate, no Jev calls
    manage.py jev_report_pick_replay --json             # one JSON document instead of the table

Each flag's release is re-triaged and its stored candidates re-scored with
mcp_servers.report_hunter as it stands (no crawl), exactly as
report_hunt_backlog does. Where a candidate now clears the regex gates the
regex route would take it and Jev is not asked (unless --always-ask, for
calibration). Otherwise Jev picks from the shortlist and the pick is put
through core.report_decisions.decide(): the confidence threshold in
settings.JEV and the hard size, vintage, filed-release evidence,
document-kind, rejected-URL and held-for-size gates, then the existing-job
checks the hunt applies before queueing (core.report_queue.inspect_pick: a
failed or cancelled job, an older job, or for a Jev pick a job another flag
already holds). A pick whose document is already on file, under its URL or
a cache-buster variant of it, closes the flag on that job with no GPU run,
and is printed and costed so.

Sizes are the ones the last hunt stored. A pick with none is reported as
'size unconfirmed' unless --head, which sends one HEAD (SSRF-checked, the
hunt's own head_size_mb) per such pick.

Dismissed and exhausted flags are never revisited by the nightly hunt:
queueing what this lists means reopening them first (report_hunt_backlog
--apply), which is the owner's call.
"""
import json

from django.core.management.base import BaseCommand, CommandError

from core import jev, report_decisions, report_queue
from core.models import DocumentProcessingJob, NewsReportFlag, Project

PRICE_PER_MTOK = 0.042
EST_TOKENS_PER_CALL = 2300  # median of the 57 probe calls, 2026-09-28


def _candidate_input(stored):
    """A stored shortlist entry back into scorer input. A 0.0 size is unknown."""
    size = stored.get('size_mb')
    return {
        'url': stored.get('url', ''),
        'text': stored.get('text', ''),
        'source_page': stored.get('source_page', ''),
        'is_pdf': stored.get('is_pdf', '.pdf' in (stored.get('url') or '').lower()),
        'size_mb': size if size else None,
    }


class Command(BaseCommand):
    help = ("Replay the report hunter's Jev pick over flags the regex gates blocked "
            "(read-only; prints what it would queue and the GPU cost)")

    def add_arguments(self, parser):
        parser.add_argument('--flag-ids', nargs='+', type=int, default=None,
                            help='Only these NewsReportFlag ids, whatever their status')
        parser.add_argument('--include-found', action='store_true',
                            help="Also pending 'found'/'pending' flags the nightly hunt will re-run")
        parser.add_argument('--always-ask', action='store_true',
                            help='Ask Jev even where the regex route would pick (calibration)')
        parser.add_argument('--head', action='store_true',
                            help='HEAD a pick whose stored size is unknown (one request per pick)')
        parser.add_argument('--limit', type=int, default=None, help='At most this many Jev calls')
        parser.add_argument('--dry-run', action='store_true', help='Count and estimate, call nothing')
        parser.add_argument('--json', action='store_true', help='Print one JSON document')

    def handle(self, *args, **opts):
        from mcp_servers.report_hunter import (
            HUNTABLE_CATEGORIES, build_target, canonical_document_url, head_size_mb,
            pick_auto_queue_candidate, score_candidate,
        )
        from core.management.commands.report_hunt_backlog import GPU_HOURLY_USD, GPU_SECONDS_PER_REPORT

        if not opts['dry_run'] and not report_decisions.is_enabled():
            raise CommandError('Jev report pick is off (TYPESAFE_API_KEY missing, JEV_ENABLED=false '
                               'or JEV_REPORT_PICK_ENABLED=false)')

        flags = self._flags(opts)
        projects = {}
        for cid, name in Project.objects.filter(
                company_id__in={f.news_release.company_id for f in flags}
        ).values_list('company_id', 'name'):
            names = projects.setdefault(cid, [])
            if len(names) < 40:  # the hunt's own per-company cap
                names.append(name)
        rejected = {canonical_document_url(u) for u in DocumentProcessingJob.objects.filter(
            status='cancelled').values_list('url', flat=True)}
        # With JEV['REPORT_PICK_REQUIRE_APPROVAL'] on (the default since
        # 2026-09-29) the hunt holds such a pick for a superuser rather than
        # queueing it; the replay says which.
        self.awaiting = report_decisions.approval_required()
        would_queue = 'jev: would await approval' if self.awaiting else 'jev: would queue'

        rows, calls, tokens = [], 0, 0
        for flag in flags:
            target = build_target(flag, projects.get(flag.news_release.company_id, []))
            row = {
                'flag_id': flag.id, 'group': self._group(flag), 'status': flag.status,
                'hunt_status': flag.hunt_status, 'company': flag.news_release.company.name,
                'release_date': str(flag.news_release.release_date or ''),
                'title': flag.news_release.title or '', 'category': target.category,
                'report_type': target.report_type, 'project': target.project,
            }
            rows.append(row)
            if target.category not in HUNTABLE_CATEGORIES:
                row['outcome'] = 'not huntable'
                continue
            # A document a superuser rejected for this flag at approval is
            # never offered again, in any URL form, as in the hunt
            # (report_queue.approval_rejections).
            rejections = report_queue.approval_rejections(flag.candidates)
            ranked = sorted((score_candidate(_candidate_input(c), target) for c in flag.candidates or []
                             if not report_queue.is_rejected(c, rejections)),
                            key=lambda c: c['score'], reverse=True)[:report_decisions.MAX_OPTIONS]
            row['candidates'] = [{'url': c['url'], 'size_mb': c.get('size_mb'), 'score': c['score']}
                                 for c in ranked]
            regex = pick_auto_queue_candidate(ranked, rejected)
            if regex:
                row['regex_pick'] = regex['url']
            if regex and not opts['always_ask']:
                row['outcome'] = 'regex route picks it'
                row['url'] = regex['url']
                row['size_mb'] = regex.get('size_mb')
                continue
            if opts['dry_run'] or (opts['limit'] is not None and calls >= opts['limit']):
                row['outcome'] = 'not asked'
                continue
            calls += 1
            pick = report_decisions.assess(target, ranked)
            # No HEAD for a row the regex route takes anyway (--always-ask).
            decision = report_decisions.decide(
                pick, ranked, target, rejected,
                size_lookup=head_size_mb if opts['head'] and not regex else None)
            if pick is None:
                row['outcome'] = 'no answer'
                continue
            tokens += pick.input_tokens
            row.update({
                'jev_choice': pick.choice, 'jev_confidence': round(pick.confidence, 3),
                'jev_probabilities': pick.probabilities, 'jev_model': pick.model,
                'verdict': decision.verdict, 'reasons': decision.reasons,
            })
            if pick.index is not None:
                chosen = ranked[pick.index]
                row['url'] = chosen['url']
                row['size_mb'] = chosen.get('size_mb')
            if regex:
                row['outcome'] = 'regex route picks it'
                continue
            if not decision.queue:
                row['outcome'] = f'jev: {decision.verdict}'
                continue
            # The hunt's own last checks before a job is created, Jev's
            # other-flag check included, on the job found under the URL or
            # a cache-buster variant of it (made before jobs were keyed
            # canonically: 97 on 2026-09-28, 20 of them reports, Goldstrike's
            # '?v=090508' among them). The hunt and approval both close the
            # flag on such a job with no GPU run.
            outcome = report_queue.inspect_pick(flag, decision.candidate, by_jev=True)
            if outcome.job is not None:
                row['existing_job'] = f'{outcome.job.id} ({outcome.job.status})'
                if outcome.variant:
                    row['variant_job'] = row['existing_job']
            if outcome.conflict:
                row['outcome'] = f'jev: not queued, {outcome.conflict}'
            elif outcome.job is not None:
                row['outcome'] = f'{would_queue}, closes on job {outcome.job.id} ({outcome.job.status})'
            else:
                row['outcome'] = would_queue

        queue_rows = [r for r in rows if r.get('outcome', '').startswith(would_queue)]
        # Only a pick with no job costs GPU: one already on file closes the
        # flag on that job.
        new_docs = sorted({canonical_document_url(r['url']) for r in queue_rows
                           if not r.get('existing_job')})
        on_file_rows = sum(1 for r in queue_rows if r.get('existing_job'))
        gpu_hours = len(new_docs) * GPU_SECONDS_PER_REPORT / 3600
        summary = {
            'flags': len(rows), 'jev_calls': calls, 'input_tokens': tokens,
            'jev_cost_usd': round(tokens / 1e6 * PRICE_PER_MTOK, 5),
            'est_cost_if_all_asked_usd': round(
                sum(1 for r in rows if r.get('outcome') in ('not asked',)) * EST_TOKENS_PER_CALL
                / 1e6 * PRICE_PER_MTOK, 5),
            'threshold': report_decisions.min_confidence(),
            'would_queue_flags': len(queue_rows), 'new_documents': len(new_docs),
            'on_file_flags': on_file_rows,
            'gpu_hours': round(gpu_hours, 2), 'gpu_usd': round(gpu_hours * GPU_HOURLY_USD, 2),
            'outcomes': {},
        }
        for r in rows:
            key = r.get('outcome', '?').split(',')[0]
            summary['outcomes'][key] = summary['outcomes'].get(key, 0) + 1

        if opts['json']:
            self.stdout.write(json.dumps({'summary': summary, 'rows': rows, 'new_documents': new_docs},
                                         default=str, ensure_ascii=False))
            return
        self._print(rows, summary, new_docs, GPU_SECONDS_PER_REPORT, GPU_HOURLY_USD)

    def _flags(self, opts):
        qs = (NewsReportFlag.objects.select_related('news_release', 'news_release__company')
              .exclude(status='reviewed_processed').order_by('id'))
        if opts['flag_ids']:
            qs = NewsReportFlag.objects.select_related('news_release', 'news_release__company').filter(
                id__in=opts['flag_ids']).order_by('id')
            return [f for f in qs if f.candidates]
        out = []
        for flag in qs:
            if not flag.candidates:
                continue
            # A flag holding a pick (awaiting approval, or approved and
            # waiting for the nightly hunt) already has Jev's answer.
            if self._group(flag) == 'held' or (self._group(flag) == 'nightly' and not opts['include_found']):
                continue
            out.append(flag)
        return out

    @staticmethod
    def _group(flag):
        if flag.status == 'reviewed_false_positive':
            return 'dismissed'
        if flag.status == 'reviewed_processed':
            return 'processed'
        if flag.hunt_status in report_queue.HELD_STATUSES:
            return 'held'
        if flag.hunt_status in ('exhausted', 'not_found', 'not_expected'):
            return flag.hunt_status
        return 'nightly'

    def _print(self, rows, summary, new_docs, gpu_seconds, gpu_hourly):
        w = self.stdout.write
        order = ['jev: would queue', 'jev: would await approval', 'jev: not queued', 'jev: blocked',
                 'jev: low confidence',
                 'jev: none', 'regex route picks it', 'no answer', 'not asked', 'not huntable']
        for heading in order:
            group = [r for r in rows if r.get('outcome', '').startswith(heading)]
            if not group:
                continue
            w(f'\n== {heading}: {len(group)}')
            for r in group:
                w(f"  #{r['flag_id']} [{r['group']}] {r['release_date']} {r['company'][:28]} | "
                  f"{r['title'][:95]}")
                w(f"      {r['category']}, type {r['report_type'] or '-'}, project "
                  f"{r['project'] or '-'!r}")
                if 'jev_choice' in r:
                    size = r.get('size_mb')
                    w(f"      Jev {r['jev_choice']} at {r['jev_confidence']:.2f}"
                      + (f", {size:.1f}MB" if size else ', size unknown' if r.get('url') else '')
                      + (f": {r['url'][:130]}" if r.get('url') else ''))
                    if r.get('reasons'):
                        w(f"      gates: {'; '.join(r['reasons'])}")
                elif r.get('url'):
                    w(f"      regex pick: {r['url'][:130]}")
                if r.get('variant_job'):
                    w(f"      job {r['variant_job']} holds this document under a cache-buster URL; "
                      f"the flag closes on it with no GPU run")
                elif r.get('existing_job'):
                    w(f"      existing job {r['existing_job']}")
                if r['outcome'].startswith('jev: not queued') or ', closes on job' in r['outcome']:
                    w(f"      {r['outcome']}")
        w(f"\nJev: {summary['jev_calls']} call(s), {summary['input_tokens']:,} input tokens, "
          f"${summary['jev_cost_usd']:.4f}; threshold {summary['threshold']:.2f}")
        if summary['est_cost_if_all_asked_usd']:
            w(f"Not asked: ~${summary['est_cost_if_all_asked_usd']:.4f} to ask them all")
        w((f"Would hold {summary['would_queue_flags']} flag(s) for approval; approving them all would queue "
           if self.awaiting else f"Would queue {summary['would_queue_flags']} flag(s), ")
          + f"{len(new_docs)} document(s) not on file"
          + (f" and close {summary['on_file_flags']} flag(s) on a job already on file (no GPU run)"
             if summary['on_file_flags'] else '')
          + f": ~{len(new_docs)} x {gpu_seconds}s = {summary['gpu_hours']:.2f} GPU-hours "
          f"(${summary['gpu_usd']:.2f} at ${gpu_hourly}/h; the droplet bills by the hour, so a "
          f"night with any job costs at least ${gpu_hourly:.2f})")
        w('Nothing was queued. Dismissed and exhausted flags are not revisited by the nightly hunt; '
          'reopening them (report_hunt_backlog --apply) is what would queue these.')
