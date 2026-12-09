#!/usr/bin/env python3
"""
GPU Worker for Document Processing

Runs on the GPU droplet and processes heavy document jobs:
1. Connects to main PostgreSQL database
2. Polls for pending DocumentProcessingJob records
3. Processes documents with GPU-accelerated text extraction
4. Writes chunks back to main database and ChromaDB
5. Signals completion when queue is empty

This script is designed to be robust with:
- Graceful error handling and retries
- Health monitoring
- Clean shutdown on empty queue
- Detailed logging for debugging

Security Features:
- URL allowlist prevents SSRF attacks
- File size limits prevent disk exhaustion
- Secure credential loading from environment
"""

import os
import sys
import time
import json
import logging
import tempfile
import hashlib
import signal
import re
import socket
import ipaddress
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
from dataclasses import dataclass
from contextlib import contextmanager
from urllib.parse import urljoin, urlparse

import requests
import psycopg2
from psycopg2.extras import RealDictCursor

# Security: URL allowlist to prevent SSRF attacks
# Only allow downloads from trusted document sources
ALLOWED_URL_DOMAINS = [
    # Mining company websites
    'prismometals.com',
    'radissonmining.com',
    'silverspruceresources.com',
    'astonbayholdings.com',
    'angkorresources.com',
    '1911gold.com',
    'g2goldfields.com',
    'newfoundgold.ca',
    # Mining company document sources
    'sedar.com',
    'sedarplus.ca',
    'sec.gov',
    'newswire.ca',
    'globenewswire.com',
    'businesswire.com',
    'prnewswire.com',
    'accesswire.com',
    'newsfilecorp.com',
    # Company websites are resolved from companies.website at runtime — see
    # load_company_domains() below.
    # Investor-relations platforms that host company documents on the company's
    # behalf. api.investi.com.au alone accounted for 647 blocked jobs (ASX
    # issuers publish their announcements through it).
    'investi.com.au',
    # Cloud storage (for internal uploads).
    'storage.googleapis.com',
    'blob.core.windows.net',
    'digitaloceanspaces.com',
]

# Object-store and CDN hosts, matched by pattern rather than suffix.
#
# The plain 's3.amazonaws.com' entry above never matched the regional endpoints
# companies actually use — 'wp-pelangio-exp-2025.s3.ca-central-1.amazonaws.com'
# does not end in '.s3.amazonaws.com' — so WordPress media buckets were blocked.
# These are public object stores; the SSRF checks that matter (localhost,
# link-local, cloud metadata, private ranges, DNS rebinding) all run before this
# point and still apply.
ALLOWED_HOST_PATTERNS = [
    re.compile(r'(^|\.)s3([.-][a-z0-9-]+)?\.amazonaws\.com$', re.IGNORECASE),
    re.compile(r'(^|\.)cloudfront\.net$', re.IGNORECASE),
    # Cloudflare R2 public buckets (Avino's reports, job 4611): one bucket
    # per pub-<hex id> host, served over HTTPS from Cloudflare.
    re.compile(r'^pub-[0-9a-f]+\.r2\.dev$', re.IGNORECASE),
    # Ploy, a website builder, serves its sites' files from one CDN host;
    # '.ai' is not among the TLDs the HTTPS-PDF fallback below allows, so
    # Mundoro's November 2026 deck (job 9455, 2026-11-30) was refused.
    re.compile(r'^cdn\.ploy\.ai$', re.IGNORECASE),
]

# Security: Maximum file size to prevent disk exhaustion (500 MB)
MAX_FILE_SIZE_BYTES = 500 * 1024 * 1024
# Wait before asking again for a URL that answered with a block page instead
# of the PDF; doubled on the second retry. See download_document.
BLOCK_PAGE_WAIT_S = 45
# The pages a host serves while its bot check runs, by title: the check is
# script a browser runs, so a plain request never gets past it and the job
# fails at once. Same titles as management_scraper._CHALLENGE_TITLE (not
# imported: this file runs on the GPU droplet without the Django tree).
BROWSER_CHECK_TITLE = re.compile(r'(?:robot challenge screen|one moment, please|just a moment)', re.IGNORECASE)

# Hostnames taken from companies.website, loaded once per worker run.
#
# ALLOWED_URL_DOMAINS hardcodes eight mining companies and the comment above it
# promised the rest would be "validated against company domains in DB" — that was
# never implemented, so every other company's own website was rejected. Combined
# with the fallback below, which only admits a URL when ".pdf" appears in the
# path, a presentation hosted at /presentations/deck was unreachable. 662 of
# 1,070 processing-job failures were this: 647 on api.* document hosts and the
# remainder on ordinary company domains.
#
# Fetching from a domain we already store as a company's own website is the same
# trust decision as storing it, so this widens the allowlist without loosening
# the SSRF posture: localhost, metadata endpoints, literal private IPs and DNS
# rebinding are all still rejected before this point.
_COMPANY_DOMAINS: set = set()


def load_company_domains(db) -> int:
    """Populate the company-website allowlist. Returns how many were loaded."""
    global _COMPANY_DOMAINS
    domains = set()
    try:
        with db.cursor() as cur:
            cur.execute(
                "SELECT website FROM companies "
                "WHERE website IS NOT NULL AND website <> '' AND is_active"
            )
            for row in cur.fetchall():
                website = row[0] if isinstance(row, (list, tuple)) else row.get('website')
                if not website:
                    continue
                host = (urlparse(website).hostname or '').lower()
                if host.startswith('www.'):
                    host = host[4:]
                # A bare TLD or empty parse would allow far too much.
                if host and '.' in host:
                    domains.add(host)
    except Exception as exc:
        logger.warning(f"Could not load company domains, falling back to static allowlist: {exc}")
        return 0

    _COMPANY_DOMAINS = domains
    logger.info(f"Loaded {len(domains)} company domains into the URL allowlist")
    return len(domains)


def _matches_company_domain(hostname_lower: str) -> Optional[str]:
    """Return the company domain this hostname belongs to, if any."""
    for domain in _COMPANY_DOMAINS:
        if hostname_lower == domain or hostname_lower.endswith('.' + domain):
            return domain
    return None


def is_private_ip(ip_str: str) -> bool:
    """Check if an IP address is private/internal (IPv4 or IPv6)."""
    try:
        ip = ipaddress.ip_address(ip_str)
        return (
            ip.is_private or
            ip.is_loopback or
            ip.is_link_local or
            ip.is_reserved or
            ip.is_multicast or
            ip.is_unspecified
        )
    except ValueError:
        return True  # Invalid IP - treat as unsafe


def resolve_hostname(hostname: str) -> Optional[str]:
    """Resolve hostname to IP address for DNS rebinding protection."""
    try:
        results = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        if results:
            return results[0][4][0]
    except socket.gaierror:
        pass
    return None


# Cloud metadata endpoints that must be blocked
CLOUD_METADATA_HOSTS = frozenset([
    '169.254.169.254',  # AWS, Azure, DigitalOcean, Oracle
    'metadata.google.internal',
    'metadata.goog',
    'instance-data.ec2.internal',
    '100.100.100.200',  # Alibaba Cloud
])


def is_url_allowed(url: str, resolve_dns: bool = True) -> Tuple[bool, str]:
    """Check if URL is safe to fetch (comprehensive SSRF prevention).

    Security checks:
    1. Valid scheme (http/https only)
    2. Hostname not in blocked list (localhost, metadata endpoints)
    3. IP address not private (all RFC1918 ranges, IPv6 link-local, etc.)
    4. DNS resolution check to prevent DNS rebinding attacks
    5. Domain allowlist for explicit approval

    Args:
        url: The URL to validate
        resolve_dns: If True, resolve DNS and verify IP is public

    Returns:
        Tuple of (is_allowed, reason)
    """
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname

        if not hostname:
            return False, "Invalid URL: no hostname"

        hostname_lower = hostname.lower()

        # Must be http or https
        if parsed.scheme not in ('http', 'https'):
            return False, f"Invalid scheme: {parsed.scheme}"

        # Block localhost variations
        localhost_hosts = {'localhost', 'localhost.localdomain', '127.0.0.1', '::1', '0.0.0.0', '0'}
        if hostname_lower in localhost_hosts:
            return False, "Blocked: localhost access"

        # Block cloud metadata endpoints
        if hostname_lower in CLOUD_METADATA_HOSTS:
            return False, "Blocked: cloud metadata access"

        # Check if hostname is a literal IP address.
        #
        # This must parse the hostname as an IP *first*. is_private_ip() catches
        # the ValueError internally and returns True — "treat an unparseable
        # value as unsafe" is the right call for an IP checker, but it means the
        # function returns True for every ordinary hostname, and the except
        # clause below never fires because nothing propagates. The effect was
        # that every hostname-based URL was rejected as a private IP: 837 of
        # 1,070 processing-job failures were "Blocked: private IP address
        # www.1911gold.com" and similar. security_utils.is_safe_url has the
        # parse and does not have the bug.
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            pass  # Not a literal IP — hostname validation continues below.
        else:
            if is_private_ip(hostname):
                return False, f"Blocked: private IP address {hostname}"

        # Block encoded IP addresses (hex, octal, decimal)
        # e.g., 0x7f.0.0.1, 017700000001, 2130706433
        hex_pattern = re.compile(r'^0x[0-9a-f]+', re.IGNORECASE)
        octal_pattern = re.compile(r'^0[0-7]+$')
        decimal_pattern = re.compile(r'^\d{10,}$')
        if (hex_pattern.match(hostname_lower) or
            octal_pattern.match(hostname_lower) or
            decimal_pattern.match(hostname_lower)):
            return False, f"Blocked: encoded IP address {hostname}"

        # DNS resolution to prevent DNS rebinding attacks
        if resolve_dns:
            resolved_ip = resolve_hostname(hostname)
            if resolved_ip:
                if is_private_ip(resolved_ip):
                    return False, f"Blocked: hostname resolves to private IP: {hostname} -> {resolved_ip}"
                if resolved_ip in CLOUD_METADATA_HOSTS:
                    return False, f"Blocked: hostname resolves to metadata IP: {hostname} -> {resolved_ip}"

        # Check against explicit allowlist
        for allowed_domain in ALLOWED_URL_DOMAINS:
            if hostname_lower == allowed_domain or hostname_lower.endswith('.' + allowed_domain):
                return True, f"Allowed: {allowed_domain}"

        # Check against the company websites we already track.
        matched = _matches_company_domain(hostname_lower)
        if matched:
            return True, f"Allowed: company domain {matched}"

        # Object stores and CDNs that host company documents.
        for pattern in ALLOWED_HOST_PATTERNS:
            if pattern.search(hostname_lower):
                return True, f"Allowed: object store/CDN {hostname}"

        # Allow any HTTPS URL to a .com/.ca/.gov/.io/.net/.org domain with PDF in path
        # This allows company websites we haven't explicitly listed
        allowed_tlds = ('.com', '.ca', '.gov', '.io', '.net', '.org', '.co', '.au', '.uk')
        if parsed.scheme == 'https':
            if any(hostname_lower.endswith(tld) for tld in allowed_tlds):
                if '.pdf' in parsed.path.lower():
                    return True, f"Allowed: HTTPS PDF from {hostname}"

        return False, f"Blocked: {hostname} not in allowlist"

    except Exception as e:
        return False, f"URL validation error: {e}"

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler('/var/log/gpu_worker.log')
    ]
)
logger = logging.getLogger('gpu_worker')

# Suppress noisy loggers
logging.getLogger('urllib3').setLevel(logging.WARNING)
logging.getLogger('httpx').setLevel(logging.WARNING)


@dataclass
class ProcessingJob:
    """Represents a document processing job"""
    id: int
    document_id: int
    document_type: str
    file_url: str
    company_id: int
    company_name: str
    status: str
    created_at: datetime
    metadata: Dict[str, Any]


@dataclass
class ProcessingResult:
    """Result of processing a document"""
    success: bool
    chunks_created: int
    processing_time_seconds: float
    error_message: Optional[str] = None
    pages_processed: int = 0
    characters_extracted: int = 0
    # The document on file this job turned out to hold (find_duplicate_document);
    # nothing was stored for it.
    duplicate_of: Optional[int] = None
    # Added to the completion message (DocumentProcessor.last_note): the
    # worker's log goes with the droplet, the job row stays.
    note: Optional[str] = None


class DatabaseConnection:
    """Manages PostgreSQL connection to main database"""

    def __init__(self):
        self.conn = None
        self.connect()

    def connect(self):
        """Establish database connection"""
        db_config = {
            'host': os.environ.get('DB_HOST', '137.184.168.166'),
            'port': int(os.environ.get('DB_PORT', 5432)),
            'database': os.environ.get('DB_NAME', 'goldventure'),
            'user': os.environ.get('DB_USER', 'goldventure'),
            'password': os.environ.get('DB_PASSWORD', ''),
        }

        logger.info(f"Connecting to database at {db_config['host']}:{db_config['port']}")

        try:
            # Add connection timeout to prevent indefinite hangs
            db_config['connect_timeout'] = 30
            # prefer, not require: the server's `ssl` may be off, and prefer
            # costs nothing while upgrading to TLS the day it is on
            # (audit 2026-10-24).
            db_config['sslmode'] = 'prefer'
            self.conn = psycopg2.connect(**db_config)
            self.conn.autocommit = False
            logger.info("Database connection established")
        except psycopg2.OperationalError as e:
            logger.error(f"Failed to connect to database (timeout or connection refused): {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to connect to database: {e}")
            raise

    def ensure_connected(self):
        """Ensure database connection is alive, reconnect if needed"""
        try:
            with self.conn.cursor() as cur:
                cur.execute("SELECT 1")
        except Exception:
            logger.warning("Database connection lost, reconnecting...")
            self.connect()

    @contextmanager
    def cursor(self):
        """Context manager for database cursor"""
        self.ensure_connected()
        cur = self.conn.cursor(cursor_factory=RealDictCursor)
        try:
            yield cur
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            cur.close()

    def close(self):
        """Close database connection"""
        if self.conn:
            self.conn.close()
            logger.info("Database connection closed")


class BlockedRedirect(Exception):
    """A redirect hop failed is_url_allowed(), or there were too many hops."""


# Redirects are followed by hand so each hop is checked. requests' own
# following ran after the allow-list check, so a permitted host could 302
# the worker at an internal address (audit 2026-10-24).
MAX_REDIRECT_HOPS = 3
REDIRECT_STATUSES = (301, 302, 303, 307, 308)


def resolve_redirect(current_url: str, location: str) -> str:
    """Absolute target of a Location header.

    RFC 7231 allows a relative reference, and IIS/ASP sites send ones with
    no leading slash ("report.pdf", "../files/x.pdf"); the first version
    only handled "/path" and passed the rest to requests.get verbatim,
    which raised MissingSchema past the download loop's handlers (review
    2026-10-31). urljoin resolves every form against the current URL, and
    an absolute Location comes back unchanged."""
    return urljoin(current_url, location.strip())


def get_checking_redirects(url: str, **kwargs) -> requests.Response:
    """requests.get with allow_redirects=False, following up to
    MAX_REDIRECT_HOPS Location hops and re-running is_url_allowed() on each.
    Raises BlockedRedirect when a hop is refused or the chain is too long.
    Other request exceptions propagate as from requests.get."""
    current = url
    for _hop in range(MAX_REDIRECT_HOPS + 1):
        response = requests.get(current, allow_redirects=False, **kwargs)
        if response.status_code not in REDIRECT_STATUSES or not response.headers.get('Location'):
            return response
        target = resolve_redirect(current, response.headers['Location'])
        response.close()
        if _hop == MAX_REDIRECT_HOPS:
            raise BlockedRedirect(f"more than {MAX_REDIRECT_HOPS} redirects (last to {target})")
        is_allowed, reason = is_url_allowed(target)
        if not is_allowed:
            raise BlockedRedirect(f"redirect to {target} blocked: {reason}")
        logger.info(f"Following redirect ({response.status_code}) to {target}")
        current = target
    raise BlockedRedirect(f"more than {MAX_REDIRECT_HOPS} redirects")  # not reached


# Page numbers (2026-12-05) ---------------------------------------------------
#
# A receipt that opens a PDF opens it at the cited page (`#page=N`) when the
# chunk knows its page; until this none did (0 of 456,399 chunks). Docling's
# markdown export carries no page, but each item of its document does
# (`item.prov[0].page_no`, 1-based), and the export writes the items in
# reading order. So each item is found in the markdown by the first letters
# and digits of its text (escapes, entities, list marks and pipes aside):
# every place its opening occurs is a candidate, and the places kept are the
# longest chain that keeps the items' order (one place an item). A forward
# cursor was tried first and lost a deck from its 22nd slide on: a table's
# cells ran longer than its markdown, the cursor passed the next item, and a
# footer repeated on every slide could match a later slide's copy. Each
# markdown line then takes the page of the first item that starts in it
# (else the page of the item before it), and each chunk the page of its
# first line. Every step is fenced: a failure leaves the pages empty and the
# job runs as before. A map that finds under half of the items is not used:
# a wrong page is worse than none.

PAGE_NEEDLE_CHARS = 48
PAGE_MIN_NEEDLE = 6
PAGE_MAX_CANDIDATES = 200   # places one needle may be tried at (a footer on every slide)
PAGE_MIN_MATCHED = 0.5      # share of the items with a needle that must be found

_ENTITY_RE = re.compile(r'&(?:[A-Za-z]+|#\d+|#[xX][0-9A-Fa-f]+);')


def _normalise(text: str) -> str:
    """Letters and digits only, lower case: what an item's text and its
    markdown share whatever the export escaped or marked up."""
    return ''.join(ch.lower() for ch in _ENTITY_RE.sub(' ', text or '') if ch.isalnum())


def _normalised_stream(markdown: str) -> Tuple[str, List[int]]:
    """The markdown's letters and digits, lower case, with each one's offset
    in the markdown. An HTML entity the export wrote (&amp;) counts as none."""
    chars: List[str] = []
    where: List[int] = []
    skip_to = -1
    entities = {m.start(): m.end() for m in _ENTITY_RE.finditer(markdown)}
    for i, ch in enumerate(markdown):
        if i < skip_to:
            continue
        if i in entities:
            skip_to = entities[i]
            continue
        if ch.isalnum():
            for low in ch.lower():
                chars.append(low)
                where.append(i)
    return ''.join(chars), where


# A PDF set in a font that maps its glyphs to no characters has a text layer
# of glyph codes, and Docling reads that layer instead of the page: Pirate
# Gold's Q3 statements and MD&A, Altius's Q1 2025 statements, Northern
# Dynasty's 2026 circular and DFR Gold's two Labola reports were stored as
# runs of digits ("233425 6737825 977101136 ..."), unsearchable, and the
# finalize audits held them (2026-12-08). Over the 6,156 documents on file
# that day those six had under 5% letters among their non-space characters
# and the next lowest 26% (a drill table), so under 10% reads as glyph codes
# and the page is read again with full-page OCR.
GLYPH_LETTER_SHARE = 0.10
GLYPH_MIN_CHARS = 2000
# Full-page OCR of a long document has no time bound the worker controls
# (RapidOCR on a CPU took 258 s for 12 pages; DFR Gold's Labola reports run to
# hundreds), and the stuck-job cleanup fails a job at 4 h. Above this many
# pages the glyph layer is kept and the document left for a supervised run.
GLYPH_OCR_MAX_PAGES = 40


def letter_share(text: Optional[str], min_chars: int = GLYPH_MIN_CHARS) -> Optional[float]:
    """Letters among the text's non-space characters; None for a text
    under `min_chars` of them (GLYPH_MIN_CHARS: too short to judge), or with
    none at all."""
    nonspace = re.sub(r'\s', '', text or '')
    if not nonspace or len(nonspace) < min_chars:
        return None
    return sum(1 for ch in nonspace if ch.isalpha()) / len(nonspace)


def reads_as_glyph_codes(text: Optional[str]) -> bool:
    share = letter_share(text)
    return share is not None and share < GLYPH_LETTER_SHARE


def strip_nul(text: Optional[str]) -> Optional[str]:
    """The text without NUL characters, which a PostgreSQL text column
    refuses (2026-12-07, job 9726). None stays None."""
    return text.replace('\x00', '') if text else text


def docling_page_anchors(document) -> List[Tuple[str, int]]:
    """(opening text, page) for each body item of a Docling document that
    has a page, in reading order. A table's opening text is its first row,
    cell by cell, as the export writes the grid."""
    anchors: List[Tuple[str, int]] = []
    for item, _level in document.iterate_items():
        prov = getattr(item, 'prov', None) or []
        page = getattr(prov[0], 'page_no', None) if prov else None
        if not isinstance(page, int) or page < 1:
            continue
        text = getattr(item, 'text', None)
        if isinstance(text, str) and text.strip():
            anchors.append((text, page))
            continue
        data = getattr(item, 'data', None)
        grid = getattr(data, 'grid', None) if data is not None else None
        if grid:
            first_row = ' '.join(getattr(cell, 'text', '') or '' for cell in grid[0])
            if first_row.strip():
                anchors.append((first_row, page))
    return anchors


def markdown_line_pages(markdown: str,
                        anchors: List[Tuple[str, int]]) -> Optional[List[Optional[int]]]:
    """The page of each line of `markdown.split('\\n')`, or None when the
    items could not be found in it well enough to trust."""
    if not markdown or not anchors:
        return None
    import bisect
    stream, where = _normalised_stream(markdown)
    # Longest chain of (item, place) with items and places both increasing:
    # patience sorting, an item's places taken from the last to the first so
    # that two places of one item never chain.
    tail_pos: List[int] = []    # smallest last place of a chain of each length
    tail_node: List[int] = []   # that chain's last node
    nodes: List[Tuple[int, int, int]] = []  # (place, page, parent node or -1)
    eligible = 0
    for needle_text, page in anchors:
        needle = _normalise(needle_text)[:PAGE_NEEDLE_CHARS]
        if len(needle) < PAGE_MIN_NEEDLE:
            continue
        eligible += 1
        places, at = [], stream.find(needle)
        while at >= 0 and len(places) < PAGE_MAX_CANDIDATES:
            places.append(at)
            at = stream.find(needle, at + 1)
        for pos in reversed(places):
            k = bisect.bisect_left(tail_pos, pos)
            nodes.append((pos, page, tail_node[k - 1] if k else -1))
            if k == len(tail_pos):
                tail_pos.append(pos)
                tail_node.append(len(nodes) - 1)
            else:
                tail_pos[k] = pos
                tail_node[k] = len(nodes) - 1
    found: List[Tuple[int, int]] = []  # (markdown offset, page), increasing
    node = tail_node[-1] if tail_node else -1
    while node >= 0:
        pos, page, node = nodes[node]
        found.append((where[pos], page))
    found.reverse()
    if not found or len(found) < PAGE_MIN_MATCHED * eligible:
        logger.warning(f"Page map not used: {len(found)} of {eligible} items found in the markdown")
        return None
    logger.info(f"Page map: {len(found)} of {eligible} items found in the markdown")

    pages: List[Optional[int]] = []
    offset, k, current = 0, 0, None
    for line in markdown.split('\n'):
        end = offset + len(line) + 1
        first_here = None
        while k < len(found) and found[k][0] < end:
            if first_here is None:
                first_here = found[k][1]
            current = found[k][1]
            k += 1
        pages.append(first_here if first_here is not None else current)
        offset = end
    # Lines before the first item found (a cover's stray marks) take its page.
    first_page = found[0][1]
    return [p if p is not None else first_page for p in pages]


class _Line(str):
    """A markdown line that remembers its index. The structured chunker
    handles it as the plain string it is (joins give plain strings), so the
    chunk texts are exactly what they were; `_emit` reads the index of the
    first real line of a chunk for its page."""

    def __new__(cls, value: str, index: int):
        obj = super().__new__(cls, value)
        obj.index = index
        return obj


def assign_chunk_pages(text: str, chunks: List[Dict],
                       line_pages: Optional[List[Optional[int]]]) -> int:
    """Set each chunk's `page_number` from the page of its first line: the
    structured chunker gives that line (`first_line`), the word chunker its
    first word (`start_word`). Returns how many chunks got a page; never
    raises."""
    try:
        if not chunks or not line_pages:
            return 0
        lines = text.split('\n')
        if len(lines) != len(line_pages):
            logger.warning(f"Page map not used: {len(line_pages)} pages for {len(lines)} lines")
            return 0
        line_starts, offset = [], 0
        for line in lines:
            line_starts.append(offset)
            offset += len(line) + 1
        word_starts = None
        import bisect
        given = 0
        for chunk in chunks:
            index = chunk.get('first_line')
            if index is None and 'first_line' not in chunk and chunk.get('start_word') is not None:
                if word_starts is None:
                    word_starts = [m.start() for m in re.finditer(r'\S+', text)]
                    if len(word_starts) != len(text.split()):
                        logger.warning("Page map not used: the words of the text do not line up")
                        return 0
                start = chunk['start_word']
                if 0 <= start < len(word_starts):
                    index = bisect.bisect_right(line_starts, word_starts[start]) - 1
            page = line_pages[index] if isinstance(index, int) and 0 <= index < len(line_pages) else None
            chunk['page_number'] = page
            given += page is not None
        return given
    except Exception as e:  # pages are a nicety; the job goes on without them
        logger.warning(f"Chunk pages not assigned: {e}")
        for chunk in chunks or []:
            chunk['page_number'] = None
        return 0


class DocumentProcessor:
    """Handles GPU-accelerated document processing with Docling"""

    def __init__(self):
        self.docling_converter = None
        # The page of each line of the last extracted text, or None
        # (markdown_line_pages); set by extract_text.
        self.last_line_pages: Optional[List[Optional[int]]] = None
        # What the job's completion message should add about the last
        # extraction (a glyph layer left for a supervised run), or None.
        self.last_note: Optional[str] = None

    def download_document(self, url: str, max_retries: int = 3) -> Tuple[Optional[Path], Optional[str]]:
        """Download document from URL to temporary file.

        Security features:
        - URL allowlist validation (SSRF prevention)
        - File size limit (disk exhaustion prevention)
        - Retry with exponential backoff for transient failures
        """
        # Security: Validate URL against allowlist (do this before any retries)
        is_allowed, reason = is_url_allowed(url)
        if not is_allowed:
            error_msg = f"URL blocked by security policy: {reason}"
            logger.warning(error_msg)
            return None, error_msg

        logger.info(f"Downloading document from {url} ({reason})")

        # Use headers to appear as a browser (some sites block bots)
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        }

        # Retry with exponential backoff for transient network failures.
        # A bot shield answering 200 with its block page in place of the PDF
        # (SEDAR+ is behind Radware: 13 jobs in a row did that in 3 s on
        # 2026-10-06, each "downloaded" in 0.3 s and then failed in docling)
        # is retried too, after a longer wait, since the block lifts within
        # a minute. A page that needs a browser (SiteGround's sgcaptcha,
        # HTTP 202) never clears, and fails with a message that says so.
        for attempt in range(max_retries):
            try:
                # Shorter timeout per attempt (60s), with retries for resilience
                timeout = 60 if attempt < max_retries - 1 else 120  # Last attempt gets longer timeout
                response = get_checking_redirects(url, timeout=timeout, stream=True, headers=headers)
                response.raise_for_status()
            except BlockedRedirect as e:
                error_msg = f"URL blocked by security policy: {e}"
                logger.warning(error_msg)
                return None, error_msg
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                if attempt < max_retries - 1:
                    wait_time = (2 ** attempt) + (time.time() % 1)  # Exponential backoff with jitter
                    logger.warning(f"Download attempt {attempt + 1} failed: {e}. Retrying in {wait_time:.1f}s...")
                    time.sleep(wait_time)
                    continue
                error_msg = f"Download failed after {max_retries} attempts: {e}"
                logger.error(error_msg)
                return None, error_msg
            except requests.exceptions.HTTPError as e:
                # Don't retry HTTP errors (4xx, 5xx) - they're usually permanent
                error_msg = f"HTTP error downloading document: {e.response.status_code} - {e}"
                logger.error(error_msg)
                return None, error_msg

            path, error_msg, blocked = self._save_response(response)
            if not blocked:
                return path, error_msg
            if blocked == 'final':
                # A page that needs a browser never clears; two more
                # downloads and 135 s of sleeps on the droplet would buy
                # nothing (13 such jobs would hold it half an hour).
                error_msg = (f"The site answered with a page instead of the PDF "
                             f"(HTTP {response.status_code}, a browser check): {error_msg}")
                logger.error(error_msg)
                return None, error_msg
            if attempt < max_retries - 1:
                wait_time = BLOCK_PAGE_WAIT_S * (attempt + 1)
                logger.warning(f"Download attempt {attempt + 1} got a page instead of a PDF "
                               f"(HTTP {response.status_code}): {error_msg}. Retrying in {wait_time}s...")
                time.sleep(wait_time)
                continue
            error_msg = (f"The site answered with a page instead of the PDF on {max_retries} attempts "
                         f"(HTTP {response.status_code}, bot protection?): {error_msg}")
            logger.error(error_msg)
            return None, error_msg

    def _save_response(self, response) -> Tuple[Optional[Path], Optional[str], str]:
        """Write the response body to a temp file: (path, error, blocked).
        `blocked` is '' for a PDF, 'retry' for a block page that may lift
        (Radware's), 'final' for a browser check that never will (SiteGround's
        sgcaptcha answers HTTP 202, Cloudflare's 'Just a moment' and the
        'One moment, please' loader by their titles); the page's title is in
        `error`."""
        try:
            # Security: Check content-length header if available
            content_length = response.headers.get('content-length')
            if content_length and int(content_length) > MAX_FILE_SIZE_BYTES:
                error_msg = f"File too large: {int(content_length) / 1024 / 1024:.1f} MB exceeds {MAX_FILE_SIZE_BYTES / 1024 / 1024:.0f} MB limit"
                logger.warning(error_msg)
                return None, error_msg, False

            temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.pdf')
            total_size = 0
            head = b''

            for chunk in response.iter_content(chunk_size=8192):
                if total_size == 0:
                    head = chunk
                temp_file.write(chunk)
                total_size += len(chunk)

                # Security: Enforce size limit during download
                if total_size > MAX_FILE_SIZE_BYTES:
                    temp_file.close()
                    os.unlink(temp_file.name)
                    error_msg = f"Download aborted: exceeded {MAX_FILE_SIZE_BYTES / 1024 / 1024:.0f} MB limit"
                    logger.warning(error_msg)
                    return None, error_msg, False

            temp_file.close()
            if total_size == 0:
                os.unlink(temp_file.name)
                return None, "empty response body", ''
            # The PDF header may sit up to 1,024 bytes in (a BOM, a comment,
            # junk a server prepends); readers accept that and docling parsed
            # such files before this check existed.
            if b'%PDF' not in head[:1024]:
                os.unlink(temp_file.name)
                title = re.search(rb'<title[^>]*>(.*?)</title>', head, re.IGNORECASE | re.DOTALL)
                title_text = title.group(1).decode('utf-8', 'replace').strip()[:80] if title else ''
                what = title_text or response.headers.get('content-type', 'unknown type')
                final = response.status_code == 202 or bool(BROWSER_CHECK_TITLE.search(title_text))
                return None, f"{total_size} bytes, {what!r}", 'final' if final else 'retry'
            logger.info(f"Downloaded {total_size / 1024 / 1024:.2f} MB to {temp_file.name}")

            return Path(temp_file.name), None, ''

        except Exception as e:
            error_msg = f"Failed to process download: {e}"
            logger.error(error_msg)
            return None, error_msg, ''

    def extract_text(self, file_path: Path) -> Tuple[Optional[str], int, Optional[str]]:
        """Extract text from PDF using Docling (with OCR support for image-based PDFs)"""
        self.last_line_pages = None
        self.last_note = None
        try:
            from docling.document_converter import DocumentConverter, PdfFormatOption
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions

            logger.info(f"Extracting text from {file_path} using Docling")
            start_time = time.time()

            def convert(force_ocr: bool):
                # OCR on for image-based PDFs; forced over every page when
                # the text layer is glyph codes (reads_as_glyph_codes).
                pipeline_options = PdfPipelineOptions(
                    do_ocr=True,
                    do_table_structure=True  # Extract table structure
                )
                if force_ocr:
                    pipeline_options.ocr_options.force_full_page_ocr = True
                converter = DocumentConverter(
                    format_options={
                        InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
                    }
                )
                converted = converter.convert(str(file_path))
                # Get markdown text (best for preserving structure). PostgreSQL
                # refuses a NUL in a text column ("A string literal cannot contain
                # NUL (0x00) characters"): MetalSource's deck, job 9726 of
                # 2026-12-07, carried some and failed at the insert. Removing them
                # here, before the page map, keeps the line count the map reads.
                return converted, strip_nul(converted.document.export_to_markdown())

            result, text = convert(False)
            first_pages = len(getattr(result.document, 'pages', None) or ())
            if reads_as_glyph_codes(text) and first_pages > GLYPH_OCR_MAX_PAGES:
                logger.warning(f"[GLYPH] {file_path.name}: {letter_share(text):.0%} letters, a text layer "
                               f"of glyph codes; full-page OCR left for a supervised run ({first_pages} pages)")
                self.last_note = (f'text layer of glyph codes; full-page OCR left for a supervised run '
                                  f'({first_pages} pages)')
            elif reads_as_glyph_codes(text):
                logger.warning(f"[GLYPH] {file_path.name}: {letter_share(text):.0%} letters, a text layer "
                               f"of glyph codes; converting again with full-page OCR")
                try:
                    ocr_result, ocr_text = convert(True)
                    # Judged with no length floor: a short OCR text that
                    # reads as words still beats a layer of digit runs.
                    ocr_share = letter_share(ocr_text, min_chars=1)
                    if ocr_share is not None and ocr_share >= GLYPH_LETTER_SHARE and ocr_share > letter_share(text):
                        logger.info(f"[GLYPH] {file_path.name}: full-page OCR read {ocr_share:.0%} "
                                    f"letters; that text is kept")
                        result, text = ocr_result, ocr_text
                    else:
                        logger.warning(f"[GLYPH] {file_path.name}: full-page OCR did not read better; "
                                       f"the text layer is kept")
                except Exception as e:  # the first text is still a text
                    logger.warning(f"[GLYPH] {file_path.name}: full-page OCR failed: {e}")

            # Count pages from the document
            pages = len(result.document.pages) if hasattr(result.document, "pages") else 1

            try:
                self.last_line_pages = markdown_line_pages(text, docling_page_anchors(result.document))
            except Exception as e:  # the text matters more than its pages
                logger.warning(f"Page map failed: {e}")
                self.last_line_pages = None

            elapsed = time.time() - start_time
            logger.info(f"Extracted {len(text)} characters from {pages} pages in {elapsed:.1f}s (Docling with OCR)")

            return text, pages, None

        except Exception as e:
            error_msg = f"Text extraction failed: {e}"
            logger.error(error_msg)
            import traceback
            logger.error(traceback.format_exc())
            return None, 0, error_msg


    def chunk_text(self, text: str, chunk_size: int = 512, overlap: int = 50) -> List[Dict]:
        """Split text into overlapping chunks"""
        if not text:
            return []

        # Simple word-based chunking
        words = text.split()
        chunks = []
        start = 0

        while start < len(words):
            end = min(start + chunk_size, len(words))
            chunk_words = words[start:end]
            chunk_text = ' '.join(chunk_words)

            chunks.append({
                'text': chunk_text,
                'start_word': start,
                'end_word': end,
                'word_count': len(chunk_words)
            })

            # Move start position with overlap
            start = end - overlap if end < len(words) else end

        logger.info(f"Created {len(chunks)} chunks from {len(words)} words")
        return chunks

    # Structure-aware chunking for financial filings ----------------------
    #
    # The word-window chunker above throws away every newline and cuts
    # wherever 512 words land, which for a financial statement means a
    # balance sheet split mid-table with its column headers in one chunk and
    # its totals in the next. Docling exports headings as '## ...' lines and
    # tables as pipe rows, so this chunker splits at headings, keeps a table
    # whole where it fits (and repeats the header row where it must split),
    # preserves line breaks, and records the governing heading as the
    # chunk's section_title — which the main server's section classifier
    # then reads to label balance sheet / cash flow / MD&A liquidity ranges.

    _HEADING_RE = re.compile(r'^\s{0,3}#{1,6}\s+\S')
    _TABLE_ROW_RE = re.compile(r'^\s*\|')

    def chunk_markdown_structured(self, text: str, max_words: int = 450,
                                  overlap_words: int = 40,
                                  max_table_words: int = 900) -> List[Dict]:
        """Split markdown into heading-aligned, table-preserving chunks."""
        if not text:
            return []

        # 1. Blocks: one per heading. Each line keeps its index (_Line) so a
        # chunk can name the page of its first line; the texts are unchanged.
        blocks: List[Tuple[str, List[str]]] = []
        heading, lines = '', []
        for index, raw_line in enumerate(text.split('\n')):
            line = _Line(raw_line, index)
            if self._HEADING_RE.match(line):
                if lines:
                    blocks.append((heading, lines))
                heading = re.sub(r'^\s*#{1,6}\s*', '', line).strip()[:500]
                lines = [line]
            else:
                lines.append(line)
        if lines:
            blocks.append((heading, lines))

        # 2. Units within a block: a table is one unit, each other line is one.
        def _units(block_lines: List[str]) -> List[Tuple[str, List[str]]]:
            units, table = [], []
            for line in block_lines:
                if self._TABLE_ROW_RE.match(line):
                    table.append(line)
                    continue
                if table:
                    units.append(('table', table))
                    table = []
                if line.strip():
                    units.append(('text', [line]))
            if table:
                units.append(('table', table))
            return units

        def _wc(seq: List[str]) -> int:
            return sum(len(l.split()) for l in seq)

        # A comparative-period financial table's second row often names the
        # columns ("| | June 30, 2026 | December 31, 2025 |") with no
        # markdown separator row between it and the first — Docling doesn't
        # always emit one. Without also detecting that case, only the first
        # row was kept as a header and every split part after the first lost
        # which period its numbers belonged to. A row is body data, not a
        # label, when it carries amount-shaped numbers: thousands-grouped,
        # parenthesized-negative, or two-decimal.
        money_shaped = re.compile(r'\d{1,3}(?:,\d{3})+|\(\d[\d,]*\)|\d+\.\d{2}\b')

        def _split_table(rows: List[str]) -> List[List[str]]:
            """Split a long table into parts, each repeating the header rows."""
            second_is_label = len(rows) > 2 and not money_shaped.search(rows[1])
            header = rows[:2] if second_is_label else rows[:1]
            # A later part's repeated header is a copy, not its first line:
            # plain strings, so the part's page is its first body row's.
            repeated = [str(h) for h in header]
            body = rows[len(header):]
            parts, part = [], []
            for row in body:
                if part and _wc(header) + _wc(part) + len(row.split()) > max_table_words:
                    parts.append((header if not parts else repeated) + part)
                    part = []
                part.append(row)
            if part:
                parts.append((header if not parts else repeated) + part)
            return parts or [rows]

        # 3. Pack units into chunks.
        chunks: List[Dict] = []
        cursor = 0

        def _emit(section_title: str, chunk_lines: List[str]):
            nonlocal cursor
            body = '\n'.join(chunk_lines).strip()
            if not body:
                return
            wc = len(body.split())
            chunks.append({
                'text': body,
                'section_title': section_title,
                'word_count': wc,
                'start_word': cursor,
                'end_word': cursor + wc,
                # Index of the chunk's first line of the document (not a
                # "(continued)" heading or an overlap tail), for its page.
                'first_line': next((l.index for l in chunk_lines if isinstance(l, _Line)), None),
            })
            cursor += wc

        # A chunk holding only a heading and a caption is not worth a vector;
        # below this many words the next unit is appended even if the pair
        # then exceeds max_words.
        min_words = 60

        def _continuation(prev: List[str], with_tail: bool) -> List[str]:
            """Opening lines for the next chunk of the same section."""
            lines = [f'## {heading} (continued)'] if heading else []
            if with_tail:
                prose = ' '.join(l for l in prev if not l.lstrip().startswith('#')).split()
                if prose:
                    lines.append(' '.join(prose[-overlap_words:]))
            return lines

        for heading, block_lines in blocks:
            current: List[str] = []
            current_wc = 0  # running total; avoids re-splitting/re-counting
                            # `current` on every appended line-unit (O(k) not O(k^2))
            block_first_chunk = len(chunks)
            for kind, unit_lines in _units(block_lines):
                pieces = [unit_lines]
                if kind == 'table' and _wc(unit_lines) > max_table_words:
                    pieces = _split_table(unit_lines)
                for piece in pieces:
                    piece_wc = _wc(piece)
                    # A single oversized paragraph is split by a sliding
                    # window. Whatever is pending goes out first if it is a
                    # real chunk; a tiny leftover rides along with the first
                    # window, which is shortened to make room. The window
                    # never emits a final piece that is only the overlap.
                    if kind == 'text' and piece_wc > max_words:
                        words = ' '.join(piece).split()
                        if current and current_wc >= min_words:
                            _emit(heading, current)
                            current = _continuation([], False)
                        lead = current
                        if not lead and heading:
                            lead = ([f'## {heading}'] if len(chunks) == block_first_chunk
                                    else _continuation([], False))
                        start = 0
                        paragraph_line = getattr(piece[0], 'index', None)
                        while start < len(words):
                            room = max(max_words - _wc(lead), max_words // 2)
                            window = ' '.join(words[start:start + room])
                            if paragraph_line is not None:
                                window = _Line(window, paragraph_line)
                            _emit(heading, lead + [window])
                            if start + room >= len(words):
                                break
                            start += room - overlap_words
                            if len(words) - start <= overlap_words:
                                break
                            lead = _continuation([], False)
                        current = []
                        current_wc = 0
                        continue
                    if current and current_wc >= min_words and current_wc + piece_wc > max_words:
                        # Tables get the heading only — their header row is
                        # repeated by _split_table; prose also carries a short
                        # tail of what came before.
                        nxt = _continuation(current, with_tail=(kind == 'text'))
                        _emit(heading, current)
                        current = nxt
                        current_wc = _wc(current)
                    current.extend(piece)
                    current_wc += piece_wc
            if current:
                _emit(heading, current)

        logger.info(f"Created {len(chunks)} structured chunks across {len(blocks)} sections")
        return chunks

    def cleanup(self, file_path: Path):
        """Clean up temporary files"""
        try:
            if file_path and file_path.exists():
                file_path.unlink()
                logger.debug(f"Cleaned up {file_path}")
        except Exception as e:
            logger.warning(f"Failed to clean up {file_path}: {e}")


class GPUWorker:
    """Main GPU worker that processes document jobs"""

    # Configuration
    POLL_INTERVAL = 10  # seconds between queue checks
    MAX_RETRIES = 3
    RETRY_DELAY = 30  # seconds
    IDLE_SHUTDOWN_AFTER = 300  # seconds of empty queue before shutdown

    # Job types this worker handles.
    # 'company_scrape' removed: the orchestrator no longer creates these
    # (HTTP/BeautifulSoup needs no GPU), and the worker-side handler was
    # broken end-to-end — it iterated crawl_news_releases()'s 2-tuple return,
    # imported a `core` package that does not exist on the droplet, and used
    # ON CONFLICT targets with no matching unique constraints. A stray legacy
    # job would burn a full billed crawl and fail 100% of the time.
    SUPPORTED_JOB_TYPES = ['ni43101', 'pea', 'presentation', 'fact_sheet', 'news_release',
                           'financial_statement', 'mda', 'annual_report', 'info_circular']

    # Financial filings (core/tasks_financials.py) get the structure-aware
    # chunker and a Document row typed and dated from the catalogue.
    FINANCIAL_JOB_TYPES = ['financial_statement', 'mda', 'annual_report']
    # Information circulars (core/tasks_circulars.py) also keep their
    # headings and tables (the summary compensation table stays whole), and
    # their Document is dated and titled from the catalogue.
    CIRCULAR_JOB_TYPES = ['info_circular']
    JOB_TO_DOCUMENT_TYPE = {
        'financial_statement': 'financial_stmt',
        'mda': 'mda',
        'annual_report': 'annual_report',
        'info_circular': 'info_circular',
    }

    # A technical report reached under a second address (a SEDAR+ link, an
    # upload, the company's PDF, another host or folder of the same site) was
    # stored again: 14 copies of 13 reports were removed on 2026-11-24. The
    # hunt and discovery know a document only by its URL. A new technical
    # document whose chunk count and opening chunk are those of a document
    # the company already has is that document: the job is attached to it and
    # nothing is stored. The same test as the morning ingestion audit's
    # (`_technical_review_reasons` in core/tasks.py), which only lists such a
    # twin for review. Technical types only: a deck or a filing updated with
    # new figures can keep its cover and length.
    TECHNICAL_DOCUMENT_TYPES = ('ni43101', 'pea', 'technical_report')
    # A circular linked from the AGM page and again from the filings page is
    # one circular. Compared only with the company's other circulars: each
    # year's opens on its own meeting date, so two years never match.
    CIRCULAR_DOCUMENT_TYPES = ('info_circular',)
    DUPLICATE_MIN_TEXT_CHARS = 200          # tasks._AUDIT_MIN_TEXT_CHARS
    IMAGE_MARKER = re.compile(r'<!--\s*image\s*-->')

    def __init__(self):
        self.db = DatabaseConnection()
        self.processor = DocumentProcessor()
        self.running = True
        self.idle_since: Optional[datetime] = None
        self.jobs_processed = 0
        self.total_processing_time = 0

        # Setup signal handlers for graceful shutdown
        signal.signal(signal.SIGTERM, self._handle_shutdown)
        signal.signal(signal.SIGINT, self._handle_shutdown)

    def _handle_shutdown(self, signum, frame):
        """Handle shutdown signal"""
        logger.info(f"Received shutdown signal {signum}, finishing current job...")
        self.running = False

    def get_pending_job(self) -> Optional[ProcessingJob]:
        """Fetch next pending job from queue.

        The claim (status -> 'processing') happens in the SAME statement as
        the SKIP LOCKED selection. Selecting first and updating in a later
        transaction released the row lock while the job was still 'pending',
        so any second consumer could claim the same job in the gap.
        """
        with self.db.cursor() as cur:
            cur.execute("""
                UPDATE document_processing_jobs
                SET status = 'processing',
                    started_at = NOW(),
                    progress_message = 'Processing with GPU worker'
                WHERE id = (
                    SELECT dpj.id
                    FROM document_processing_jobs dpj
                    WHERE dpj.status = 'pending'
                    AND dpj.document_type = ANY(%s)
                    ORDER BY dpj.created_at ASC
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING
                    id,
                    document_id,
                    document_type,
                    status,
                    created_at,
                    url as file_url,
                    company_name
            """, (self.SUPPORTED_JOB_TYPES,))

            row = cur.fetchone()
            if not row:
                return None

            # Get company_id from documents table if document_id exists
            company_id = None
            if row['document_id']:
                cur.execute("""
                    SELECT company_id FROM documents WHERE id = %s
                """, (row['document_id'],))
                doc_row = cur.fetchone()
                if doc_row:
                    company_id = doc_row['company_id']

            return ProcessingJob(
                id=row['id'],
                document_id=row['document_id'],
                document_type=row['document_type'],
                file_url=row['file_url'],
                company_id=company_id,
                company_name=row['company_name'],
                status=row['status'],
                created_at=row['created_at'],
                metadata={}
            )

    def update_job_status(self, job_id: int, status: str,
                          error_message: Optional[str] = None,
                          result: Optional[ProcessingResult] = None):
        """Update job status in database"""
        with self.db.cursor() as cur:
            if status == 'processing':
                cur.execute("""
                    UPDATE document_processing_jobs
                    SET status = %s,
                        started_at = NOW(),
                        progress_message = 'Processing with GPU worker'
                    WHERE id = %s
                """, (status, job_id))
            elif status == 'completed':
                chunks_created = result.chunks_created if result else 0
                processing_time = result.processing_time_seconds if result else 0
                message = 'Completed by GPU worker'
                if result and result.duplicate_of:
                    message = (f'Completed by GPU worker: the same report as document '
                               f'{result.duplicate_of}, nothing stored')
                elif result and result.note:
                    message = f'Completed by GPU worker: {result.note}'
                cur.execute("""
                    UPDATE document_processing_jobs
                    SET status = %s,
                        completed_at = NOW(),
                        chunks_created = %s,
                        processing_time_seconds = %s,
                        progress_message = %s
                    WHERE id = %s
                """, (status, chunks_created, int(processing_time), message, job_id))
            elif status == 'failed':
                cur.execute("""
                    UPDATE document_processing_jobs
                    SET status = %s,
                        completed_at = NOW(),
                        error_message = %s,
                        progress_message = 'Failed'
                    WHERE id = %s
                """, (status, error_message or 'Unknown error', job_id))
            else:
                cur.execute("""
                    UPDATE document_processing_jobs
                    SET status = %s,
                        progress_message = %s
                    WHERE id = %s
                """, (status, f'Status: {status}', job_id))

            logger.info(f"Updated job {job_id} status to {status}")

    @staticmethod
    def _resolve_company_id(cur, job: 'ProcessingJob') -> Optional[int]:
        """
        Find the company a job belongs to.

        job.company_name comes from scraped page titles, so it is frequently
        decorated — "AuMEGA Metals • ASX:AAM", "SEGO Resources (TSX-V",
        occasionally a marketing tagline. An exact-match lookup failed for 451
        of the 1,139 jobs without a document_id, and a job that cannot resolve
        its company downloads and processes the PDF, then throws away the result
        with "Cannot store chunks". So the URL is tried first: the host a
        document is served from is far more reliable than a scraped title.
        """
        # 1. The document's own host, matched against companies.website.
        host = (urlparse(job.file_url).hostname or '').lower()
        if host.startswith('www.'):
            host = host[4:]
        if host and '.' in host:
            cur.execute(
                """
                SELECT id FROM companies
                WHERE website <> '' AND is_active
                  AND (
                    lower(regexp_replace(website, '^https?://(www\\.)?([^/:]+).*', '\\2')) = %s
                    OR %s LIKE '%%.' || lower(regexp_replace(website, '^https?://(www\\.)?([^/:]+).*', '\\2'))
                  )
                ORDER BY length(website)
                LIMIT 1
                """,
                (host, host),
            )
            row = cur.fetchone()
            if row:
                return row['id']

        name = (job.company_name or '').strip()
        if not name:
            return None

        # 2. Exact name.
        cur.execute("SELECT id FROM companies WHERE name = %s LIMIT 1", (name,))
        row = cur.fetchone()
        if row:
            return row['id']

        # 3. Name with scraped decoration stripped — everything from the first
        #    bullet, pipe, or opening bracket onwards.
        stripped = re.split(r'\s*[•|(\[]', name)[0].strip().rstrip(',-–—')
        if stripped and stripped != name:
            cur.execute(
                "SELECT id FROM companies WHERE lower(name) = lower(%s) LIMIT 1",
                (stripped,),
            )
            row = cur.fetchone()
            if row:
                return row['id']

        # 4. Case-insensitive prefix, but only when it resolves to exactly one
        #    company — a loose match that hits several is worse than none,
        #    because it files the document under the wrong issuer.
        probe = stripped or name
        if len(probe) >= 6:
            cur.execute(
                "SELECT id FROM companies WHERE lower(name) LIKE lower(%s) || '%%' LIMIT 2",
                (probe,),
            )
            rows = cur.fetchall()
            if len(rows) == 1:
                return rows[0]['id']

        return None

    @classmethod
    def _opening(cls, text: str) -> str:
        return ' '.join((text or '').split())

    def _duplicate_group(self, document_type: str):
        """The document types a new document of this type is compared with,
        or None for a type that is never checked."""
        for group in (self.TECHNICAL_DOCUMENT_TYPES, self.CIRCULAR_DOCUMENT_TYPES):
            if document_type in group:
                return group
        return None

    def find_duplicate_document(self, cur, company_id: int, document_type: str,
                                chunks: List[Dict]) -> Optional[int]:
        """The company's document of the same group (technical, or circular)
        with this many chunks and this opening chunk (whitespace aside),
        oldest first; else None."""
        group = self._duplicate_group(document_type)
        if group is None or not chunks:
            return None
        opening = self._opening(chunks[0]['text'])
        if len(self.IMAGE_MARKER.sub('', opening).strip()) < self.DUPLICATE_MIN_TEXT_CHARS:
            return None     # an image-only opening says nothing about the file
        cur.execute("""
            SELECT d.id, c.text
            FROM documents d
            JOIN document_chunks c ON c.document_id = d.id AND c.chunk_index = 0
            WHERE d.company_id = %s
              AND d.document_type = ANY(%s)
              AND (SELECT count(*) FROM document_chunks x WHERE x.document_id = d.id) = %s
            ORDER BY d.id
        """, (company_id, list(group), len(chunks)))
        for row in cur.fetchall():
            if self._opening(row['text']) == opening:
                return row['id']
        return None

    def attach_to_duplicate(self, job: ProcessingJob, chunks: List[Dict]) -> Optional[int]:
        """When a new job's chunks are a document already on file, point the
        job at that document and return its id; else None. Report flags on
        the job then lead to the document on file, and the job's URL stays
        known to the hunt, so it is not queued again."""
        if job.document_id:
            return None     # reprocessing a document on file
        document_type = self.JOB_TO_DOCUMENT_TYPE.get(job.document_type, job.document_type)
        if self._duplicate_group(document_type) is None:
            return None
        with self.db.cursor() as cur:
            company_id = self._resolve_company_id(cur, job)
            if not company_id:
                return None
            duplicate = self.find_duplicate_document(cur, company_id, document_type, chunks)
            if duplicate:
                cur.execute("UPDATE document_processing_jobs SET document_id = %s WHERE id = %s",
                            (duplicate, job.id))
                logger.info(f"Job {job.id}: the same report as document {duplicate} "
                            f"({len(chunks)} chunks, same opening); attached, nothing stored "
                            f"(url={job.file_url})")
        return duplicate

    def ensure_document_record(self, job: ProcessingJob) -> int:
        """Create document record if it doesn't exist, return document_id"""
        if job.document_id:
            return job.document_id

        with self.db.cursor() as cur:
            company_id = self._resolve_company_id(cur, job)

            if not company_id:
                logger.warning(
                    f"Could not resolve a company for job {job.id} "
                    f"(name={job.company_name!r}, url={job.file_url!r}) — "
                    "skipping document creation"
                )
                return None

            # Extract title from URL
            title = job.file_url.split('/')[-1].replace('.pdf', '').replace('-', ' ').replace('_', ' ')
            document_type = self.JOB_TO_DOCUMENT_TYPE.get(job.document_type, job.document_type)

            # A financial filing was catalogued before it was queued, so its
            # period end and kind are known: the Document is dated from the
            # catalogue and titled after what the link called it. The main
            # server's finalize task rewrites the title canonically once the
            # sections are classified.
            document_date = None
            if job.document_type in self.FINANCIAL_JOB_TYPES:
                cur.execute("""
                    SELECT doc_kind, period_end, fiscal_year, fiscal_quarter, link_text
                    FROM financial_documents
                    WHERE processing_job_id = %s
                    LIMIT 1
                """, (job.id,))
                fin = cur.fetchone()
                if fin:
                    document_date = fin['period_end']
                    label = (fin['link_text'] or '').strip() or fin['doc_kind'].replace('_', ' ')
                    if fin['fiscal_year']:
                        q = fin['fiscal_quarter']
                        label += f" - FY{fin['fiscal_year']}" if (q == 4 or not q) else f" - Q{q} {fin['fiscal_year']}"
                    title = label
            elif job.document_type in self.CIRCULAR_JOB_TYPES:
                cur.execute("""
                    SELECT circular_kind, meeting_year, meeting_date, link_text
                    FROM information_circulars
                    WHERE processing_job_id = %s
                    LIMIT 1
                """, (job.id,))
                circ = cur.fetchone()
                if circ:
                    document_date = circ['meeting_date']
                    label = (circ['link_text'] or '').strip() or 'Information Circular'
                    year = circ['meeting_date'].year if circ['meeting_date'] else circ['meeting_year']
                    if year and str(year) not in label:
                        label += f' - {year}'
                    title = label

            # Create document record
            # document_date is left NULL rather than NOW() for everything but a
            # catalogued financial filing: this worker does not know when a
            # report was published, and stamping today's date made every
            # document look simultaneous, which broke resource-history
            # ordering downstream. The title retains the filename, so
            # `manage.py backfill_document_dates` recovers the real date on the
            # main server where the parser lives.
            cur.execute("""
                INSERT INTO documents (title, document_type, document_date, file_url,
                    description, is_public, created_at, updated_at, company_id)
                VALUES (%s, %s, %s, %s, %s, true, NOW(), NOW(), %s)
                RETURNING id
            """, (
                title[:300],  # Truncate to fit varchar(300)
                document_type,
                document_date,
                job.file_url,
                f'Processed by GPU worker for {job.company_name}',
                company_id
            ))
            doc_id = cur.fetchone()['id']

            # Update the processing job with document_id
            cur.execute("""
                UPDATE document_processing_jobs SET document_id = %s WHERE id = %s
            """, (doc_id, job.id))

            logger.info(f"Created document record {doc_id} for {job.company_name}")
            return doc_id

    def store_chunks(self, job: ProcessingJob, chunks: List[Dict]) -> int:
        """Store document chunks in PostgreSQL.

        Vector indexing deliberately does NOT happen here. This worker used to
        embed with all-MiniLM-L6-v2 (384 dimensions) and write to Chroma
        directly, but the collection is built on Voyage embeddings (1024), so
        every write failed with "Collection expecting embedding with dimension
        of 1024, got 384" — chunks reached Postgres and were never searchable,
        while the job still reported success.

        The two sides also disagreed on identity: Postgres stores
        md5(document_id:i:text[:100]) as chroma_id, while the Chroma write used
        md5(document_id:i), so even a dimension-matched write could not have
        been reconciled against these rows.

        Postgres is the source of truth. `reconcile_chroma_index_task` (and
        `manage.py reindex_chroma`) embed with Voyage on the main server and
        upsert keyed on chroma_id, which keeps one embedding provider and keeps
        the Voyage key off ephemeral droplets.
        """
        stored_count = 0

        # Ensure we have a document record
        document_id = self.ensure_document_record(job)
        if not document_id:
            raise ValueError(f"Cannot store chunks: no document record for job {job.id}")

        with self.db.cursor() as cur:
            for i, chunk in enumerate(chunks):
                # Key on (document, index) only. Including chunk text in the
                # id meant any reprocessing whose extraction differed even
                # slightly generated all-new chroma_ids — ON CONFLICT never
                # fired and stale duplicate chunks accumulated.
                chunk_id = hashlib.md5(
                    f"{document_id}:{i}".encode()
                ).hexdigest()

                # Store in PostgreSQL
                cur.execute("""
                    INSERT INTO document_chunks
                    (document_id, chunk_index, page_number, section_title, text, token_count,
                     chroma_id, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (chroma_id)
                    DO UPDATE SET text = EXCLUDED.text,
                                  token_count = EXCLUDED.token_count,
                                  page_number = EXCLUDED.page_number
                    RETURNING id
                """, (
                    document_id,
                    i,
                    chunk.get('page_number'),
                    strip_nul(chunk.get('section_title', '')),
                    strip_nul(chunk['text']),
                    chunk['word_count'],
                    chunk_id
                ))

                stored_count += 1

            # Same transaction: a reprocessing that produced fewer chunks
            # left the old tail indexed under this document (audit
            # 2026-10-24). The Chroma side is reconciled from Postgres.
            cur.execute("""
                DELETE FROM document_chunks
                WHERE document_id = %s AND chunk_index >= %s
            """, (document_id, len(chunks)))

        return stored_count

    def process_scraping_job(self, job: ProcessingJob) -> ProcessingResult:
        """Process a company_scrape job - crawl website for news releases"""
        start_time = time.time()

        try:
            logger.info(f"Processing scraping job {job.id} for {job.company_name}")
            self.update_job_status(job.id, 'processing')

            # Import the crawler (transferred from main server)
            import asyncio
            sys.path.insert(0, '/opt/goldventure')

            try:
                from website_crawler import crawl_news_releases
            except ImportError as e:
                return ProcessingResult(
                    success=False,
                    chunks_created=0,
                    processing_time_seconds=time.time() - start_time,
                    error_message=f"Crawler not available: {e}"
                )

            # Run the async crawler
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            try:
                news_releases = loop.run_until_complete(
                    crawl_news_releases(
                        url=job.file_url,  # This is the company website URL
                        months=48,
                        max_depth=2
                    )
                )
            finally:
                loop.close()

            # Store news releases in database
            created_count = 0
            with self.db.cursor() as cur:
                # Get company_id
                cur.execute("SELECT id FROM companies WHERE name = %s LIMIT 1", (job.company_name,))
                row = cur.fetchone()
                if not row:
                    return ProcessingResult(
                        success=False,
                        chunks_created=0,
                        processing_time_seconds=time.time() - start_time,
                        error_message=f"Company '{job.company_name}' not found"
                    )
                company_id = row['id']

                from core.news_classification import (
                    classify_release_type, VALID_RELEASE_TYPES,
                )
                for news in news_releases:
                    title = news.get('title', '').strip()[:200]
                    url = news.get('url', '').strip()[:500]
                    date_str = news.get('date')
                    doc_type = news.get('document_type')
                    release_type = (
                        doc_type if doc_type in VALID_RELEASE_TYPES
                        else classify_release_type(title)
                    )

                    if not url or not date_str:
                        continue

                    try:
                        # INSERT ON CONFLICT: atomic, no check-then-create race.
                        # The company_news table this also wrote is gone
                        # (retired 2026-11-26, dropped 2026-12-03).
                        cur.execute("""
                            INSERT INTO news_releases (company_id, url, title, release_type,
                                release_date, summary, is_material, full_text, created_at, updated_at)
                            VALUES (%s, %s, %s, %s, %s, '', false, '', NOW(), NOW())
                            ON CONFLICT DO NOTHING
                            RETURNING id
                        """, (company_id, url, title, release_type, date_str))
                        if cur.fetchone():  # Only count if actually inserted
                            created_count += 1

                        # Create document processing job for PDF news releases
                        if url.lower().endswith('.pdf'):
                            cur.execute("""
                                INSERT INTO document_processing_jobs
                                (url, document_type, company_name, project_name, status,
                                 progress_message, error_message, resources_created, chunks_created, created_at)
                                VALUES (%s, 'news_release', %s, '', 'pending', '', '', 0, 0, NOW())
                                ON CONFLICT DO NOTHING
                            """, (url, job.company_name))

                    except Exception as e:
                        self.db.conn.rollback()
                        logger.warning(f"Failed to process news item: {e}")

            processing_time = time.time() - start_time
            logger.info(f"Scraping job {job.id} completed: {created_count} news releases found in {processing_time:.1f}s")

            return ProcessingResult(
                success=True,
                chunks_created=created_count,
                processing_time_seconds=processing_time
            )

        except Exception as e:
            logger.exception(f"Error processing scraping job {job.id}")
            return ProcessingResult(
                success=False,
                chunks_created=0,
                processing_time_seconds=time.time() - start_time,
                error_message=str(e)
            )

    def process_job(self, job: ProcessingJob) -> ProcessingResult:
        """Process a single document job"""
        # Route scraping jobs to specialized handler
        if job.document_type == 'company_scrape':
            return self.process_scraping_job(job)

        start_time = time.time()
        file_path = None

        try:
            logger.info(f"Processing job {job.id}: {job.document_type} for {job.company_name}")

            # Update status to processing
            self.update_job_status(job.id, 'processing')

            # Download document
            file_path, error = self.processor.download_document(job.file_url)
            if error:
                return ProcessingResult(
                    success=False,
                    chunks_created=0,
                    processing_time_seconds=time.time() - start_time,
                    error_message=error
                )

            # Extract text
            text, pages, error = self.processor.extract_text(file_path)
            if error:
                return ProcessingResult(
                    success=False,
                    chunks_created=0,
                    processing_time_seconds=time.time() - start_time,
                    error_message=error,
                    pages_processed=pages
                )

            # Chunk text. Financial filings and circulars keep their headings
            # and tables.
            if job.document_type in self.FINANCIAL_JOB_TYPES or job.document_type in self.CIRCULAR_JOB_TYPES:
                chunks = self.processor.chunk_markdown_structured(text)
            else:
                chunks = self.processor.chunk_text(text)
            with_page = assign_chunk_pages(text, chunks, self.processor.last_line_pages)
            logger.info(f"Job {job.id}: page numbers on {with_page} of {len(chunks)} chunks")
            if not chunks:
                return ProcessingResult(
                    success=False,
                    chunks_created=0,
                    processing_time_seconds=time.time() - start_time,
                    error_message="No content extracted from document",
                    pages_processed=pages,
                    characters_extracted=len(text) if text else 0
                )

            duplicate_of = self.attach_to_duplicate(job, chunks)
            if duplicate_of:
                return ProcessingResult(
                    success=True,
                    chunks_created=0,
                    processing_time_seconds=time.time() - start_time,
                    pages_processed=pages,
                    characters_extracted=len(text),
                    duplicate_of=duplicate_of,
                )

            # Chunks only — Voyage embedding happens on the main server.
            stored_count = self.store_chunks(job, chunks)

            processing_time = time.time() - start_time
            logger.info(f"Job {job.id} completed: {stored_count} chunks in {processing_time:.1f}s")

            return ProcessingResult(
                success=True,
                chunks_created=stored_count,
                processing_time_seconds=processing_time,
                pages_processed=pages,
                characters_extracted=len(text),
                note=self.processor.last_note,
            )

        except Exception as e:
            logger.exception(f"Error processing job {job.id}")
            return ProcessingResult(
                success=False,
                chunks_created=0,
                processing_time_seconds=time.time() - start_time,
                error_message=str(e)
            )

        finally:
            # Cleanup temporary file
            if file_path:
                self.processor.cleanup(file_path)

    def run(self):
        """Main worker loop"""
        logger.info("=" * 60)
        logger.info("GPU Worker starting...")
        logger.info(f"Supported job types: {self.SUPPORTED_JOB_TYPES}")
        logger.info(f"Poll interval: {self.POLL_INTERVAL}s")
        logger.info(f"Idle shutdown after: {self.IDLE_SHUTDOWN_AFTER}s")
        # Loaded here rather than at import so a DB hiccup degrades to the
        # static allowlist instead of preventing the worker from starting.
        load_company_domains(self.db)
        logger.info("=" * 60)

        while self.running:
            try:
                # Get next pending job
                job = self.get_pending_job()

                if job:
                    # Reset idle timer
                    self.idle_since = None

                    # Process the job
                    result = self.process_job(job)

                    # Update job status
                    if result.success:
                        self.update_job_status(job.id, 'completed', result=result)
                        self.jobs_processed += 1
                        self.total_processing_time += result.processing_time_seconds
                    else:
                        self.update_job_status(job.id, 'failed',
                                               error_message=result.error_message,
                                               result=result)

                else:
                    # No jobs available
                    if self.idle_since is None:
                        self.idle_since = datetime.now()
                        logger.info("Queue empty, starting idle timer")
                    else:
                        idle_seconds = (datetime.now() - self.idle_since).total_seconds()
                        if idle_seconds > self.IDLE_SHUTDOWN_AFTER:
                            logger.info(f"Idle for {idle_seconds:.0f}s, initiating shutdown")
                            self.running = False
                            break

                    time.sleep(self.POLL_INTERVAL)

            except Exception as e:
                logger.exception(f"Worker loop error: {e}")
                time.sleep(self.POLL_INTERVAL)

        # Cleanup and report
        self._shutdown()

    def _shutdown(self):
        """Clean shutdown with summary"""
        logger.info("=" * 60)
        logger.info("GPU Worker shutting down...")
        logger.info(f"Total jobs processed: {self.jobs_processed}")
        if self.jobs_processed > 0:
            avg_time = self.total_processing_time / self.jobs_processed
            logger.info(f"Average processing time: {avg_time:.1f}s")
        logger.info(f"Total processing time: {self.total_processing_time:.1f}s")
        logger.info("=" * 60)

        self.db.close()

        # Write completion signal for orchestrator
        Path('/opt/goldventure/.worker_complete').touch()


def main():
    """Entry point"""
    # Load environment from .env file if exists
    env_file = Path('/opt/goldventure/.env')
    if env_file.exists():
        logger.info("Loading environment from .env file")
        with open(env_file) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ.setdefault(key.strip(), value.strip())

    worker = GPUWorker()
    worker.run()


if __name__ == '__main__':
    main()
