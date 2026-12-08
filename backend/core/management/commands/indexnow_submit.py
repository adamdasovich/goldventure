"""Submit URLs to IndexNow (Bing and partners).

    python manage.py indexnow_submit --sitemap          # every URL in the live sitemap
    python manage.py indexnow_submit https://juniorminingintelligence.com/guides/tsxv-mining-stocks
    python manage.py indexnow_submit --check            # confirm the key file is served

The hourly sweep's own step (core/tasks_indexnow.py), by hand:

    python manage.py indexnow_submit --changes          # dry run: what changed since the last send
    python manage.py indexnow_submit --changes --apply  # send it and record it
    python manage.py indexnow_submit --changes --seed   # record the sitemap as sent, send nothing
"""
import requests
from django.core.management.base import BaseCommand, CommandError

from core.social.indexnow import (
    IndexNowError,
    fetch_sitemap,
    key_location,
    record_sitemap_as_sent,
    sitemap_urls,
    submit_sitemap_changes,
    submit_urls,
)


class Command(BaseCommand):
    help = "Submit URLs to IndexNow; --sitemap submits the whole live sitemap, --changes what changed."

    def add_arguments(self, parser):
        parser.add_argument("urls", nargs="*", help="URLs to submit")
        parser.add_argument("--sitemap", action="store_true", help="submit every URL in sitemap.xml")
        parser.add_argument("--check", action="store_true", help="only verify the key file is reachable")
        parser.add_argument("--changes", action="store_true",
                            help="the sitemap addresses whose lastmod changed since the last send (dry run)")
        parser.add_argument("--apply", action="store_true", help="with --changes: send and record them")
        parser.add_argument("--seed", action="store_true",
                            help="with --changes: record the sitemap as sent without sending it")

    def handle(self, *args, **opts):
        loc = key_location()
        r = requests.get(loc, timeout=20)
        ok = r.ok and r.text.strip() == loc.rsplit("/", 1)[1][:-4]
        self.stdout.write(f"key file {loc}: {'OK' if ok else 'NOT SERVED (HTTP ' + str(r.status_code) + ')'}")
        if opts["check"]:
            return
        if not ok:
            raise CommandError("deploy the key file before submitting")

        if opts["changes"]:
            return self._changes(apply=opts["apply"], seed=opts["seed"])
        if opts["apply"] or opts["seed"]:
            raise CommandError("--apply and --seed go with --changes")

        urls = list(opts["urls"])
        if opts["sitemap"]:
            urls += sitemap_urls()
        if not urls:
            raise CommandError("nothing to submit; pass URLs or --sitemap")
        try:
            result = submit_urls(urls)
        except IndexNowError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(f"submitted {result['count']} URLs, HTTP {result['status']}"))

    def _changes(self, apply: bool, seed: bool):
        if apply and seed:
            raise CommandError("--apply or --seed, not both")
        entries = fetch_sitemap()
        if seed:
            n = record_sitemap_as_sent(entries)
            self.stdout.write(self.style.SUCCESS(f"recorded {n} sitemap addresses as sent; nothing sent"))
            return
        try:
            out = submit_sitemap_changes(apply=apply, entries=entries)
        except IndexNowError as exc:
            raise CommandError(str(exc))
        self.stdout.write(
            f"sitemap {out['sitemap']} addresses: {out['changed']} changed since the last send "
            f"({out['never_sent']} never sent)"
        )
        for u in out["sample"]:
            self.stdout.write(f"  {u}  {entries.get(u) or '(no lastmod)'}")
        if apply:
            self.stdout.write(self.style.SUCCESS(f"submitted {out['submitted']}, HTTP {out['status']}"))
        else:
            self.stdout.write("dry run: nothing sent (--apply sends)")
