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
report_queue applies to uploads as it does to links. store() and discard()
take a Postgres advisory lock on the hash for the rest of the transaction,
so two reviewers uploading the same file at once store it once, and a
request that fails cannot delete a file another request has just given a
job (report_queue._lock_url does the same for the URL).

purge_orphans() deletes what nothing will use: a file no job was created for,
and a file whose every job ended failed or cancelled two weeks ago. A file a
completed job read stays, since the document cites it as its source. Jobs
are matched by the storage path at the end of their URL, not by rebuilding
the URL: SITE_URL or MEDIA_URL changing must not make every file an orphan.
"""
import hashlib
import logging
import os
from datetime import timedelta

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from django.utils.text import get_valid_filename

# The header may sit anywhere in the first 1,024 bytes (ISO 32000 §7.5.2);
# the window and the search are upload_validation's, so the portal uploads
# and the reviewer's report uploads accept the same files the GPU worker
# reads. upload_validation imports nothing of Django or core.
from core.upload_validation import _PDF_HEADER_WINDOW, _magic_matches

logger = logging.getLogger(__name__)

UPLOAD_DIR = 'report_uploads'
# nginx's client_max_body_size on the site; the page checks the same figure.
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
# A PDF ends '%%EOF'. The standard puts it in the last 1,024 bytes; some
# writers pad after it, so a megabyte is read. A file cut short in the
# download is still caught: the download that stops a megabyte or more
# before the end is the common case.
_TAIL_BYTES = 1024 * 1024
# A file with no job: the request that stored it failed before creating one.
ORPHAN_AFTER = timedelta(days=1)
# A file whose jobs all ended failed or cancelled: long enough to resubmit,
# counted from when the job ended (completed_at), or from its creation for a
# cancelled job, which records no end.
DEAD_JOB_AFTER = timedelta(days=14)


def problem(upload) -> str:
    """Why this upload is refused, or ''. Leaves the file at its start."""
    if not (upload.name or '').lower().endswith('.pdf'):
        return 'report_file must be a PDF'
    if upload.size > MAX_UPLOAD_BYTES:
        return f'report_file is over the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit'
    head = upload.read(_PDF_HEADER_WINDOW)
    upload.seek(max(0, upload.size - _TAIL_BYTES))
    tail = upload.read()
    upload.seek(0)
    if not _magic_matches('.pdf', head):
        return 'report_file must be a PDF'
    if b'%%EOF' not in tail:
        # A download cut short: it would close the flag as processed and
        # then fail on the GPU worker.
        return 'report_file is not a complete PDF (it has no end-of-file marker); download it again'
    return ''


def url_for(path: str) -> str:
    return f"{settings.SITE_URL.rstrip('/')}/{settings.MEDIA_URL.strip('/')}/{path}"


def digest(upload) -> str:
    """The upload's hash, the name of its folder. Reads the whole file, so
    the view computes it before opening its transaction: hashing 100 MB
    under the flag's row lock held every other action on that flag."""
    sha = hashlib.sha256()
    for chunk in upload.chunks():
        sha.update(chunk)
    upload.seek(0)
    return sha.hexdigest()[:32]


def _lock(digest: str) -> None:
    from core.report_queue import _lock_url
    _lock_url(f'report-upload:{digest}')


def _stored_in(folder: str) -> str:
    """The PDF already in this hash folder, as a storage path, or ''."""
    try:
        _, files = default_storage.listdir(folder)
    except OSError:
        return ''
    stored = sorted(f for f in files if f.lower().endswith('.pdf'))
    return f'{folder}/{stored[0]}' if stored else ''


def store(upload, file_digest: str = ''):
    """(storage path, public URL, created). `created` is False when the same
    file is already stored, whatever it was called then. Call inside
    transaction.atomic(): the hash lock lasts until the transaction ends.
    `file_digest`: digest(upload) computed ahead, outside the transaction."""
    file_digest = file_digest or digest(upload)
    _lock(file_digest)
    folder = f'{UPLOAD_DIR}/{file_digest}'
    path = _stored_in(folder)
    if path:
        return path, url_for(path), False
    name = get_valid_filename(os.path.basename(upload.name))[-100:]
    path = default_storage.save(f'{folder}/{name}', upload)
    return path, url_for(path), True


def jobs_for(path: str):
    """The processing jobs whose URL is this stored file."""
    from core.models import DocumentProcessingJob
    return DocumentProcessingJob.objects.filter(url__endswith=f'/{path}')


def discard(path: str) -> bool:
    """Delete a file this request stored and then could not use, unless a
    job holds it meanwhile. Call inside transaction.atomic()."""
    if not path.startswith(f'{UPLOAD_DIR}/'):
        return False
    _lock(path.split('/')[1])
    if jobs_for(path).exists():
        return False
    default_storage.delete(path)
    _remove_if_empty(os.path.dirname(path))
    return True


def _remove_if_empty(folder: str) -> None:
    """A hash folder whose file is gone (FileSystemStorage only)."""
    try:
        dirs, files = default_storage.listdir(folder)
        if not dirs and not files:
            os.rmdir(default_storage.path(folder))
    except (OSError, NotImplementedError):
        pass


def purge_orphans(now=None) -> list:
    """Delete uploads nothing will use; returns the paths removed."""
    now = now or timezone.now()
    removed = []
    try:
        folders, _ = default_storage.listdir(UPLOAD_DIR)
    except OSError:
        return removed
    for folder in folders:
        # Under the folder's hash lock, the one store() takes: the jobs are
        # read only once a resubmission of this file in flight has committed
        # (it revives a failed job to pending, which keeps the file), and
        # the folder is not removed between a store's makedirs and its write.
        with transaction.atomic():
            _lock(folder)
            try:
                _, files = default_storage.listdir(f'{UPLOAD_DIR}/{folder}')
            except OSError:
                continue
            for name in files:
                path = f'{UPLOAD_DIR}/{folder}/{name}'
                jobs = list(jobs_for(path).values_list('status', 'created_at', 'completed_at'))
                if jobs:
                    stale = all(status in ('failed', 'cancelled') and (ended or created) < now - DEAD_JOB_AFTER
                                for status, created, ended in jobs)
                else:
                    stale = default_storage.get_modified_time(path) < now - ORPHAN_AFTER
                if stale:
                    default_storage.delete(path)
                    removed.append(path)
                    logger.info(f"[REPORT-UPLOAD] Removed {path}: "
                                f"{'its jobs all failed or were cancelled' if jobs else 'no job was created for it'}")
            _remove_if_empty(f'{UPLOAD_DIR}/{folder}')
    return removed
