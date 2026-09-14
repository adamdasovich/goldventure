"""
Summarise press releases that have text and no summary (core/news_summaries.py).

    python manage.py summarize_news_releases --dry-run            # count + cost, nothing sent
    python manage.py summarize_news_releases --limit 50           # small live trial
    python manage.py summarize_news_releases                      # submit everything, wait, apply
    python manage.py summarize_news_releases --submit-only        # submit and return
    python manage.py summarize_news_releases --apply              # apply any ended batches

Resumable: batches are recorded in NewsSummaryBatch, and the selection is
"has text, has no summary", so re-running after an interruption applies
what finished and submits only what is still missing.
"""
import time
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core import news_summaries as ns


class Command(BaseCommand):
    help = "Generate AI summaries for news releases through the Batches API."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Report count and estimated cost; submit nothing.")
        parser.add_argument("--limit", type=int, default=None,
                            help="Most releases to submit this run.")
        parser.add_argument("--since", type=str, default=None,
                            help="Only releases dated on/after YYYY-MM-DD.")
        parser.add_argument("--company", type=int, default=None,
                            help="Only this company id.")
        parser.add_argument("--submit-only", action="store_true",
                            help="Submit batches and return without waiting.")
        parser.add_argument("--apply", action="store_true",
                            help="Only apply results of batches that have ended.")
        parser.add_argument("--poll-seconds", type=int, default=60)
        parser.add_argument("--max-wait-minutes", type=int, default=180)

    def handle(self, *args, **opts):
        if opts["apply"]:
            totals = ns.apply_pending()
            self.stdout.write(self.style.SUCCESS(f"applied: {totals}"))
            return

        since = date.fromisoformat(opts["since"]) if opts["since"] else None
        rows = list(ns.candidates(since=since, limit=opts["limit"], company_id=opts["company"]))
        requests, skipped, chars = ns.prepare(rows)
        est = ns.estimate_cost(len(requests), chars)
        self.stdout.write(
            f"{len(rows)} releases with text and no summary; {skipped} too short to send; "
            f"{est['requests']} requests, ~{est['input_tokens']:,} input tokens, "
            f"~{est['output_tokens']:,} output tokens, est ${est['usd']} at batch pricing"
        )
        if opts["dry_run"]:
            return
        if not requests:
            self.stdout.write("nothing to submit")
            return

        # Apply anything already finished before adding more.
        pending = ns.apply_pending()
        if pending["batches"]:
            self.stdout.write(f"applied earlier batches first: {pending}")

        batches = ns.submit(requests, note=f"command since={since} limit={opts['limit']}")
        self.stdout.write(self.style.SUCCESS(
            f"submitted {len(batches)} batch(es): {', '.join(b.batch_id for b in batches)}"
        ))
        if opts["submit_only"]:
            return

        deadline = time.time() + opts["max_wait_minutes"] * 60
        remaining = {b.batch_id for b in batches}
        while remaining and time.time() < deadline:
            time.sleep(opts["poll_seconds"])
            for b in list(batches):
                if b.batch_id not in remaining:
                    continue
                status = ns.refresh_status(b)
                if status == "ended":
                    counts = ns.apply(b)
                    remaining.discard(b.batch_id)
                    self.stdout.write(f"{b.batch_id}: {counts}")
                else:
                    self.stdout.write(f"{b.batch_id}: {status}")
        if remaining:
            raise CommandError(
                f"{len(remaining)} batch(es) still running after {opts['max_wait_minutes']} min; "
                "run again with --apply later"
            )
        self.stdout.write(self.style.SUCCESS("done"))
