"""Submit URLs to IndexNow (Bing and partners).

    python manage.py indexnow_submit --sitemap          # every URL in the live sitemap
    python manage.py indexnow_submit https://juniorminingintelligence.com/guides/tsxv-mining-stocks
    python manage.py indexnow_submit --check            # confirm the key file is served
"""
import requests
from django.core.management.base import BaseCommand, CommandError

from core.social.indexnow import IndexNowError, key_location, sitemap_urls, submit_urls


class Command(BaseCommand):
    help = "Submit URLs to IndexNow; --sitemap submits the whole live sitemap."

    def add_arguments(self, parser):
        parser.add_argument("urls", nargs="*", help="URLs to submit")
        parser.add_argument("--sitemap", action="store_true", help="submit every URL in sitemap.xml")
        parser.add_argument("--check", action="store_true", help="only verify the key file is reachable")

    def handle(self, *args, **opts):
        loc = key_location()
        r = requests.get(loc, timeout=20)
        ok = r.ok and r.text.strip() == loc.rsplit("/", 1)[1][:-4]
        self.stdout.write(f"key file {loc}: {'OK' if ok else 'NOT SERVED (HTTP ' + str(r.status_code) + ')'}")
        if opts["check"]:
            return
        if not ok:
            raise CommandError("deploy the key file before submitting")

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
