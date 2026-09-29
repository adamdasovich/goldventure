"""DismissedNewsURL.release_date, backfilled, and normalized_url recomputed.

The dismissal gate (DismissedNewsURL.is_similar_to_dismissed) now lets a
title or slug match suppress a release only when the two are within
SUPPRESS_WINDOW_DAYS of each other, so every row needs the date of the
release it dismissed. On 2026-09-28, 767 of the 777 rows joined to their
NewsRelease by company + URL; the rest are found here by URL identity or by
exact title, and whatever is still unknown stays null (the gate bounds those
by dismissed_at).

normalize_url changed in the same release (date directories dropped, the
identifying ?id= / ?content_id= parameter kept), so the stored values are
recomputed with a frozen copy of the new rule.

Numbered 0085 as allotted, but it depends on 0090: 0085-0090 already existed
when it was written, and depending on 0084 would have left two leaf nodes.
"""
import re
from urllib.parse import urlparse, urlunparse

from django.db import migrations, models

_URL_ID_PARAM = re.compile(r'\b(?:id|content_id|news_id|article|post|release|p|v)=([\w-]+)', re.I)


def _normalize_url(url):
    # Frozen copy of DismissedNewsURL.normalize_url as of this migration.
    if not url:
        return ''
    parsed = urlparse(url)
    path = re.sub(r'/(?:19|20)\d{2}/\d{1,2}(?:/\d{1,2})?(?=/)', '', parsed.path)
    normalized = urlunparse((parsed.scheme, parsed.netloc, path, '', '', '')).rstrip('/')
    normalized = re.sub(r'-\d+(-\d+)*$', '', normalized)
    id_match = _URL_ID_PARAM.search(parsed.query or '')
    if id_match:
        normalized = f'{normalized}?{id_match.group(0)}'
    return normalized.lower()[:500]


# Frozen copy of core.models.news.news_url_identity and its two sets as of
# this migration, so a later change there cannot alter what this backfill
# does on a fresh database.
_GENERIC_URL_FILENAMES = frozenset({
    'default.aspx', 'default.asp', 'default.htm', 'default.html',
    'index.aspx', 'index.php', 'index.htm', 'index.html',
    'news.aspx', 'news.php', 'news.htm', 'news.html',
})
_GENERIC_URL_SEGMENTS = frozenset({
    'news', 'news-releases', 'newsreleases', 'press-releases', 'press-release',
    'press', 'media', 'releases', 'announcements', 'updates', 'latest-news',
    'company-news', 'investors', 'investor-relations', 'en', 'fr', 'index',
    'default', 'home',
})


def news_url_identity(url):
    if not url:
        return ''
    parsed = urlparse(url.strip().lower())
    segments = [s for s in parsed.path.split('/') if s]
    while segments and segments[-1] in _GENERIC_URL_FILENAMES:
        segments.pop()
    id_match = _URL_ID_PARAM.search(parsed.query or '')
    id_part = id_match.group(1) if id_match else ''
    if not segments:
        return f'?{id_part}' if id_part else ''
    last = segments[-1]
    if last in _GENERIC_URL_SEGMENTS or re.fullmatch(r'(19|20)\d{2}', last):
        return f'?{id_part}' if id_part else ''
    if last.isdigit() and len(segments) >= 2:
        last = f'{segments[-2]}/{last}'
    return f'{last}?{id_part}' if id_part else last


def forwards(apps, schema_editor):
    DismissedNewsURL = apps.get_model('core', 'DismissedNewsURL')
    NewsRelease = apps.get_model('core', 'NewsRelease')

    for row in DismissedNewsURL.objects.all().iterator():
        changed = []
        new_norm = _normalize_url(row.url)
        if new_norm != row.normalized_url:
            row.normalized_url = new_norm
            changed.append('normalized_url')

        releases = NewsRelease.objects.filter(company_id=row.company_id)
        dismissed_on = row.dismissed_at.date() if row.dismissed_at else None
        hit = releases.filter(url=row.url).order_by('-release_date').first()
        if hit is None:
            identity = news_url_identity(row.url)
            if identity:
                same = [r for r in releases.only('id', 'url', 'release_date')
                        if news_url_identity(r.url) == identity]
                if dismissed_on:
                    same = [r for r in same if r.release_date <= dismissed_on] or same
                hit = max(same, key=lambda r: r.release_date) if same else None
        if hit is None and row.title:
            by_title = releases.filter(title=row.title)
            if dismissed_on:
                by_title = by_title.filter(release_date__lte=dismissed_on)
            hit = by_title.order_by('-release_date').first()
        if hit is not None and row.release_date != hit.release_date:
            row.release_date = hit.release_date
            changed.append('release_date')

        if changed:
            row.save(update_fields=changed)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0090_insider_number_upper'),
    ]

    operations = [
        migrations.AddField(
            model_name='dismissednewsurl',
            name='release_date',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
