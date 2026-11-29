"""Flag a release whose stored year may be an inferred one (2026-11-28).

A listing that prints a month and day but no year gets the most recent such
day (`infer_year_for_month_day`): right for the daily crawl, wrong for a
history crawl of such a listing, which stored 66 releases of 2022 to 2024 as
this year's or last year's (Targa 38, Kuya 18; repaired 2026-11-25 by
`c:/tmp/decisions/wrong_year_repair_2026_11_25.py`). Nothing on the row says
the year was inferred, so the signature is read from the text: the dateline
(news_bodies.text_dateline, the first full date past the headline that is not
one the release refers back to) on the stored day of the year, within
SAME_DAY_DAYS, in another year.

A dateline is not always right either: the new year's typo (Nuvau's January
2026 release is datelined "January 29, 2025"; Golconda's "Reviews 2022" of
January 2023, "January 11, 2022"). So nothing is changed here: the row gets
a ReleaseDateFlag for a person to read in the Django admin, beside the date
its address states when it states one (Yukon Metals' `News/2026/26-03-02...`
settled a case its text could not).

`check_release` runs after every body is stored (news_bodies); `scan` is the
backfill over the releases on file (`manage.py flag_release_dates`). Neither
raises into its caller.
"""

import logging
from datetime import date
from typing import Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

# A listing's day and the dateline differ by a day or two (news_bodies.SAME_DAY_DAYS).
SAME_DAY_DAYS = 3


def _same_day_of_year(a: date, b: date) -> bool:
    """`b`'s month and day within SAME_DAY_DAYS of `a`'s, years aside."""
    try:
        moved = b.replace(year=a.year)
    except ValueError:   # 29 February in a year without one
        moved = b.replace(year=a.year, day=28)
    return abs((moved - a).days) <= SAME_DAY_DAYS


def year_mismatch(stored: Optional[date], dateline: Optional[date]) -> bool:
    """The stored date and the dateline on the same day of the year, in
    different years."""
    return bool(stored and dateline and stored.year != dateline.year and _same_day_of_year(stored, dateline))


def dates_of(release, text: Optional[str] = None) -> Tuple[Optional[date], Optional[date]]:
    """(dateline, address date) of a release's text and address."""
    from core.news_bodies import address_date, text_dateline
    body = text if text is not None else (release.full_text or '')
    return text_dateline(release.title, body), address_date(release.url or '')


def check_release(release, text: Optional[str] = None) -> Optional[str]:
    """Open a flag on `release` when its stored date and dateline say
    different years. Returns 'flagged', 'exists' or None. A flag already
    settled (applied or dismissed) is left as it is."""
    try:
        from core.models import ReleaseDateFlag
        dateline, at_address = dates_of(release, text)
        if not year_mismatch(release.release_date, dateline):
            return None
        _flag, created = ReleaseDateFlag.objects.get_or_create(
            release_id=release.id,
            defaults={'company_id': release.company_id, 'stored_date': release.release_date,
                      'dateline_date': dateline, 'address_date': at_address})
        if created:
            logger.info('[DATE FLAG] release %s stored %s, datelined %s', release.id, release.release_date, dateline)
        return 'flagged' if created else 'exists'
    except Exception as exc:  # noqa: BLE001 -- a flag is never worth failing a fetch over
        logger.warning('[DATE FLAG] check failed for release %s: %s', getattr(release, 'id', None), exc)
        return None


def scan(releases: Iterable, apply: bool = False) -> dict:
    """Every release in `releases` (with its text) whose stored date and
    dateline say different years: [(release, dateline, address date)], and
    with `apply` a flag opened on each that has none."""
    from core.models import ReleaseDateFlag
    found = []
    flagged = 0
    have = set(ReleaseDateFlag.objects.values_list('release_id', flat=True))
    for r in releases:
        dateline, at_address = dates_of(r)
        if not year_mismatch(r.release_date, dateline):
            continue
        found.append((r, dateline, at_address))
        if apply and r.id not in have:
            ReleaseDateFlag.objects.create(release_id=r.id, company_id=r.company_id, stored_date=r.release_date,
                                           dateline_date=dateline, address_date=at_address)
            flagged += 1
    return {'found': found, 'flagged': flagged, 'already_flagged': sum(1 for r, _d, _a in found if r.id in have)}
