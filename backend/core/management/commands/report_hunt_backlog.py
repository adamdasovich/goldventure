"""
Re-judge the technical-report flag backlog with the current hunter, and
reopen what it gets wrong. Dry run by default; nothing is queued, ever.

    python manage.py report_hunt_backlog                      # dry run: every section
    python manage.py report_hunt_backlog --flag-ids 197 202   # only these flags
    python manage.py report_hunt_backlog --apply              # reopen, after a backup
    python manage.py report_hunt_backlog --apply --include-unhunted
    python manage.py report_hunt_backlog --restore PATH --apply

Every flag's release title and its stored shortlist (the candidates the last
hunt ranked, with the sizes it read) are re-scored offline with
mcp_servers.report_hunter as it stands — no crawl, no HEAD, no GPU. Sections:

  1. Auto-queued against the wrong document: processed flags whose job URL
     now fails a document gate on evidence (a dated older file, another
     project or type, an announcement). Copper Fox #108 (2021 Van Dyke
     report for a 2026 release) and Laramide #232 (2025 MRE for a 2026
     filing) are the known two. The job and its document are left alone —
     they are genuine reports, only attributed to the wrong event. A pick a
     person approved (core.report_queue.approve_pick: 'auto_queued' with
     reviewed_by set) is not re-judged: the project and type patterns are
     the part Jev and the approver replaced.
  2. Dismissed with a real report in the shortlist. 151 of the 153
     dismissals were one bulk action on 2026-09-11 ("not a technical
     report"), including GoldMining's São Jorge PEA filing (15.75MB report
     in the shortlist), West Red Lake's Rowan and Kootenay's La Cigarra.
     Their DismissedNewsURL rows also suppress re-flagging, so reopening
     deletes those too (backed up).
  3. Pending flags triaged 'not_expected' that now read as huntable
     (Treasure Oakes #7, Minaurum #8), and pending flags marked 'exhausted'
     whose shortlist now passes every gate (New Found Gold's 16MB Hammerdown
     PEA, #41); the hunt never revisits either state. Dismissed flags that
     were never hunted are listed and only reopened with --include-unhunted,
     since nothing in their shortlist shows a report.
  4. What the nightly hunt would then queue, and the GPU it would cost.
  5. Huntable flags with no project matched (report only): the project row
     or alias is missing, which blocks auto-queue for good.

--apply reopens sections 1-3 as pending with hunt_attempts reset, so the
04:00 hunt re-crawls each once with live sizes and the current gates and
auto-queues what passes. THAT is the GPU spend section 4 estimates — this
command itself never creates a DocumentProcessingJob. A backup of every
changed flag and deleted DismissedNewsURL row goes to
backend/data_backups/report_hunt_backlog-<timestamp>.json first;
--restore PATH --apply puts them back, except flags the hunt or a reviewer
has closed since (listed, left as they are).
"""
import json
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core import report_queue
from core.models import DismissedNewsURL, DocumentProcessingJob, NewsReportFlag, Project

# Measured over 319 completed ni43101/pea GPU jobs to 2026-09-28: median 102 s,
# mean 189 s, p90 353 s. Only ever used to print an estimate.
GPU_SECONDS_PER_REPORT = 190
GPU_HOURLY_USD = 1.57

# Backed up and restored by attname (ids, not objects); saved by field name.
FLAG_FIELDS = ['status', 'reviewed_by_id', 'reviewed_at', 'processing_job_id', 'report_url',
               'review_notes', 'hunt_status', 'next_hunt_at', 'hunt_attempts',
               'document_category', 'project_name']
SAVE_FIELDS = [f.removesuffix('_id') if f in ('reviewed_by_id', 'processing_job_id') else f
               for f in FLAG_FIELDS]

_PROJECT_PHRASE = re.compile(
    r"\b(?:the|its|at|for|on)\s+((?:[A-Z0-9][\w'’.-]*\s+){0,4}?[A-Z0-9][\w'’.-]*)\s+"
    r"(?:(?:Gold|Silver|Copper|Nickel|Lithium|Uranium|Zinc|Antimony|Tungsten|Graphite|"
    r"Polymetallic|Cu|Au|Ag)[\w-]*\s+)*(?:Project|Property|Deposit|Mine)s?\b")


def write_backup(payload) -> Path:
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'report_hunt_backlog-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(payload, indent=1, default=str, ensure_ascii=False),
                    encoding='utf-8')
    return path


def _row(instance, fields=None):
    names = fields or [f.attname for f in instance._meta.concrete_fields]
    return {name: getattr(instance, name) for name in names}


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


def _gate_ready(cand):
    """Passes every gate except size, and its size is not known yet — so a live
    hunt could still queue it. A confirmed small file (an announcement PDF)
    is not counted."""
    return (cand.get('project_matched') and cand.get('type_matched')
            and not cand.get('is_negative') and not cand.get('vintage_blocked')
            and cand.get('size_mb') is None)


class Command(BaseCommand):
    help = ('Re-score the technical-report flag backlog offline and reopen wrong '
            'auto-queues and wrongly dismissed filings (dry run unless --apply).')

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Reopen sections 1-3 after a JSON backup (never queues GPU jobs)')
        parser.add_argument('--flag-ids', nargs='+', type=int, default=None,
                            help='Limit to these NewsReportFlag ids')
        parser.add_argument('--include-unhunted', action='store_true',
                            help='Also reopen dismissed flags that were never hunted '
                                 'but now read as huntable')
        parser.add_argument('--restore', default=None,
                            help='Backup file to put back (with --apply)')

    # ------------------------------------------------------------------ setup

    def handle(self, *args, **opts):
        if opts['restore']:
            return self._restore(opts['restore'], opts['apply'])

        from mcp_servers.report_hunter import (
            HUNTABLE_CATEGORIES, build_target, canonical_document_url,
            pick_auto_queue_candidate, score_candidate,
        )
        self.HUNTABLE = HUNTABLE_CATEGORIES
        self.build_target = build_target
        self.canonical = canonical_document_url
        self.pick = pick_auto_queue_candidate
        self.score = score_candidate

        flags = NewsReportFlag.objects.select_related(
            'news_release', 'news_release__company', 'processing_job').order_by('id')
        if opts['flag_ids']:
            flags = flags.filter(id__in=opts['flag_ids'])
        flags = list(flags)
        projects = {}
        for cid, name in Project.objects.filter(
                company_id__in={f.news_release.company_id for f in flags}
        ).values_list('company_id', 'name'):
            names = projects.setdefault(cid, [])
            if len(names) < 40:  # the hunt's own per-company cap
                names.append(name)
        self.rejected = {
            canonical_document_url(u) for u in
            DocumentProcessingJob.objects.filter(status='cancelled').values_list('url', flat=True)
        }

        wrong_queued, dismissed, retriage, unhunted, gaps = [], [], [], [], []
        would_queue, maybe_queue = [], []
        for flag in flags:
            # A flag holding a Jev pick (awaiting approval, or approved and
            # waiting for the nightly hunt) is the reviewer's to decide: not
            # re-scored, never reopened, and not in the GPU estimate.
            if flag.status == 'pending' and flag.hunt_status in report_queue.HELD_STATUSES:
                continue
            target, ranked = self._judge(flag, projects.get(flag.news_release.company_id, []))
            huntable = target.category in self.HUNTABLE
            pick = self.pick(ranked, self.rejected) if huntable else None
            ready = [c for c in ranked if _gate_ready(c)] if huntable else []

            if flag.status == 'reviewed_processed' and flag.hunt_status == 'auto_queued':
                # reviewed_by on an auto-queued flag means a person approved
                # Jev's pick (report_queue.approve_pick); the regex route's
                # project and type gates are what they overruled, so their
                # verdict stands.
                if flag.reviewed_by_id:
                    continue
                reason = self._wrong_document(flag, target, ranked)
                if reason:
                    wrong_queued.append((flag, target, reason))
                    self._tally(flag, pick, ready, would_queue, maybe_queue)
            elif flag.status == 'reviewed_false_positive':
                if huntable and (pick or ready):
                    dismissed.append((flag, target, pick or ready[0]))
                    self._tally(flag, pick, ready, would_queue, maybe_queue)
                elif huntable and flag.hunt_status == 'not_expected':
                    unhunted.append((flag, target))
            elif flag.status == 'pending':
                if flag.hunt_status == 'not_expected' and huntable:
                    retriage.append((flag, target, f'now reads as {target.category}'))
                elif flag.hunt_status == 'exhausted' and (pick or ready):
                    retriage.append((flag, target, 'exhausted, but the shortlist now passes the gates'))
                    self._tally(flag, pick, ready, would_queue, maybe_queue)
                elif flag.hunt_status in ('found', 'not_found', 'pending'):
                    # Already on the nightly hunt's list; shown so the cost is whole.
                    self._tally(flag, pick, ready, would_queue, maybe_queue)
            if huntable and not target.project and flag.status != 'reviewed_processed':
                gaps.append((flag, target))

        self._report(wrong_queued, dismissed, retriage, unhunted, would_queue, maybe_queue,
                     gaps, opts)

        if not opts['apply']:
            self.stdout.write('\nDry run. --apply reopens sections 1-3 after a backup; '
                              'nothing is queued by this command.')
            return
        self._apply(wrong_queued, dismissed, retriage,
                    unhunted if opts['include_unhunted'] else [])

    def _judge(self, flag, project_names):
        target = self.build_target(flag, project_names)
        # A document a superuser rejected for this flag at approval stays on
        # the shortlist, marked, so the hunt never offers it again
        # (report_queue.approval_rejections); re-scored here it came back as
        # the pick and put the flag in sections 2-4. Dropped before scoring,
        # in every URL form.
        rejected = report_queue.approval_rejections(flag.candidates)
        ranked = sorted((self.score(_candidate_input(c), target) for c in (flag.candidates or [])
                         if not report_queue.is_rejected(c, rejected)),
                        key=lambda c: c['score'], reverse=True)
        return target, ranked

    def _wrong_document(self, flag, target, ranked):
        """Why the job this flag closed on fails the current gates, on evidence."""
        job = flag.processing_job
        if not job:
            return ''
        job_key = self.canonical(job.url)
        match = next((c for c in ranked if self.canonical(c['url']) == job_key), None)
        if not match:
            return ''
        if match.get('vintage_blocked') and match.get('newest_date'):
            return f"job {job.id} document dated {match['newest_date'][:7]}, older than the release"
        if match.get('is_negative'):
            return f'job {job.id} document reads as an announcement/presentation/financial file'
        if target.project and not match.get('project_matched'):
            return f"job {job.id} document does not name project '{target.project}'"
        if target.report_type and not match.get('type_matched'):
            return f'job {job.id} document is not a {target.report_type}'
        return ''

    @staticmethod
    def _tally(flag, pick, ready, would_queue, maybe_queue):
        if pick:
            would_queue.append((flag, pick))
        elif ready:
            maybe_queue.append((flag, ready[0]))

    # ----------------------------------------------------------------- output

    def _line(self, flag, extra=''):
        nr = flag.news_release
        self.stdout.write(f'  #{flag.id} {nr.release_date} {nr.company.name[:28]} | '
                          f'{(nr.title or "")[:90]}{extra}')

    def _cand(self, cand, prefix='      '):
        size = cand.get('size_mb')
        size_s = f'{size:.1f}MB' if size else 'size unconfirmed'
        self.stdout.write(f"{prefix}score {cand['score']}, {size_s}: {cand['url'][:140]}")

    def _report(self, wrong_queued, dismissed, retriage, unhunted, would_queue, maybe_queue,
                gaps, opts):
        w = self.stdout.write
        w(f'1. Auto-queued against a document the current gates refuse: {len(wrong_queued)}')
        for flag, target, reason in wrong_queued:
            self._line(flag)
            w(f'      {reason}; category now {target.category}')

        w(f'\n2. Dismissed, with a report-shaped document in the shortlist: {len(dismissed)}')
        for flag, target, cand in dismissed:
            self._line(flag)
            self._cand(cand)

        w(f'\n3. Pending flags the hunt no longer visits, now worth one more try: {len(retriage)}')
        for flag, target, reason in retriage:
            self._line(flag, f'  [{flag.hunt_status}: {reason}]')
        w(f'   Dismissed and never hunted, now huntable: {len(unhunted)}'
          f"{'' if opts['include_unhunted'] else ' (reopened only with --include-unhunted)'}")
        for flag, target in unhunted:
            self._line(flag, f'  [{flag.document_category or "-"} -> {target.category}]')

        w(f'\n4. The hunt would auto-queue these after reopening (stored sizes): {len(would_queue)}')
        for flag, cand in would_queue:
            self._line(flag)
            self._cand(cand)
        w(f'   ...and these too if a live size check confirms >= 2.5MB: {len(maybe_queue)}')
        for flag, cand in maybe_queue:
            self._line(flag)
            self._cand(cand)
        # Only documents with no live job cost GPU: a filing and its results
        # release often point at one report (Kootenay #157 and #210), and a
        # URL already processed is linked, not re-run.
        on_file = {
            self.canonical(u) for u in DocumentProcessingJob.objects.exclude(
                status__in=['failed', 'cancelled']).values_list('url', flat=True)
        }
        confirmed = {self.canonical(c['url']) for _f, c in would_queue} - on_file
        possible = ({self.canonical(c['url']) for _f, c in maybe_queue} - on_file) - confirmed
        for label, n in (('confirmed', len(confirmed)),
                         ('at most', len(confirmed) + len(possible))):
            hours = n * GPU_SECONDS_PER_REPORT / 3600
            w(f'   GPU estimate, {label}: {n} new document(s) x ~{GPU_SECONDS_PER_REPORT}s = '
              f'{hours:.2f} GPU-hours (${hours * GPU_HOURLY_USD:.2f} at ${GPU_HOURLY_USD}/h); '
              f'the droplet bills by the hour, so a night with any job costs at least '
              f'${GPU_HOURLY_USD:.2f}')

        w(f'\n5. Huntable flags with no project matched (cannot auto-queue): {len(gaps)}')
        for flag, target in gaps:
            phrase = _PROJECT_PHRASE.search(flag.news_release.title or '')
            known = list(Project.objects.filter(company_id=flag.news_release.company_id)
                         .values_list('name', flat=True)[:6])
            self._line(flag)
            w(f"      title names: {phrase.group(1) if phrase else '?'!r}; "
              f"company's projects: {known}")

    # ------------------------------------------------------------------ apply

    def _apply(self, wrong_queued, dismissed, retriage, unhunted):
        today = timezone.localdate()
        plan = ([(f, t, 'wrong_queued', r) for f, t, r in wrong_queued]
                + [(f, t, 'dismissed', 'shortlist holds a report-shaped document')
                   for f, t, _c in dismissed]
                + [(f, t, 'retriage', r) for f, t, r in retriage]
                + [(f, t, 'unhunted', f'now reads as {t.category}') for f, t in unhunted])
        if not plan:
            self.stdout.write('Nothing to reopen.')
            return
        flag_ids = [f.id for f, _t, _k, _r in plan]
        dismissed_urls = [f.news_release.url for f, _t, kind, _r in plan
                          if kind in ('dismissed', 'unhunted') and f.news_release.url]
        dismissed_rows = list(DismissedNewsURL.objects.filter(
            reason='report_false_positive', url__in=dismissed_urls))
        path = write_backup({
            'flags': [dict(id=f.id, kind=kind, **_row(f, FLAG_FIELDS)) for f, _t, kind, _r in plan],
            'dismissed_news_urls': [_row(d) for d in dismissed_rows],
        })
        self.stdout.write(f'Backup: {path}')

        counts = {}
        with transaction.atomic():
            for flag, target, kind, reason in plan:
                note = f'[{today}] reopened by report_hunt_backlog ({kind}): {reason}'
                flag.status = 'pending'
                flag.reviewed_by = None
                flag.reviewed_at = None
                if kind == 'wrong_queued':
                    flag.processing_job = None
                    flag.report_url = ''
                flag.review_notes = f'{flag.review_notes}\n{note}'.strip()
                flag.document_category = target.category
                flag.project_name = target.project
                flag.hunt_status = 'found' if flag.candidates else 'pending'
                flag.next_hunt_at = None
                # One fresh attempt: the hunt closes a flag whose filing window
                # has passed only once it has been tried (hunt_attempts > 0).
                flag.hunt_attempts = 0
                flag.save(update_fields=SAVE_FIELDS)
                counts[kind] = counts.get(kind, 0) + 1
            deleted = DismissedNewsURL.objects.filter(
                id__in=[d.id for d in dismissed_rows]).delete()[0]
        self.stdout.write(f'Reopened {sum(counts.values())} flag(s) {counts}; '
                          f'deleted {deleted} DismissedNewsURL row(s). Flag ids: {flag_ids}')

    def _restore(self, path, apply):
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        flags, rows = data.get('flags', []), data.get('dismissed_news_urls', [])
        self.stdout.write(f'{len(flags)} flag(s) and {len(rows)} DismissedNewsURL row(s) in {path}')
        if not flags and not rows:
            raise CommandError('Backup holds nothing to restore.')
        # A reopened flag the nightly hunt (or a reviewer) has since closed is
        # left alone: writing the backup over it would set it back to
        # dismissed/pending, and drop or swap its processing_job, while the
        # job it queued lives on unattributed. --apply leaves every flag
        # pending, with no job for a wrong_queued one and its old job for the
        # rest, so anything else means someone acted on it after.
        current = {f.id: f for f in NewsReportFlag.objects.filter(
            id__in=[s['id'] for s in flags]).select_related('news_release')}
        restorable, skipped = [], []
        for saved in flags:
            flag = current.get(saved['id'])
            expected_job = None if saved.get('kind') == 'wrong_queued' else saved['processing_job_id']
            if flag is None or flag.status != 'pending' or flag.processing_job_id != expected_job:
                skipped.append((saved, flag))
            else:
                restorable.append(saved)
        for saved, flag in skipped:
            self.stdout.write(
                f"  skip #{saved['id']}: " + (
                    'no longer exists' if flag is None else
                    f'changed since --apply (status {flag.status}, job {flag.processing_job_id})'))
        skipped_urls = {flag.news_release.url for _s, flag in skipped if flag is not None}
        rows = [r for r in rows if r.get('url') not in skipped_urls]
        if not apply:
            self.stdout.write(f'Dry run. --apply puts back {len(restorable)} flag(s) and '
                              f'{len(rows)} DismissedNewsURL row(s).')
            return
        with transaction.atomic():
            for saved in restorable:
                values = {k: saved[k] for k in FLAG_FIELDS}
                NewsReportFlag.objects.filter(id=saved['id']).update(**values)
            recreated = 0
            for saved in rows:
                if DismissedNewsURL.objects.filter(url=saved['url'], reason=saved['reason']).exists():
                    continue
                known = {f.attname for f in DismissedNewsURL._meta.concrete_fields}
                obj = DismissedNewsURL.objects.create(
                    **{k: v for k, v in saved.items() if k in known and k != 'dismissed_at'})
                DismissedNewsURL.objects.filter(id=obj.id).update(dismissed_at=saved['dismissed_at'])
                recreated += 1
        self.stdout.write(f'Restored {len(restorable)} flag(s), skipped {len(skipped)}; '
                          f'recreated {recreated} DismissedNewsURL row(s).')
