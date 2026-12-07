"""
Whether the GPU worker will download a document's address, for the Technical
Reports page (2026-12-07).

The worker (gpu_worker.py, on the droplet) refuses an address its allowlist
does not cover before it fetches anything: "URL blocked by security policy".
On 2026-12-07 a shortlist row for Oreterra was a Google Drive viewer page,
`drive.google.com/file/d/<id>/view?usp=sharing`: not the company's host, not
a listed document host, and no ".pdf" in its path. It was queued from the
card, would have been refused when a droplet next ran, and its flag would
have sat closed on a job that delivers nothing. The page now says so on the
row, with the way round it: open the link, download the PDF, upload it (an
upload is stored on our own host, which the worker fetches).

Why a mirror and not an import: gpu_worker.py is one file shipped to the
droplet, and importing it opens /var/log/gpu_worker.log and configures the
root logger, which a gunicorn worker must not have done to it. The allow
decision is copied here, and core/tests_gpu_fetch.py compares it with the
worker's own lists and answers: change the worker's allowlist and that test
fails until this file follows.

Only the allow decision is mirrored. The worker's refusals of localhost,
private addresses and DNS rebinding are not: no shortlist row is such an
address, and a wrong "can be fetched" there costs nothing the worker does
not catch.
"""
import re
from urllib.parse import urlparse

# gpu_worker.ALLOWED_URL_DOMAINS
STATIC_DOMAINS = (
    'prismometals.com',
    'radissonmining.com',
    'silverspruceresources.com',
    'astonbayholdings.com',
    'angkorresources.com',
    '1911gold.com',
    'g2goldfields.com',
    'newfoundgold.ca',
    'sedar.com',
    'sedarplus.ca',
    'sec.gov',
    'newswire.ca',
    'globenewswire.com',
    'businesswire.com',
    'prnewswire.com',
    'accesswire.com',
    'newsfilecorp.com',
    'investi.com.au',
    'storage.googleapis.com',
    'blob.core.windows.net',
    'digitaloceanspaces.com',
)

# gpu_worker.ALLOWED_HOST_PATTERNS
HOST_PATTERNS = (
    re.compile(r'(^|\.)s3([.-][a-z0-9-]+)?\.amazonaws\.com$', re.IGNORECASE),
    re.compile(r'(^|\.)cloudfront\.net$', re.IGNORECASE),
    re.compile(r'^pub-[0-9a-f]+\.r2\.dev$', re.IGNORECASE),
    re.compile(r'^cdn\.ploy\.ai$', re.IGNORECASE),
)

# The worker's last resort (is_url_allowed's `allowed_tlds`): any HTTPS
# address on one of these with ".pdf" in its path.
PDF_TLDS = ('.com', '.ca', '.gov', '.io', '.net', '.org', '.co', '.au', '.uk')


def company_domains() -> set:
    """
    The hosts of the active companies' own websites, 'www.' dropped: what
    gpu_worker.load_company_domains loads at the start of a run.
    """
    from core.models import Company

    domains = set()
    for website in (Company.objects.filter(is_active=True).exclude(website__isnull=True)
                    .exclude(website='').values_list('website', flat=True)):
        host = (urlparse(website).hostname or '').lower()
        if host.startswith('www.'):
            host = host[4:]
        # A bare TLD or empty parse would allow far too much.
        if host and '.' in host:
            domains.add(host)
    return domains


def will_fetch(url: str, domains) -> bool:
    """
    True when the worker's allowlist covers this address: a listed document
    host, a tracked company's own site (`domains`, company_domains()), an
    object store or CDN, or any HTTPS address with ".pdf" in its path on a
    common TLD. False for anything else: a viewer page on a file-sharing
    host, a document host we have never listed.
    """
    try:
        parsed = urlparse(url or '')
        host = (parsed.hostname or '').lower()
    except ValueError:
        return False
    if not host or parsed.scheme not in ('http', 'https'):
        return False
    if any(host == domain or host.endswith('.' + domain) for domain in STATIC_DOMAINS):
        return True
    if any(host == domain or host.endswith('.' + domain) for domain in domains):
        return True
    if any(pattern.search(host) for pattern in HOST_PATTERNS):
        return True
    return (parsed.scheme == 'https' and host.endswith(PDF_TLDS)
            and '.pdf' in parsed.path.lower())
