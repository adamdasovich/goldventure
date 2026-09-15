"""Correct press releases whose stored year contradicts the date in their URL.

Cause: vrr.ca lists every release as "Sep 15" with no year. The crawler
inferred the year from today's date, so each morning the daily scrape stored
a 2017-2024 VR Resources release as a new current-year release. The URL held
the real date all along (`/news/20220915/...`). `reconcile_year_with_url` in
website_crawler now prefers the URL's year; this repairs the rows already
written and everything derived from them:

  * NewsRelease.release_date  -> the URL's date
  * Pending NewsReleaseFlag   -> dismissed as false positive with a note
                                 (the release is real but years old; the
                                 pending queue has no date filter)
  * Financing created from a flag on one of these releases -> announced,
    closing and warrant-expiry dates shifted by the same number of years

Run with --apply to write. Without it, prints what it would do and changes
nothing.
"""

import os
import re
import sys
from datetime import date

import django

# Staged in /root or run from the deploy dir by path, so the project is not
# on sys.path already.
BACKEND = "/var/www/goldventure/backend"
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.db import transaction  # noqa: E402
from django.utils import timezone  # noqa: E402

from core.models import Financing, NewsRelease, NewsReleaseFlag  # noqa: E402

APPLY = "--apply" in sys.argv
NOTE = ("Dismissed 2026-09-15: release is from {year}, not {stored_year}. "
        "The crawler took the year from today's date because vrr.ca lists "
        "releases without one; corrected from the URL.")

URL_DATE = re.compile(r"(?<!\d)(20\d{2})[/_-]?(0[1-9]|1[0-2])[/_-]?(0[1-9]|[12]\d|3[01])(?!\d)")


def shift_year(d, delta):
    if d is None:
        return None
    try:
        return d.replace(year=d.year + delta)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + delta, day=28)


today = timezone.now().date()
targets = []
for n in NewsRelease.objects.exclude(url="").exclude(release_date=None).select_related("company"):
    m = URL_DATE.search(n.url)
    if not m:
        continue
    y, mo, d = (int(g) for g in m.groups())
    if (mo, d) != (n.release_date.month, n.release_date.day) or y == n.release_date.year:
        continue
    targets.append((n, date(y, mo, d)))

targets.sort(key=lambda t: t[0].id)
print(f"today: {today}")
print(f"releases whose URL year contradicts the stored year: {len(targets)}")
companies = sorted({n.company.name for n, _ in targets})
print(f"companies: {companies}")
print()

flags = {f.news_release_id: f for f in NewsReleaseFlag.objects.filter(
    news_release_id__in=[n.id for n, _ in targets]).select_related("created_financing")}

with transaction.atomic():
    for n, new_date in targets:
        old = n.release_date
        delta = new_date.year - old.year
        print(f"  {'FIX ' if APPLY else 'WOULD'}  release id={n.id}  {old} -> {new_date}  {n.title[:56]}")
        if APPLY:
            n.release_date = new_date
            n.save(update_fields=["release_date"])

        f = flags.get(n.id)
        if not f:
            continue
        if f.status == "pending":
            print(f"        flag id={f.id} pending -> reviewed_false_positive")
            if APPLY:
                f.status = "reviewed_false_positive"
                f.reviewed_at = timezone.now()
                f.review_notes = NOTE.format(year=new_date.year, stored_year=old.year)
                f.save(update_fields=["status", "reviewed_at", "review_notes"])
        elif f.status == "reviewed_financing" and f.created_financing_id:
            fin = f.created_financing
            new_ann = shift_year(fin.announced_date, delta)
            new_close = shift_year(fin.closing_date, delta)
            new_warr = shift_year(fin.warrant_expiry_date, delta)
            print(f"        financing id={fin.id}  announced {fin.announced_date} -> {new_ann}"
                  f"  closing {fin.closing_date} -> {new_close}"
                  f"  warrant_expiry {fin.warrant_expiry_date} -> {new_warr}"
                  f"  status={fin.status}")
            if APPLY:
                fin.announced_date = new_ann
                fin.closing_date = new_close
                fin.warrant_expiry_date = new_warr
                fin.save(update_fields=["announced_date", "closing_date", "warrant_expiry_date"])
        else:
            print(f"        flag id={f.id} {f.status}: no change")

    if not APPLY:
        print()
        print("dry run: nothing written. Re-run with --apply.")
        transaction.set_rollback(True)

if APPLY:
    print()
    print(f"done: {len(targets)} releases updated")
