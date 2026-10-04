"""
Report PDFs a reviewer uploads from their own computer on
/admin/news-flags-reports, for a report that has no public URL.

The GPU worker is a separate droplet and fetches every job over HTTPS, so an
upload is stored under MEDIA_ROOT/report_uploads/ and its /media/ URL stands
in for the report URL. That URL is public: anyone holding it can read the
file, like the company's own copy of the report.

The folder a file is stored in is named for its SHA-256, so the same PDF
uploaded twice (for the announcement's flag and the filing's, or again after
a conflict) is one file under one URL, and the per-URL job reuse in
report_queue applies to uploads as it does to links.

purge_orphans() deletes what nothing will use: a file no job was created for,
and a file whose every job ended failed or cancelled two weeks ago. A file a
completed job read stays, since the document cites it as its source.
"""
import hashlib
import logging
import os
from datetime import timedelta

from django.conf import settings
from django.core.files.storage import default_storage
from django.utils import timezone
from django.utils.text import get_valid_filename

logger = logging.getLogger(__name__)

UPLOAD_DIR = 'report_uploads'
# nginx's client_max_body_size on the site; the page checks the same figure.
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
# A PDF ends '%%EOF'; some writers pad after it.
_TAIL_BYTES = 4096
# A file with no job: the request that stored it failed before creating one.
ORPHAN_AFTER = timedelta(days=1)
# A file whose jobs all ended failed or cancelled: long enough to resubmit.
DEAD_JOB_AFTER = timedelta(days=14)


def problem(upload) -> str:
    """Why this upload is refused, or ''. Leaves the file at its start."""
    if not (upload.name or '').lower().endswith('.pdf'):
        return 'report_file must be a PDF'
    if upload.size > MAX_UPLOAD_BYTES:
        return f'report_file is over the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit'
    head = upload.read(5)
    upload.seek(max(0, upload.size - _TAIL_BYTES))
    tail = upload.read()
    upload.seek(0)
    if head != b'%PDF-':
        return 'report_file must be a PDF'
    if b'%%EOF' not in tail:
        # A download cut short: it would close the flag as processed and
        # then fail on the GPU worker.
        return 'report_file is not a complete PDF (it has no end-of-file marker); download it again'
    return ''


def url_for(path: str) -> str:
    return f"{settings.SITE_URL.rstrip('/')}/{settings.MEDIA_URL.strip('/')}/{path}"


def store(upload):
    """(storage path, public URL, created). `created` is False when the same
    file is already stored, whatever it was called then."""
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    folder = f'{UPLOAD_DIR}/{digest.hexdigest()[:32]}'
    try:
        _, files = default_storage.listdir(folder)
    except OSError:
        files = []
    stored = sorted(f for f in files if f.lower().endswith('.pdf'))
    if stored:
        path = f'{folder}/{stored[0]}'
        return path, url_for(path), False
    name = get_valid_filename(os.path.basename(upload.name))[-100:]
    path = default_storage.save(f'{folder}/{name}', upload)
    return path, url_for(path), True


def purge_orphans(now=None) -> list:
    """Delete uploads nothing will use; returns the paths removed."""
    from core.models import DocumentProcessingJob

    now = now or timezone.now()
    removed = []
    try:
        folders, _ = default_storage.listdir(UPLOAD_DIR)
    except OSError:
        return removed
    for folder in folders:
        try:
            _, files = default_storage.listdir(f'{UPLOAD_DIR}/{folder}')
        except OSError:
            continue
        for name in files:
            path = f'{UPLOAD_DIR}/{folder}/{name}'
            jobs = list(DocumentProcessingJob.objects.filter(url=url_for(path))
                        .values_list('status', 'created_at'))
            if jobs:
                stale = all(status in ('failed', 'cancelled') and created < now - DEAD_JOB_AFTER
                            for status, created in jobs)
            else:
                stale = default_storage.get_modified_time(path) < now - ORPHAN_AFTER
            if stale:
                default_storage.delete(path)
                removed.append(path)
                logger.info(f"[REPORT-UPLOAD] Removed {path}: "
                            f"{'its jobs all failed or were cancelled' if jobs else 'no job was created for it'}")
    return removed
