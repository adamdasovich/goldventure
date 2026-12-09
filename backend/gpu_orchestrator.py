#!/usr/bin/env python3
"""
GPU Orchestrator Service

Manages on-demand GPU droplets for document processing.
Runs on the main CPU droplet and:
1. Monitors DocumentProcessingJob queue for pending heavy jobs
2. Spins up GPU droplet when work is available
3. Monitors GPU droplet health and job progress
4. Destroys GPU droplet when queue is empty

Security Features:
- File-based locking prevents multiple orchestrator instances
- Credentials passed via SCP after droplet boot (not in cloud-init)
- SSH host keys pinned per droplet in the orchestrator's own known_hosts
  (KNOWN_HOSTS_FILE), forgotten per address before each new droplet's first
  connection
"""

import os
import sys
import time
import json
import logging
import requests
import subprocess
import fcntl
import hashlib
import atexit
import re
import ipaddress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, Any, Tuple

# Django setup (must be before Django imports)
sys.path.insert(0, '/var/www/goldventure/backend')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django
django.setup()

from django.conf import settings
from django.db import connection
from core.models import DocumentProcessingJob
from core import gpu_status

# Configure logging - only use FileHandler since systemd captures stdout anyway
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler('/var/log/gpu_orchestrator.log')
    ]
)
logger = logging.getLogger(__name__)

# Lock file for single instance enforcement
LOCK_FILE = '/var/run/gpu_orchestrator.lock'
_lock_fd = None


def validate_ip_for_ssh(ip_str: str) -> Tuple[bool, str]:
    """
    Validate an IP address before using it in SSH commands.
    Prevents command injection via malicious IP strings.

    Args:
        ip_str: IP address to validate

    Returns:
        Tuple of (is_valid, reason)
    """
    if not ip_str:
        return False, "Empty IP address"

    # Must be a valid IPv4 address format (strict regex)
    ip_pattern = re.compile(r'^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$')
    match = ip_pattern.match(ip_str)

    if not match:
        return False, f"Invalid IP format (must be IPv4): {ip_str}"

    # Each octet must be 0-255
    for octet in match.groups():
        if int(octet) > 255:
            return False, f"Invalid IP octet value: {octet}"

    # Must not contain any shell metacharacters (defense in depth)
    dangerous_chars = set(';|&$`\'"\\<>(){}[]!#')
    if any(c in ip_str for c in dangerous_chars):
        return False, f"IP contains dangerous characters: {ip_str}"

    # Validate it's a public IP (not internal)
    try:
        ip = ipaddress.ip_address(ip_str)
        if ip.is_private:
            return False, f"Private IP not allowed: {ip_str}"
        if ip.is_loopback:
            return False, f"Loopback IP not allowed: {ip_str}"
        if ip.is_link_local:
            return False, f"Link-local IP not allowed: {ip_str}"
        if ip.is_reserved:
            return False, f"Reserved IP not allowed: {ip_str}"
        if ip.is_multicast:
            return False, f"Multicast IP not allowed: {ip_str}"
    except ValueError as e:
        return False, f"Invalid IP address: {e}"

    return True, "Valid public IP"


def acquire_lock():
    """Acquire exclusive lock to prevent multiple orchestrator instances.

    Uses flock for advisory locking AND checks if existing PID is still running.
    This handles the case where a previous process died without releasing the lock.
    """
    global _lock_fd

    # First, check if lock file exists with a valid PID
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE, 'r') as f:
                existing_pid = int(f.read().strip())
            # Check if that PID is still running
            try:
                os.kill(existing_pid, 0)  # Signal 0 just checks if process exists
                # Process exists - check if it's actually our orchestrator
                with open(f'/proc/{existing_pid}/cmdline', 'r') as f:
                    cmdline = f.read()
                if 'gpu_orchestrator' in cmdline:
                    logger.error(f"Orchestrator already running (PID {existing_pid})")
                    return False
            except (OSError, ProcessLookupError, FileNotFoundError):
                # Process doesn't exist or we can't check - stale lock, remove it
                logger.warning(f"Removing stale lock file (PID {existing_pid} not running)")
                os.unlink(LOCK_FILE)
        except (ValueError, IOError):
            # Can't read PID, remove stale lock
            logger.warning("Removing corrupted lock file")
            os.unlink(LOCK_FILE)

    try:
        _lock_fd = open(LOCK_FILE, 'w')
        fcntl.flock(_lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        _lock_fd.write(str(os.getpid()))
        _lock_fd.flush()
        logger.info(f"Acquired lock (PID: {os.getpid()})")
        return True
    except (IOError, OSError) as e:
        logger.error(f"Could not acquire lock - another orchestrator may be running: {e}")
        return False


def release_lock():
    """Release the exclusive lock"""
    global _lock_fd
    if _lock_fd:
        try:
            fcntl.flock(_lock_fd.fileno(), fcntl.LOCK_UN)
            _lock_fd.close()
            os.unlink(LOCK_FILE)
            logger.info("Released lock")
        except Exception as e:
            logger.warning(f"Error releasing lock: {e}")


class GPUOrchestrator:
    """Manages GPU droplet lifecycle for document processing"""

    # Configuration
    DO_API_URL = "https://api.digitalocean.com/v2"
    GPU_REGION = "tor1"  # TOR1 has L40S and RTX 6000 Ada
    # Sizes to try in order. DigitalOcean GPU capacity comes and goes — on
    # 2026-09-04 the 6000 Ada showed regions=[] (sold out everywhere, not just
    # TOR1) and eleven jobs sat pending while the orchestrator failed the same
    # create once a minute. The RTX 4000 Ada is the fallback: 20GB VRAM holds
    # Docling's layout/table/OCR models comfortably, and at $0.76/hr the slower
    # card costs about the same per document. Both NVIDIA/CUDA — the AMD MI
    # sizes that are often available would not run the worker's torch stack.
    # 2026-09-17: both Ada sizes showed regions=[] from 04:08 ET on, 70+
    # refusals in a row, after 128 refusals and a 2h10 late start the morning
    # before. The L40S was listed in TOR1 the whole time — same $1.57/hr, same
    # 48GB, NVIDIA/CUDA on the same base image — and was simply never in this
    # list. Second, not first: the 6000 Ada is the card the worker has the most
    # hours on.
    GPU_SIZES = [
        "gpu-6000adax1-48gb",   # RTX 6000 Ada, $1.57/hr — preferred
        "gpu-l40sx1-48gb",      # L40S, $1.57/hr — same class, different supply
        "gpu-4000adax1-20gb",   # RTX 4000 Ada, $0.76/hr — capacity fallback
    ]
    GPU_IMAGE = "gpu-h100x1-base"  # GPU-optimized base image with CUDA drivers
    # VPC for the droplet. Unset (the default) sends no vpc_uuid and DO puts
    # the droplet in the region's default VPC (default-tor1, 10.118.0.0/20,
    # the range pg_hba.conf and the Cloud Firewall trust). Set it only to
    # pin another VPC; never hardcode a UUID here.
    GPU_VPC_UUID = os.environ.get('GPU_DROPLET_VPC_UUID', '').strip()
    # The Python packages the droplet installs at boot, exact pins, inlined
    # into cloud-init by _get_cloud_init_script. torch comes from PyTorch's
    # CUDA index (the main server pins the same version from the CPU index).
    GPU_REQUIREMENTS_PATH = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'deploy', 'requirements-gpu.txt')
    GPU_TORCH_INDEX_URL = os.environ.get(
        'GPU_TORCH_INDEX_URL', 'https://download.pytorch.org/whl/cu126')
    GPU_TORCH_PINS = 'torch==2.14.1 torchvision==0.29.1'

    # Timing
    POLL_INTERVAL = 60  # Check queue every 60 seconds
    GPU_STARTUP_TIMEOUT = 300  # 5 minutes to boot
    GPU_IDLE_TIMEOUT = 300  # Destroy after 5 minutes idle

    # Batching (2026-10-22 cost review). The nightly hunt queued one to
    # three documents most nights, and each spin-up cost $0.30-0.50 of
    # which boot plus the idle timeout was most: $46 for 29 h over the 30
    # days to 2026-10-22. A pending queue now starts the droplet only on
    # the batch days (Toronto weekdays, Monday = 0), from
    # GPU_BATCH_START_HOUR (Toronto) and once no job has been queued for
    # GPU_BATCH_SETTLE_MINUTES: the weekday alone started one droplet at
    # midnight for the weekend's leftovers and a second after the 04:00 /
    # 04:05 hunts queued theirs. Any day, the queue runs once it has grown
    # past GPU_BATCH_MIN_PENDING or its oldest never-retried job has waited
    # longer than GPU_BATCH_MAX_WAIT_HOURS (a retried job's created_at is
    # its first attempt's, so it rides with the next batch day instead).
    # Set GPU_BATCH_DAYS to 0,1,2,3,4,5,6 to go back to every day. The env
    # values are read in __init__ (a malformed one falls back to these).
    GPU_BATCH_DAYS = {0, 2, 4}
    GPU_BATCH_START_HOUR = 5
    GPU_BATCH_SETTLE_MINUTES = 15
    GPU_BATCH_MIN_PENDING = 10
    GPU_BATCH_MAX_WAIT_HOURS = 48
    MAX_GPU_RUNTIME = 7200  # Soft cap: destroy after 2h ONLY if no job is processing
    # Absolute ceiling: destroy even mid-job. Exists so a pathological document
    # (or a wedged worker that still counts as 'processing') cannot bill
    # forever; a legitimate document at ~5s/page would need ~4,000 pages to
    # reach it.
    MAX_GPU_RUNTIME_HARD = 21600  # 6 hours
    # Consecutive droplets that never reached a running worker: cloud-init
    # failed or timed out, the droplet never became ready, the credentials
    # would not transfer, the worker died at start. On 2026-11-02 a pin that
    # needed Python 3.11 failed every cloud-init at ~140 s; this loop waited
    # the full 600 s each time, destroyed the droplet, created the next, and
    # cycled 58 times at ~$0.28 (about $17) before anyone looked. After
    # MAX_BOOT_FAILURES in a row no droplet is created for
    # BOOT_FAILURE_HOLD_HOURS, or until something that could have fixed it
    # changes: deploy/requirements-gpu.txt or this file on disk (a pull),
    # gpu_orchestrator.env (an operator edit), or BOOT_RETRY_MARKER is
    # touched (a fix made elsewhere, such as the DO console). Counter and
    # hold live in the state file, so the restart every deploy performs
    # does not reset them.
    MAX_BOOT_FAILURES = int(os.environ.get('GPU_MAX_BOOT_FAILURES', '3'))
    BOOT_FAILURE_HOLD_HOURS = float(os.environ.get('GPU_BOOT_FAILURE_HOLD_HOURS', '12'))

    # Droplets are identified by this name prefix rather than by a DO tag.
    # Tagging at creation needs the tag:create permission, which a
    # least-privilege token scoped to droplet create/read/delete does not carry,
    # and the whole creation 403s without it. The name is generated here, so it
    # identifies our droplets just as reliably — and the orphan sweep that
    # depends on it keeps working with droplet:read alone.
    DROPLET_NAME_PREFIX = 'goldventure-gpu-worker-'

    # Job types that require GPU processing
    # NOTE: company_scrape removed - it's just HTTP/BeautifulSoup, no GPU needed
    HEAVY_JOB_TYPES = ['ni43101', 'pea', 'presentation', 'fact_sheet', 'news_release',
                       # Financial filings (core/tasks_financials.py). Small
                       # individually, but Docling with OCR still belongs on
                       # the GPU, and they are queued at 04:05 so they share
                       # the technical chain's droplet rather than spin one.
                       'financial_statement', 'mda', 'annual_report',
                       # Information circulars (core/tasks_circulars.py),
                       # queued only on batch days at 04:10 for the same reason.
                       'info_circular']

    def __init__(self):
        self.api_token = os.environ.get('DO_API_TOKEN')
        if not self.api_token:
            raise ValueError("DO_API_TOKEN environment variable not set")

        self.ssh_key_id = os.environ.get('DO_SSH_KEY_ID')
        self._read_batch_settings()
        self.worker_start_failures = 0  # Track consecutive worker start failures
        self._runtime_defer_logged_at = None  # Throttle for soft-cap deferral logs
        self.MAX_WORKER_FAILURES = 3  # Destroy droplet after this many failures
        self.gpu_droplet_id: Optional[str] = None
        self.gpu_droplet_ip: Optional[str] = None
        self.gpu_droplet_private_ip: Optional[str] = None
        self.gpu_created_at: Optional[datetime] = None
        self.last_job_completed_at: Optional[datetime] = None

        self.boot_failures = 0
        self.boot_hold_until: Optional[datetime] = None
        self.boot_hold_set_at: Optional[datetime] = None
        self.boot_hold_env_hash = ''
        self._boot_started_at: Optional[datetime] = None
        self._hold_logged_at = None

        # DigitalOcean refusing every configured size (_record_no_capacity):
        # when the refusals began, the latest, how many. Aware UTC instants,
        # kept in the state file for the admin page (core/gpu_status.py).
        self.no_capacity_since: Optional[datetime] = None
        self.no_capacity_last: Optional[datetime] = None
        self.no_capacity_attempts = 0

        # Load state from file if exists
        self._load_state()

        # Check for orphaned GPU droplets on startup (uses the hard timeout version)
        self.cleanup_orphaned_droplets()

        # Drop marked pg_hba.conf lines for droplets that no longer exist (the
        # live one, if any, is kept). The 312 unmarked lines the old appender
        # left were cleared once, by hand-equivalent code, on 2026-10-23; an
        # unmarked line now is treated as hand-maintained and left alone.
        self._prune_pg_hba()

    def _read_batch_settings(self):
        """The GPU_BATCH_* environment overrides, each falling back to the
        class default with a logged warning when it does not parse: a typo
        in gpu_orchestrator.env must not stop the service from polling."""
        def _int(name):
            raw = os.environ.get(name)
            if raw is None or not raw.strip():
                return getattr(self, name)
            try:
                return int(raw)
            except ValueError:
                logger.warning(f"{name}={raw!r} is not a number; using {getattr(self, name)}")
                return getattr(self, name)

        raw_days = os.environ.get('GPU_BATCH_DAYS')
        if raw_days and raw_days.strip():
            try:
                days = {int(d) for d in raw_days.split(',') if d.strip()}
                if not days or any(d < 0 or d > 6 for d in days):
                    raise ValueError(raw_days)
                self.GPU_BATCH_DAYS = days
            except ValueError:
                logger.warning(f"GPU_BATCH_DAYS={raw_days!r} is not weekday numbers 0-6; "
                               f"using {sorted(self.GPU_BATCH_DAYS)}")
        self.GPU_BATCH_START_HOUR = _int('GPU_BATCH_START_HOUR')
        self.GPU_BATCH_SETTLE_MINUTES = _int('GPU_BATCH_SETTLE_MINUTES')
        self.GPU_BATCH_MIN_PENDING = _int('GPU_BATCH_MIN_PENDING')
        self.GPU_BATCH_MAX_WAIT_HOURS = _int('GPU_BATCH_MAX_WAIT_HOURS')

    def _load_state(self):
        """Load orchestrator state from file"""
        state_file = Path('/var/run/gpu_orchestrator_state.json')
        if state_file.exists():
            try:
                with open(state_file) as f:
                    state = json.load(f)
                self.gpu_droplet_id = state.get('droplet_id')
                self.gpu_droplet_ip = state.get('droplet_ip')
                self.gpu_droplet_private_ip = state.get('droplet_private_ip')
                if state.get('created_at'):
                    self.gpu_created_at = datetime.fromisoformat(state['created_at'])
                self.boot_failures = int(state.get('boot_failures') or 0)
                if state.get('boot_hold_until'):
                    self.boot_hold_until = datetime.fromisoformat(state['boot_hold_until'])
                if state.get('boot_hold_set_at'):
                    self.boot_hold_set_at = datetime.fromisoformat(state['boot_hold_set_at'])
                self.boot_hold_env_hash = state.get('boot_hold_env_hash') or ''
                # Written since 2026-12-07; a file from before has none.
                self.no_capacity_since = gpu_status.parse_instant(state.get('no_capacity_since'))
                self.no_capacity_last = gpu_status.parse_instant(state.get('no_capacity_last'))
                self.no_capacity_attempts = int(state.get('no_capacity_attempts') or 0)
                logger.info(
                    f"Loaded state: droplet_id={self.gpu_droplet_id} "
                    f"boot_failures={self.boot_failures} hold_until={self.boot_hold_until}"
                )
            except Exception as e:
                logger.warning(f"Could not load state: {e}")

    def _save_state(self):
        """Save orchestrator state to file"""
        state_file = Path('/var/run/gpu_orchestrator_state.json')
        state = {
            'droplet_id': self.gpu_droplet_id,
            'droplet_ip': self.gpu_droplet_ip,
            'droplet_private_ip': self.gpu_droplet_private_ip,
            'created_at': self.gpu_created_at.isoformat() if self.gpu_created_at else None,
            'boot_failures': self.boot_failures,
            'boot_hold_until': self.boot_hold_until.isoformat() if self.boot_hold_until else None,
            'boot_hold_set_at': self.boot_hold_set_at.isoformat() if self.boot_hold_set_at else None,
            'boot_hold_env_hash': self.boot_hold_env_hash,
            'no_capacity_since': (self.no_capacity_since.isoformat()
                                  if self.no_capacity_since else None),
            'no_capacity_last': (self.no_capacity_last.isoformat()
                                 if self.no_capacity_last else None),
            'no_capacity_attempts': self.no_capacity_attempts,
        }
        with open(state_file, 'w') as f:
            json.dump(state, f)

    def _record_no_capacity(self) -> None:
        """
        Every configured size was refused on this poll. Keep when the refusals
        began, the latest one and their count in the state file, where the
        admin page's Queue tab reads them (core/gpu_status.py): on 2026-12-07
        six jobs sat pending for hours with the reason in this log only.
        Never raises: a note for a person must not cost the next poll.
        """
        try:
            (self.no_capacity_since, self.no_capacity_last,
             self.no_capacity_attempts) = gpu_status.next_refusal(
                self.no_capacity_since, self.no_capacity_last,
                self.no_capacity_attempts, gpu_status.utc_now())
            self._save_state()
        except Exception as e:
            logger.warning(f"Could not record the capacity refusal: {e}")

    def _api_request(self, method: str, endpoint: str, data: Dict = None) -> Dict:
        """Make authenticated request to DigitalOcean API"""
        headers = {
            'Authorization': f'Bearer {self.api_token}',
            'Content-Type': 'application/json'
        }
        url = f"{self.DO_API_URL}/{endpoint}"

        response = requests.request(
            method=method,
            url=url,
            headers=headers,
            json=data,
            timeout=30
        )

        if response.status_code >= 400:
            logger.error(f"API error: {response.status_code} - {response.text}")
            response.raise_for_status()

        return response.json() if response.text else {}

    def get_pending_heavy_jobs(self) -> int:
        """Count pending jobs that require GPU processing"""
        count = DocumentProcessingJob.objects.filter(
            status='pending',
            document_type__in=self.HEAVY_JOB_TYPES
        ).count()
        return count

    def get_processing_jobs(self) -> int:
        """Count jobs currently being processed"""
        count = DocumentProcessingJob.objects.filter(
            status='processing',
            document_type__in=self.HEAVY_JOB_TYPES
        ).count()
        return count

    def create_gpu_droplet(self) -> bool:
        """Create a new GPU droplet"""
        logger.info("Creating GPU droplet...")
        # A fix dated after this moment lifts a boot hold this droplet
        # contributes to: it is already what the next create would use.
        self._boot_started_at = datetime.now()

        # User data script to set up the GPU worker
        try:
            user_data = self._get_cloud_init_script()
        except OSError as e:
            # No requirements file means an unpinned install, which is what
            # this guards against: do not create a droplet at all.
            logger.error(f"Cannot build cloud-init, GPU requirements unreadable: {e}")
            return False

        # Walk the size list. A 422 from the droplets endpoint means DO has no
        # capacity for that size ("Size is not available in this region"), so
        # the next size gets its chance in the same poll cycle rather than a
        # minute later. Any other error aborts — retrying a 401 or a quota
        # error against more sizes only makes noise.
        for size in self.GPU_SIZES:
            droplet_config = {
                "name": f"{self.DROPLET_NAME_PREFIX}{datetime.now().strftime('%Y%m%d%H%M%S')}",
                "region": self.GPU_REGION,
                "size": size,
                "image": self.GPU_IMAGE,
                "ssh_keys": [self.ssh_key_id] if self.ssh_key_id else [],
                "user_data": user_data,
                "monitoring": True
            }
            # Only when set: without the key DO uses the region default VPC
            # (see GPU_VPC_UUID).
            if self.GPU_VPC_UUID:
                droplet_config["vpc_uuid"] = self.GPU_VPC_UUID

            try:
                response = self._api_request('POST', 'droplets', droplet_config)
                droplet = response.get('droplet', {})
                self.gpu_droplet_id = str(droplet.get('id'))
                self.gpu_created_at = datetime.now()
                # Capacity is back: the refusals on record are over.
                self.no_capacity_since = self.no_capacity_last = None
                self.no_capacity_attempts = 0
                self._save_state()

                logger.info(f"GPU droplet created: ID={self.gpu_droplet_id} size={size}")
                return True

            except requests.exceptions.HTTPError as e:
                status = getattr(getattr(e, 'response', None), 'status_code', None)
                if status == 422:
                    logger.warning(f"Size {size} has no capacity (422); trying next size")
                    continue
                logger.error(f"Failed to create GPU droplet ({size}): {e}")
                return False
            except Exception as e:
                # No HTTP status: a timeout, a reset or an unparseable body.
                # DO may still have made the droplet; see _recover_lost_create.
                logger.error(f"Failed to create GPU droplet ({size}): {e}")
                return self._recover_lost_create(droplet_config['name'])

        logger.error(f"No GPU capacity in any configured size: {self.GPU_SIZES}")
        self._record_no_capacity()
        return False

    # A create whose answer never arrived (timeout, reset, unparseable body)
    # may still have made a droplet: DO billed it, nothing tracked it, and
    # only the startup sweep would ever have found it (audit 2026-10-24). The
    # name posted is unique to the second, so a young droplet carrying it is
    # ours and is adopted; a lone young one under the prefix is adopted too;
    # anything else young under the prefix is nobody's and is deleted.
    LOST_CREATE_WINDOW = 600   # seconds: how old a lost create's droplet may be
    SWEEP_INTERVAL = 3600      # seconds between untracked-droplet sweeps in run()
    SWEEP_MIN_AGE = 900        # seconds: younger than this may be a create in flight

    def _list_prefixed_droplets(self) -> list:
        """Every droplet in the account under DROPLET_NAME_PREFIX."""
        response = self._api_request('GET', 'droplets?per_page=200')
        return [
            d for d in response.get('droplets', [])
            if str(d.get('name', '')).startswith(self.DROPLET_NAME_PREFIX)
        ]

    @staticmethod
    def _droplet_age_seconds(droplet: Dict) -> float:
        """Age from DO's created_at (ISO, e.g. 2026-01-16T07:00:24Z); 0 if unparseable."""
        created_at_str = droplet.get('created_at', '')
        if not created_at_str:
            return 0.0
        try:
            from datetime import timezone as tz
            created_at = datetime.fromisoformat(created_at_str.replace('Z', '+00:00'))
            return (datetime.now(tz.utc) - created_at).total_seconds()
        except (ValueError, TypeError):
            return 0.0

    def _recover_lost_create(self, name: str) -> bool:
        """Adopt or delete whatever a create with no usable response left behind.

        Returns True when a droplet was adopted (state saved, as after a
        normal create), False when there is nothing to track."""
        try:
            droplets = self._list_prefixed_droplets()
        except Exception as e:
            logger.error(f"Could not list droplets after the lost create: {e}")
            return False

        young = [
            d for d in droplets
            if str(d.get('id')) != self.gpu_droplet_id
            and self._droplet_age_seconds(d) <= self.LOST_CREATE_WINDOW
        ]
        if not young:
            logger.info("Lost create left no droplet behind")
            return False
        young.sort(key=self._droplet_age_seconds)
        exact = [d for d in young if d.get('name') == name]
        chosen = exact[0] if exact else (young[0] if len(young) == 1 else None)

        adopted = False
        for d in young:
            droplet_id = str(d.get('id'))
            if chosen is not None and d is chosen:
                self.gpu_droplet_id = droplet_id
                self.gpu_created_at = datetime.now()
                self._save_state()
                logger.warning(
                    f"Adopted droplet {droplet_id} ({d.get('name')}) from a create "
                    f"whose response was lost"
                )
                adopted = True
                continue
            try:
                logger.warning(
                    f"Deleting untracked young droplet {droplet_id} ({d.get('name')}) "
                    f"found after a lost create"
                )
                self._api_request('DELETE', f'droplets/{droplet_id}')
            except Exception as e:
                logger.error(f"Failed to delete droplet {droplet_id}: {e}")
        return adopted

    def sweep_untracked_droplets(self) -> None:
        """Destroy prefixed droplets this process does not track, once they are
        older than SWEEP_MIN_AGE. Hourly from run(); safe because the lock
        file makes the orchestrator single-instance."""
        try:
            for d in self._list_prefixed_droplets():
                droplet_id = str(d.get('id'))
                if droplet_id == self.gpu_droplet_id:
                    continue
                age = self._droplet_age_seconds(d)
                if age < self.SWEEP_MIN_AGE:
                    continue
                logger.warning(
                    f"Sweep: untracked GPU droplet {droplet_id} ({d.get('name')}) is "
                    f"{age/60:.0f} min old, destroying to stop costs"
                )
                self._api_request('DELETE', f'droplets/{droplet_id}')
        except Exception as e:
            logger.error(f"Error sweeping untracked droplets: {e}")

    def wait_for_droplet_ready(self) -> bool:
        """Wait for GPU droplet to be active and get its IP"""
        logger.info(f"Waiting for droplet {self.gpu_droplet_id} to be ready...")

        start_time = time.time()
        while time.time() - start_time < self.GPU_STARTUP_TIMEOUT:
            try:
                response = self._api_request('GET', f'droplets/{self.gpu_droplet_id}')
                droplet = response.get('droplet', {})
                status = droplet.get('status')

                if status == 'active':
                    networks = droplet.get('networks', {})
                    public_ip = private_ip = None
                    for network in networks.get('v4', []):
                        if network.get('type') == 'public':
                            public_ip = network.get('ip_address')
                        elif network.get('type') == 'private':
                            private_ip = network.get('ip_address')
                    if public_ip and not private_ip:
                        # DO can report 'active' with the public address
                        # populated a poll before the VPC one; that is not
                        # "outside the VPC", it is "not ready yet". Keep
                        # polling; the timeout below bounds it.
                        logger.info(f"Droplet active at {public_ip}, VPC address not yet reported; waiting...")
                        time.sleep(10)
                        continue
                    if public_ip:
                        self.gpu_droplet_ip = public_ip
                        self.gpu_droplet_private_ip = private_ip
                        self._save_state()
                        logger.info(f"Droplet ready: IP={public_ip} private={private_ip}")
                        # The worker reaches PostgreSQL over the VPC
                        # (DB_HOST=MAIN_SERVER_PRIVATE_IP), which pg_hba.conf
                        # trusts as a range and the Cloud Firewall allows on
                        # 5432; nothing else is. No per-droplet pg_hba line is
                        # written any more (the public address is blocked on
                        # 5432 by the firewall anyway). If the droplet did
                        # not land in that VPC, say so now rather than after
                        # the worker has timed out on every job.
                        if not self._in_vpc(private_ip):
                            # Not ready: the caller destroys a droplet whose
                            # id is still set when this returns False, which
                            # is cheaper than ten minutes of cloud-init, a
                            # credential transfer and a worker that times out
                            # on every job.
                            logger.error(
                                f"GPU droplet private address {private_ip!r} is not in "
                                f"{self.VPC_RANGE}: the worker could not reach PostgreSQL at "
                                f"{self.MAIN_SERVER_PRIVATE_IP}. Check the region's default VPC. "
                                f"Treating the droplet as not ready so it is destroyed."
                            )
                            return False
                        # No Chroma grant: the worker writes chunks to
                        # Postgres only, and the main server embeds them
                        # with Voyage. The port stays closed to everything
                        # but localhost.
                        # A new droplet, a new host key: forget whatever a
                        # previous tenant of this address left behind before
                        # the first ssh/scp, or accept-new refuses it.
                        self._forget_host_key(public_ip)
                        return True

                logger.info(f"Droplet status: {status}, waiting...")
                time.sleep(10)

            except requests.exceptions.HTTPError as e:
                # A 404 here means DO accepted the create and then errored it
                # on their side — the action log shows "create errored" and an
                # automatic destroy two seconds later (601007863 on 2026-09-16,
                # 601349417 on 2026-09-17, both during a capacity crunch). The
                # droplet is gone; polling it for the rest of the 5-minute boot
                # window, then leaving the id in state for the worker-failure
                # path to notice, cost ~12 minutes before the next create.
                status = getattr(getattr(e, 'response', None), 'status_code', None)
                if status == 404:
                    logger.error(
                        f"Droplet {self.gpu_droplet_id} no longer exists "
                        f"(create errored on DO's side); clearing state to retry"
                    )
                    self.gpu_droplet_id = None
                    self.gpu_droplet_ip = None
                    self.gpu_droplet_private_ip = None
                    self.gpu_created_at = None
                    self._save_state()
                    return False
                logger.error(f"Error checking droplet status: {e}")
                time.sleep(10)

            except Exception as e:
                logger.error(f"Error checking droplet status: {e}")
                time.sleep(10)

        logger.error("Timeout waiting for droplet to be ready")
        return False

    # pg_hba.conf housekeeping. Until 2026-10-23 the orchestrator appended a
    # `host goldventure goldventure <public-ip>/32 md5` line per GPU droplet
    # and never removed one, so the file held 314 of them for droplets long
    # destroyed — every one of those addresses, now someone else's droplet,
    # could still reach PostgreSQL on 5432 as the goldventure role. Since
    # then the worker connects over the VPC, which pg_hba.conf trusts as a
    # range (10.118.0.0/20) and the Cloud Firewall allows, so the orchestrator
    # writes no per-droplet line at all. What remains is the prune at startup
    # and on destroy, and it only ever touches lines carrying this marker:
    # hand-maintained grants for the same role (an admin's workstation, a
    # secondary server) share the shape and must never be swept up. The
    # unmarked legacy lines were cleared on 2026-10-23.
    PG_HBA_PATH = '/etc/postgresql/16/main/pg_hba.conf'
    PG_HBA_MARKER = '# gpu-orchestrator'
    _PG_HBA_LINE = re.compile(
        r'^host\s+goldventure\s+goldventure\s+'
        r'(?P<ip>\d{1,3}(?:\.\d{1,3}){3})/32\s+(?:md5|scram-sha-256)\s+'
        + re.escape(PG_HBA_MARKER) + r'\s*$'
    )
    VPC_RANGE = os.environ.get('GPU_VPC_RANGE', '10.118.0.0/20')

    @classmethod
    def _pg_hba_entry(cls, ip: str) -> str:
        return f"host goldventure goldventure {ip}/32 md5 {cls.PG_HBA_MARKER}"

    @classmethod
    def _in_vpc(cls, ip: Optional[str]) -> bool:
        try:
            return bool(ip) and ipaddress.ip_address(ip) in ipaddress.ip_network(cls.VPC_RANGE)
        except ValueError:
            return False

    def _write_pg_hba(self, lines) -> bool:
        """Replace pg_hba.conf atomically, keeping its owner and mode.

        The file is postgres:postgres 0640. A plain write-to-temp-and-rename
        from this root process would leave it root-owned and PostgreSQL unable
        to read its own auth config at the next reload or restart."""
        path = self.PG_HBA_PATH
        tmp = path + '.orchestrator.tmp'
        st = os.stat(path)
        with open(tmp, 'w') as f:
            f.write(''.join(lines))
            if lines and not lines[-1].endswith('\n'):
                f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.chown(tmp, st.st_uid, st.st_gid)
        os.chmod(tmp, st.st_mode & 0o777)
        os.replace(tmp, path)
        return True

    def _reload_postgres(self) -> None:
        subprocess.run(['systemctl', 'reload', 'postgresql'], timeout=10, check=True)

    def _edit_pg_hba(self, keep_ip: Optional[str], add: bool) -> None:
        """Rewrite the orchestrator-marked lines of pg_hba.conf.

        Every line matching _PG_HBA_LINE (marker required) whose address is
        not `keep_ip` is dropped. With `add`, a marked line for `keep_ip` is
        appended unless one is already there; no caller passes add=True
        today, it is kept for a future per-droplet grant. Every other line is
        copied through untouched, and PostgreSQL is reloaded only if
        something changed."""
        with open(self.PG_HBA_PATH, 'r') as f:
            original = f.readlines()

        kept, removed, present = [], [], False
        for i, line in enumerate(original):
            m = self._PG_HBA_LINE.match(line)
            if m is None:
                kept.append(line)
                continue
            if keep_ip and m.group('ip') == keep_ip and not present:
                present = True
                kept.append(line)
                continue
            removed.append(m.group('ip'))  # stale, or a duplicate of the live line
            # The old appender wrote "\n<entry>\n". Drop the blank line the
            # removal would leave doubled, and only that one: every other
            # line, blank separators of hand-maintained sections included,
            # is copied through as it was.
            nxt = original[i + 1] if i + 1 < len(original) else ''
            if kept and kept[-1].strip() == '' and nxt.strip() == '':
                kept.pop()

        appended = False
        if add and keep_ip and not present:
            if kept and not kept[-1].endswith('\n'):
                kept[-1] += '\n'
            kept.append(self._pg_hba_entry(keep_ip) + '\n')
            appended = True

        if not removed and not appended and kept == original:
            if add and keep_ip:
                logger.info(f"IP {keep_ip} already in pg_hba.conf")
            return

        self._write_pg_hba(kept)
        self._reload_postgres()
        if removed:
            logger.info(f"Removed {len(removed)} stale GPU droplet line(s) from pg_hba.conf: "
                        f"{', '.join(removed[:10])}{' ...' if len(removed) > 10 else ''}")
        if appended:
            logger.info(f"Added {keep_ip} to pg_hba.conf and reloaded PostgreSQL")

    def _prune_pg_hba(self) -> None:
        """Remove every orchestrator-marked line except the live droplet's.

        Runs at startup and after a droplet is destroyed. Nothing writes such
        lines any more (see PG_HBA_MARKER), so this is a safety net for a
        line left by an older build. Never raises: an auth-config hiccup must
        not stop the orchestrator from managing droplets."""
        try:
            keep = self.gpu_droplet_ip if self.gpu_droplet_id else None
            self._edit_pg_hba(keep_ip=keep, add=False)
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to reload PostgreSQL after pruning pg_hba.conf: {e}")
        except OSError as e:
            logger.error(f"Failed to prune pg_hba.conf: {e}")

    # SSH host keys. Every droplet has a fresh key pair and DigitalOcean
    # recycles addresses, so a known_hosts that only ever grew would one day
    # hold a stale key for a reused IP, and accept-new would then refuse the
    # connection (audit 2026-10-24). The orchestrator keeps its own file and
    # forgets an address the moment a new droplet comes up on it.
    KNOWN_HOSTS_FILE = '/var/lib/gpu-orchestrator/known_hosts'

    def _ssh_opts(self) -> list:
        """ssh/scp options: accept-new against the orchestrator's own known_hosts."""
        directory = os.path.dirname(self.KNOWN_HOSTS_FILE)
        if not os.path.isdir(directory):
            try:
                os.makedirs(directory, mode=0o700, exist_ok=True)
            except OSError as e:
                logger.warning(f"Could not create {directory}: {e}")
        return ['-o', 'StrictHostKeyChecking=accept-new',
                '-o', f'UserKnownHostsFile={self.KNOWN_HOSTS_FILE}']

    def _forget_host_key(self, ip: str) -> None:
        """Drop the key recorded for `ip`, if any, before a new droplet's first connection."""
        if not os.path.exists(self.KNOWN_HOSTS_FILE):
            return
        is_valid, reason = validate_ip_for_ssh(ip)
        if not is_valid:
            logger.error(f"Not clearing host key - IP validation failed: {reason}")
            return
        try:
            subprocess.run(['ssh-keygen', '-R', ip, '-f', self.KNOWN_HOSTS_FILE],
                           capture_output=True, timeout=15)
        except (subprocess.SubprocessError, OSError) as e:
            logger.warning(f"Could not clear the host key for {ip}: {e}")

    def check_gpu_worker_health(self) -> bool:
        """Check if GPU worker is running and healthy.

        SECURITY: Validates IP before using in SSH command.
        """
        if not self.gpu_droplet_ip:
            return False

        # SECURITY: Validate IP before using in SSH command
        is_valid, reason = validate_ip_for_ssh(self.gpu_droplet_ip)
        if not is_valid:
            logger.error(f"Cannot SSH to GPU droplet - IP validation failed: {reason}")
            return False

        try:
            # SSH to check worker status - use longer timeout and be more lenient
            result = subprocess.run(
                ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=15',
                 '-o', 'ServerAliveInterval=5',
                 f'root@{self.gpu_droplet_ip}', 'pgrep -f gpu_worker.py'],
                capture_output=True,
                timeout=30
            )
            return result.returncode == 0
        except subprocess.TimeoutExpired:
            # If SSH times out, assume worker might still be running
            # Don't restart unnecessarily - just log and return True to avoid restart loops
            logger.warning("Health check SSH timeout - assuming worker is running")
            return True
        except subprocess.SubprocessError as e:
            logger.warning(f"Could not check GPU worker health: {e}")
            return False

    def start_gpu_worker(self) -> bool:
        """Start the GPU worker process on the droplet.

        SECURITY: Validates IP before using in SSH/SCP commands.
        """
        if not self.gpu_droplet_ip:
            return False

        # SECURITY: Validate IP before using in SSH/SCP commands
        is_valid, reason = validate_ip_for_ssh(self.gpu_droplet_ip)
        if not is_valid:
            logger.error(f"Cannot start GPU worker - IP validation failed: {reason}")
            return False

        logger.info("Starting GPU worker...")

        # Credentials are only transferred on the create path, so a worker
        # started from the health-check restart path can find an empty .env —
        # cloud-init only touches the file. The worker then dies on
        # "fe_sendauth: no password supplied" while the droplet bills at
        # $1.57/h. Re-send them if they are missing.
        if not self._ensure_credentials():
            return False

        try:
            # First check if worker is already running - don't restart if it is
            check_result = subprocess.run(
                ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                 f'root@{self.gpu_droplet_ip}', 'pgrep -f "python gpu_worker.py"'],
                capture_output=True,
                timeout=20
            )
            if check_result.returncode == 0:
                logger.info("GPU worker already running, skipping start")
                return True

            # Copy worker script
            subprocess.run(
                ['scp', *self._ssh_opts(),
                 '/var/www/goldventure/backend/gpu_worker.py',
                 f'root@{self.gpu_droplet_ip}:/opt/goldventure/'],
                timeout=60,
                check=True
            )

            # Copy website crawler for scraping jobs
            subprocess.run(
                ['scp', *self._ssh_opts(),
                 '/var/www/goldventure/backend/mcp_servers/website_crawler.py',
                 f'root@{self.gpu_droplet_ip}:/opt/goldventure/'],
                timeout=60,
                check=True
            )

            # Start worker in background - use 'bash -c' because 'source' is bash-only
            subprocess.run(
                ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                 f'root@{self.gpu_droplet_ip}',
                 'bash -c "cd /opt/goldventure && source venv/bin/activate && nohup python gpu_worker.py > /var/log/gpu_worker.log 2>&1 &"'],
                timeout=60
            )

            # Confirm the process actually survived. Launching it always
            # "succeeds" — nohup returns immediately — so a worker that dies on
            # a bad config used to report success, reset worker_start_failures,
            # and be restarted every 60s forever without MAX_WORKER_FAILURES
            # ever tripping.
            time.sleep(10)
            alive = subprocess.run(
                ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                 f'root@{self.gpu_droplet_ip}', 'pgrep -f "python gpu_worker.py"'],
                capture_output=True,
                timeout=20
            )
            if alive.returncode != 0:
                tail = subprocess.run(
                    ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                     f'root@{self.gpu_droplet_ip}', 'tail -5 /var/log/gpu_worker.log'],
                    capture_output=True,
                    timeout=20
                )
                logger.error("GPU worker exited immediately after start. Worker log:\n%s",
                             tail.stdout.decode(errors='replace').strip())
                return False

            logger.info("GPU worker started")
            return True

        except subprocess.TimeoutExpired:
            # SSH timeout during start - worker may still have started
            logger.warning("SSH timeout during worker start - checking if worker is running")
            try:
                check = subprocess.run(
                    ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                     f'root@{self.gpu_droplet_ip}', 'pgrep -f "python gpu_worker.py"'],
                    capture_output=True,
                    timeout=20
                )
                if check.returncode == 0:
                    logger.info("Worker is running despite SSH timeout")
                    return True
            except (subprocess.SubprocessError, OSError, subprocess.TimeoutExpired):
                pass  # SSH check failed, fall through to error logging
            logger.error("Worker start failed with timeout")
            return False

        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to start GPU worker (command failed): {e}")
            return False
        except subprocess.SubprocessError as e:
            logger.error(f"Failed to start GPU worker: {e}")
            return False

    def destroy_gpu_droplet(self) -> bool:
        """Destroy the GPU droplet"""
        if not self.gpu_droplet_id:
            return True

        logger.info(f"Destroying GPU droplet {self.gpu_droplet_id}...")

        try:
            self._api_request('DELETE', f'droplets/{self.gpu_droplet_id}')

            # Calculate cost
            if self.gpu_created_at:
                runtime_hours = (datetime.now() - self.gpu_created_at).total_seconds() / 3600
                estimated_cost = runtime_hours * 1.57  # RTX 6000 Ada rate
                logger.info(f"GPU droplet destroyed. Runtime: {runtime_hours:.2f}h, Est. cost: ${estimated_cost:.2f}")

            self.gpu_droplet_id = None
            self.gpu_droplet_ip = None
            self.gpu_droplet_private_ip = None
            self.gpu_created_at = None
            self._save_state()
            # The address goes back to DigitalOcean's pool; its database
            # access goes with it.
            self._prune_pg_hba()

            return True

        except Exception as e:
            logger.error(f"Failed to destroy GPU droplet: {e}")
            # If droplet not found (404), clear state anyway - it's already gone
            if '404' in str(e) or 'not_found' in str(e).lower():
                logger.warning("Droplet not found - clearing state (droplet was likely already destroyed)")
                self.gpu_droplet_id = None
                self.gpu_droplet_ip = None
                self.gpu_droplet_private_ip = None
                self.gpu_created_at = None
                self._save_state()
                self._prune_pg_hba()
                return True
            return False

    # What ends a boot hold early, each being how a boot that fails the same
    # way every time gets fixed: these two files (a pull), the service's
    # environment file (an operator edit), or a marker the operator touches
    # after a fix made elsewhere, such as the DO console.
    BOOT_FIX_FILES = (
        os.path.abspath(__file__),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'deploy', 'requirements-gpu.txt'),
    )
    BOOT_ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gpu_orchestrator.env')
    BOOT_RETRY_MARKER = '/var/run/gpu_orchestrator_retry'

    def _env_file_hash(self) -> str:
        try:
            with open(self.BOOT_ENV_FILE, 'rb') as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return ''

    def _record_boot_failure(self, reason: str) -> None:
        """Count a droplet that never reached a running worker; after
        MAX_BOOT_FAILURES in a row, hold off creating droplets."""
        self.boot_failures += 1
        logger.error(
            f"GPU boot failure {self.boot_failures}/{self.MAX_BOOT_FAILURES}: {reason}"
        )
        tripped = self.boot_failures >= self.MAX_BOOT_FAILURES and not self.boot_hold_until
        if tripped:
            now = datetime.now()
            self.boot_hold_until = now + timedelta(hours=self.BOOT_FAILURE_HOLD_HOURS)
            # Dated to the failing droplet's creation, not to now: a pull
            # that landed while it booted is a fix the next create would use.
            self.boot_hold_set_at = self._boot_started_at or now
            self.boot_hold_env_hash = self._env_file_hash()
            # A marker left from before this hold would lift it at once.
            try:
                os.remove(self.BOOT_RETRY_MARKER)
            except OSError:
                pass
        # The counter and the hold are what stop the loop: write them before
        # anything that can raise. The pending count below is a database
        # query after up to ten minutes of ssh waits on a connection nothing
        # has checked since the top of the loop.
        self._save_state()
        if not tripped:
            return
        try:
            pending = self.get_pending_heavy_jobs()
        except Exception as e:
            logger.warning(f"Could not count pending jobs for the boot-hold notice: {e}")
            pending = '?'
        text = (
            f"{self.boot_failures} GPU droplets in a row failed to boot; the last reason:\n"
            f"{reason}\n\n"
            f"No GPU droplet will be created until {self.boot_hold_until:%Y-%m-%d %H:%M} "
            f"(server time). {pending} heavy job(s) are pending.\n\n"
            f"The hold lifts on its own when a fix arrives: a pull that changes "
            f"deploy/requirements-gpu.txt or gpu_orchestrator.py, or an edit to "
            f"gpu_orchestrator.env. After a fix made elsewhere (the DO console), run\n"
            f"    touch {self.BOOT_RETRY_MARKER}\n"
            f"on the server; the next poll tries one droplet. No restart is needed.\n\n"
            f"Read /var/log/gpu_orchestrator.log; the cloud-init error lines are logged there."
        )
        logger.error(f"GPU boot hold until {self.boot_hold_until}: {text}")
        try:
            from core.email_service import EmailService
            EmailService.send_admin_notice('GPU droplets are not booting', text)
        except Exception as e:
            logger.error(f"Could not send the boot-hold notice: {e}")

    def _record_boot_success(self) -> None:
        """A worker is running: the streak is over. Called from the create
        path and from the health-check restart, which can rescue a droplet
        whose first worker start failed."""
        if not (self.boot_failures or self.boot_hold_until):
            return
        self._clear_boot_hold(
            f"a worker is running after {self.boot_failures} failed boot(s)", reset_count=True)

    def _clear_boot_hold(self, reason: str, reset_count: bool = False) -> None:
        log = logger.info if reset_count else logger.warning
        log(f"GPU boot hold cleared: {reason}")
        if reset_count:
            self.boot_failures = 0
        self.boot_hold_until = None
        self.boot_hold_set_at = None
        self.boot_hold_env_hash = ''
        self._hold_logged_at = None
        self._save_state()

    def _boot_hold_active(self) -> bool:
        """True while the boot-failure hold stands."""
        if not self.boot_hold_until:
            return False
        now = datetime.now()
        if now >= self.boot_hold_until:
            self._clear_boot_hold(
                f"hold expired; trying one droplet again (failures so far: {self.boot_failures})")
            return False
        if os.path.exists(self.BOOT_RETRY_MARKER):
            try:
                os.remove(self.BOOT_RETRY_MARKER)
            except OSError as e:
                logger.warning(f"Could not remove {self.BOOT_RETRY_MARKER}: {e}")
            self._clear_boot_hold(f"{self.BOOT_RETRY_MARKER} was touched")
            return False
        if self.boot_hold_set_at:
            for f in self.BOOT_FIX_FILES:
                try:
                    changed = datetime.fromtimestamp(os.path.getmtime(f)) > self.boot_hold_set_at
                except OSError:
                    continue
                if changed:
                    self._clear_boot_hold(f"{os.path.basename(f)} changed on disk")
                    return False
        if self.boot_hold_env_hash and self._env_file_hash() != self.boot_hold_env_hash:
            self._clear_boot_hold(f"{os.path.basename(self.BOOT_ENV_FILE)} changed")
            return False
        if self._hold_logged_at is None or time.time() - self._hold_logged_at > 3600:
            logger.warning(
                f"GPU boot hold until {self.boot_hold_until:%Y-%m-%d %H:%M}: not creating a droplet"
            )
            self._hold_logged_at = time.time()
        return True

    def should_create_gpu(self) -> bool:
        """Determine if we should spin up a GPU droplet"""
        if self.gpu_droplet_id:
            return False  # Already have one

        pending = self.get_pending_heavy_jobs()
        if pending <= 0:
            return False
        if self._boot_hold_active():
            return False
        reason = self._batch_reason(pending)
        if reason:
            if self._deferred_pending != pending:
                logger.info(f"Starting GPU: {reason}")
            self._deferred_pending = None
            return True
        if self._deferred_pending != pending:
            logger.info(
                f"{pending} job(s) pending; waiting for a batch day "
                f"(GPU_BATCH_DAYS={sorted(self.GPU_BATCH_DAYS)} from "
                f"{self.GPU_BATCH_START_HOUR:02d}:00 Toronto, queue quiet "
                f"{self.GPU_BATCH_SETTLE_MINUTES} min), "
                f"{self.GPU_BATCH_MIN_PENDING} pending or "
                f"{self.GPU_BATCH_MAX_WAIT_HOURS}h of waiting"
            )
            self._deferred_pending = pending
        return False

    _deferred_pending = None

    def _batch_reason(self, pending: int):
        """Why the queue should run now, or None to keep waiting.

        A job's time in the queue is its queued_at (set on creation and on
        every revive to pending), else its created_at for rows from before
        the field (2026-12-09): a revived job keeps its first created_at, and
        read by that a requeued job of months ago was overdue at once."""
        from zoneinfo import ZoneInfo
        from django.db.models.functions import Coalesce
        from django.utils import timezone as dj_tz
        now = dj_tz.now()
        today = datetime.now(ZoneInfo('America/Toronto'))
        pending_jobs = DocumentProcessingJob.objects.filter(
            status='pending', document_type__in=self.HEAVY_JOB_TYPES,
        ).annotate(in_queue_since=Coalesce('queued_at', 'created_at'))
        if today.weekday() in self.GPU_BATCH_DAYS and today.hour >= self.GPU_BATCH_START_HOUR:
            newest = pending_jobs.order_by('-in_queue_since').values_list('in_queue_since', flat=True).first()
            quiet_for = (now - newest).total_seconds() / 60 if newest else None
            if quiet_for is None or quiet_for >= self.GPU_BATCH_SETTLE_MINUTES:
                return f"batch day ({today:%A}), {pending} pending"
            return None  # jobs are still arriving; one droplet for all of them
        if pending >= self.GPU_BATCH_MIN_PENDING:
            return f"{pending} pending >= {self.GPU_BATCH_MIN_PENDING}"
        # Never-retried jobs only: a transient retry rides with the next
        # batch day rather than starting a droplet of its own.
        oldest = (
            pending_jobs.filter(retry_count=0)
            .order_by('in_queue_since').values_list('in_queue_since', flat=True).first()
        )
        if oldest is not None:
            waited = (now - oldest).total_seconds() / 3600
            if waited >= self.GPU_BATCH_MAX_WAIT_HOURS:
                return f"oldest job has waited {waited:.0f}h"
        return None

    def should_destroy_gpu(self) -> bool:
        """Determine if we should destroy the GPU droplet"""
        if not self.gpu_droplet_id:
            return False  # Nothing to destroy

        pending = self.get_pending_heavy_jobs()
        processing = self.get_processing_jobs()

        # Runtime caps, job-aware. The 2-hour cap used to fire regardless of a
        # job in flight: destroying mid-conversion releases the job, the retry
        # path requeues it, and the next droplet starts the same doomed pass —
        # a loop that burns a droplet-session per lap while never finishing.
        # Big documents are real (Scottie's 2020 assessment report: 63 honest
        # minutes, 2,995 chunks), so while a job is actively processing the
        # soft cap defers — up to the hard ceiling, which preserves the
        # runaway-cost protection the cap exists for.
        if self.gpu_created_at:
            runtime = (datetime.now() - self.gpu_created_at).total_seconds()
            if runtime > self.MAX_GPU_RUNTIME_HARD:
                logger.error(
                    f"HARD runtime ceiling ({self.MAX_GPU_RUNTIME_HARD/3600:.0f}h) exceeded "
                    f"with {processing} job(s) still processing — destroying anyway. "
                    "If this recurs on the same document, it is too large for the "
                    "pipeline and should be cancelled from /admin/document-queue."
                )
                return True
            if runtime > self.MAX_GPU_RUNTIME:
                if processing == 0:
                    logger.warning("Max GPU runtime exceeded and no job in flight, forcing destroy")
                    return True
                # Defer, but say so at most every 15 minutes rather than
                # once per 60-second poll.
                if (self._runtime_defer_logged_at is None
                        or (datetime.now() - self._runtime_defer_logged_at).total_seconds() > 900):
                    logger.info(
                        f"Runtime {runtime/3600:.1f}h exceeds the soft cap but "
                        f"{processing} job(s) are processing — deferring destroy"
                    )
                    self._runtime_defer_logged_at = datetime.now()

        # Check if queue is empty and idle timeout reached

        if pending == 0 and processing == 0:
            if self.last_job_completed_at:
                idle_time = (datetime.now() - self.last_job_completed_at).total_seconds()
                if idle_time > self.GPU_IDLE_TIMEOUT:
                    logger.info("GPU idle timeout reached, destroying")
                    return True
            else:
                # First time seeing empty queue
                self.last_job_completed_at = datetime.now()
        else:
            # Queue not empty, reset idle timer
            self.last_job_completed_at = None

        return False

    def _get_cloud_init_script(self) -> str:
        """Generate cloud-init script for GPU droplet setup.

        SECURITY: Credentials are NOT included here - they are transferred
        securely via SCP after the droplet boots (see _transfer_credentials).

        Package versions come from deploy/requirements-gpu.txt (exact pins,
        the versions the main server's requirements.txt proved against this
        codebase), inlined here so the droplet needs no access to the repo.
        Until 2026-10-31 every boot installed docling, crawl4ai, torch and
        playwright unpinned, so one bad upstream release would have broken
        the nightly batch. Raises OSError when the file cannot be read.
        """
        with open(self.GPU_REQUIREMENTS_PATH, encoding='utf-8') as f:
            requirements = f.read().strip()
        if 'REQS' in requirements.splitlines():
            raise OSError(f"{self.GPU_REQUIREMENTS_PATH} contains the heredoc terminator")
        head = '''#!/bin/bash
set -e

# Update system
apt-get update
apt-get install -y python3-pip python3-venv postgresql-client

# Create working directory with secure permissions
mkdir -p /opt/goldventure
chmod 700 /opt/goldventure
cd /opt/goldventure

# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies, exact pins (deploy/requirements-gpu.txt, inlined).
# chromadb dropped: the worker writes chunks to Postgres and no longer embeds
# or talks to the vector store. sentence-transformers is kept for now only
# because docling's GPU path needs torch and this is where it comes from on
# this image; dropping it needs a droplet cycle to verify, not a guess.
pip install --upgrade pip
cat > /opt/goldventure/requirements-gpu.txt <<'REQS'
''' + requirements + '''
REQS

# PyTorch with CUDA first, from PyTorch's own index, so the resolver below
# finds the pinned torch already satisfied and never swaps in PyPI's build.
# The old line used the cu121 index with no version: cu121 stops at torch
# 2.5, and because the unpinned `pip install docling` above it had already
# brought PyPI's torch in, that line was a no-op ("already satisfied").
pip install ''' + self.GPU_TORCH_PINS + ''' --index-url ''' + self.GPU_TORCH_INDEX_URL + '''
pip install -r /opt/goldventure/requirements-gpu.txt
# Browser binaries are installed per playwright version; the pin above and
# this line move together.
playwright install chromium

# Create placeholder for credentials (will be transferred via SCP)
touch /opt/goldventure/.env
chmod 600 /opt/goldventure/.env

# Signal ready for credential transfer
touch /opt/goldventure/.ready
'''
        return head

    # Main server's external IP for GPU workers to connect back
    # Use environment variable with fallback to current production IP
    MAIN_SERVER_IP = os.environ.get('MAIN_SERVER_IP', '137.184.168.166')
    # The address the GPU worker uses for PostgreSQL. Since 2026-10-23 this is
    # the main droplet's VPC address: both droplets are in tor1 and a droplet
    # created without vpc_uuid lands in the region's default VPC
    # (default-tor1, 10.118.0.0/20), which pg_hba.conf already trusts, so the
    # Cloud Firewall can close 5432 to everything but that range. The public
    # address stays MAIN_SERVER_IP for anything else.
    MAIN_SERVER_PRIVATE_IP = os.environ.get('MAIN_SERVER_PRIVATE_IP', '10.118.0.3')

    def _wait_for_cloud_init(self, timeout: int = 600) -> bool:
        """Wait for cloud-init to complete by checking for .ready file.

        SECURITY: Validates IP before using in SSH command.

        Args:
            timeout: Maximum seconds to wait (default 10 minutes)

        Returns:
            True if cloud-init completed, False if timed out
        """
        # Each boot reports its own failure: the last droplet's message
        # must not become this one's reason.
        self._last_cloud_init_error = ''
        if not self.gpu_droplet_ip:
            return False

        # SECURITY: Validate IP before using in SSH command
        is_valid, reason = validate_ip_for_ssh(self.gpu_droplet_ip)
        if not is_valid:
            logger.error(f"Cannot wait for cloud-init - IP validation failed: {reason}")
            return False

        start_time = time.time()
        check_interval = 15  # Check every 15 seconds

        while time.time() - start_time < timeout:
            try:
                result = subprocess.run(
                    ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                     f'root@{self.gpu_droplet_ip}',
                     # cloud-init reports 'error' the moment the script
                     # exits non-zero (set -e), and 'done' / 'degraded
                     # done' when it ended without writing .ready; those
                     # are final. 'degraded running' (cloud-init >= 23.4)
                     # is a recoverable warning from an earlier stage with
                     # the script still going, so it is not matched.
                     # The status is read BEFORE the file is tested
                     # (2026-12-09): the script's last line writes .ready
                     # and cloud-init reports done a moment later, so a
                     # status of done read first means .ready, if the script
                     # wrote it, is already there. Tested the other way
                     # round, a poll that tested just before the touch and
                     # read the status (a Python program, about a second to
                     # start) just after done took a good boot for a failed
                     # one: 2026-12-08 04:12, 'done' at 190 s, destroyed as
                     # boot failure 1/3; the next boot completed in 206 s.
                     's=$(cloud-init status 2>/dev/null | head -1); '
                     'test -f /opt/goldventure/.ready && echo READY || '
                     '{ case "$s" in *error*|*done*) echo "FAILED $s";; '
                     '*) echo WAITING;; esac; }'],
                    capture_output=True,
                    text=True,
                    timeout=30
                )

                if 'READY' in result.stdout:
                    elapsed = int(time.time() - start_time)
                    logger.info(f"Cloud-init completed in {elapsed}s")
                    return True

                if 'FAILED' in result.stdout:
                    elapsed = int(time.time() - start_time)
                    status = result.stdout.strip().split('FAILED', 1)[-1].strip()
                    logger.error(
                        f"Cloud-init failed after {elapsed}s ({status}); "
                        f"not waiting the remaining {timeout - elapsed}s"
                    )
                    self._last_cloud_init_error = self._cloud_init_error_lines()
                    if self._last_cloud_init_error:
                        logger.error("cloud-init-output.log:\n%s", self._last_cloud_init_error)
                    return False

                elapsed = int(time.time() - start_time)
                logger.info(f"Cloud-init still running... ({elapsed}s elapsed)")
                time.sleep(check_interval)

            except subprocess.TimeoutExpired:
                logger.warning("SSH timeout while checking cloud-init status")
                time.sleep(check_interval)
            except subprocess.SubprocessError as e:
                logger.warning(f"Error checking cloud-init status: {e}")
                time.sleep(check_interval)

        logger.error(f"Cloud-init timed out after {timeout}s")
        self._last_cloud_init_error = self._cloud_init_error_lines()
        if self._last_cloud_init_error:
            logger.error("cloud-init-output.log:\n%s", self._last_cloud_init_error)
        return False

    _last_cloud_init_error = ''

    def _cloud_init_error_lines(self) -> str:
        """The error lines of the droplet's cloud-init output, for the log and
        the boot-hold notice; '' when they cannot be read."""
        if not self.gpu_droplet_ip:
            return ''
        try:
            result = subprocess.run(
                ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                 f'root@{self.gpu_droplet_ip}',
                 'grep -a -E "^ERROR|^E: |Traceback|No matching distribution|"'
                 '"Could not find|command not found|failed" '
                 '/var/log/cloud-init-output.log | tail -8 | cut -c1-300; '
                 'echo "--- last lines ---"; tail -3 /var/log/cloud-init-output.log | cut -c1-300'],
                capture_output=True, text=True, timeout=30,
            )
            return result.stdout.strip()
        except (subprocess.SubprocessError, OSError) as e:
            logger.warning(f"Could not read cloud-init output: {e}")
            return ''

    def _ensure_credentials(self) -> bool:
        """Make sure the droplet has a populated .env, transferring if not.

        Cheap to call on every worker start: it only re-sends when the remote
        file is missing or empty, so the normal path costs one SSH round trip.
        """
        if not self.gpu_droplet_ip:
            return False

        is_valid, reason = validate_ip_for_ssh(self.gpu_droplet_ip)
        if not is_valid:
            logger.error(f"Cannot check credentials - IP validation failed: {reason}")
            return False

        try:
            result = subprocess.run(
                ['ssh', *self._ssh_opts(), '-o', 'ConnectTimeout=10',
                 f'root@{self.gpu_droplet_ip}',
                 'test -s /opt/goldventure/.env && echo populated || echo empty'],
                capture_output=True,
                timeout=20
            )
            if b'populated' in result.stdout:
                return True
            logger.warning("GPU droplet has no credentials — transferring before start")
        except (subprocess.SubprocessError, OSError) as e:
            # Fall through and transfer: an unreachable droplet fails the scp
            # too, and a re-transfer is harmless if the file was in fact fine.
            logger.warning(f"Could not verify droplet credentials ({e}); transferring anyway")

        return self._transfer_credentials()

    def _transfer_credentials(self) -> bool:
        """Securely transfer credentials to GPU droplet via SCP.

        This is called after the droplet boots, avoiding credential
        exposure in cloud-init logs.
        """
        if not self.gpu_droplet_ip:
            return False

        logger.info("Transferring credentials securely via SCP...")

        # Get password from environment, but use external IP for remote connection
        db_password = os.environ.get('DB_PASSWORD')

        if not db_password:
            logger.error("DB_PASSWORD must be set in environment")
            return False

        # The worker reaches PostgreSQL over the VPC (see MAIN_SERVER_PRIVATE_IP).
        # wait_for_droplet_ready already logged an error if the droplet's
        # private address is outside VPC_RANGE; repeat it here so the failure
        # sits next to the credentials that will not work.
        db_host = self.MAIN_SERVER_PRIVATE_IP
        if self.gpu_droplet_private_ip is None:
            # State written by a build before the private address was
            # recorded; wait_for_droplet_ready checked it when the droplet
            # came up, so this is not an alarm.
            logger.info(f"Worker DB_HOST={db_host}; droplet private address not on record")
        elif not self._in_vpc(self.gpu_droplet_private_ip):
            logger.error(
                f"Handing the worker DB_HOST={db_host} although its private address "
                f"{self.gpu_droplet_private_ip!r} is not in {self.VPC_RANGE}"
            )

        # Create temporary env file locally
        env_content = f"""# GPU Worker Environment - Securely Transferred
DB_HOST={db_host}
DB_PORT=5432
DB_NAME=goldventure
DB_USER=goldventure
DB_PASSWORD={db_password}
"""

        import tempfile
        with tempfile.NamedTemporaryFile(mode='w', suffix='.env', delete=False) as f:
            f.write(env_content)
            temp_env_path = f.name

        try:
            # Transfer credentials via SCP
            result = subprocess.run(
                ['scp', *self._ssh_opts(),
                 '-o', 'ConnectTimeout=30',
                 temp_env_path,
                 f'root@{self.gpu_droplet_ip}:/opt/goldventure/.env'],
                capture_output=True,
                timeout=60
            )

            if result.returncode != 0:
                logger.error(f"Failed to transfer credentials: {result.stderr.decode()}")
                return False

            # Set proper permissions on remote file
            chmod_result = subprocess.run(
                ['ssh', *self._ssh_opts(),
                 f'root@{self.gpu_droplet_ip}',
                 'chmod 600 /opt/goldventure/.env'],
                capture_output=True,
                timeout=30
            )
            if chmod_result.returncode != 0:
                logger.warning(f"Failed to set .env permissions: {chmod_result.stderr.decode()}")

            logger.info("Credentials transferred securely")
            return True

        finally:
            # Clean up local temp file
            os.unlink(temp_env_path)

    def cleanup_orphaned_droplets(self):
        """Destroy any GPU droplets that are orphaned OR older than MAX_GPU_RUNTIME.
        This is a hard safety limit that works even if the orchestrator restarts."""
        try:
            # Filter by name rather than tag_name: see DROPLET_NAME_PREFIX.
            droplets = self._list_prefixed_droplets()

            for droplet in droplets:
                droplet_id = str(droplet.get('id'))
                droplet_age_seconds = self._droplet_age_seconds(droplet)

                # HARD SAFETY: destroy any gpu-worker droplet past its limit.
                # The tracked droplet gets the hard ceiling: the orchestrator
                # restarts on every venv swap, and the 2 h soft cap here used
                # to kill it mid-job while should_destroy_gpu would have
                # deferred (audit 2026-10-24). Untracked ones keep 2 h.
                limit = (self.MAX_GPU_RUNTIME_HARD if droplet_id == self.gpu_droplet_id
                         else self.MAX_GPU_RUNTIME)
                if droplet_age_seconds > limit:
                    logger.warning(f"GPU droplet {droplet_id} is {droplet_age_seconds/3600:.1f} hours old (exceeds {limit/3600:.1f}h limit), destroying!")
                    self._api_request('DELETE', f'droplets/{droplet_id}')
                    logger.info(f"Destroyed old droplet {droplet_id}")
                    # Also clear local state if this was our tracked droplet
                    if droplet_id == self.gpu_droplet_id:
                        self.gpu_droplet_id = None
                        self.gpu_droplet_ip = None
                        self.gpu_droplet_private_ip = None
                        self.gpu_created_at = None
                        self._save_state()
                    continue

                # If not tracking this droplet and it's not ours, destroy it
                if droplet_id != self.gpu_droplet_id:
                    logger.warning(f"Found orphaned GPU droplet {droplet_id}, destroying to stop costs")
                    self._api_request('DELETE', f'droplets/{droplet_id}')
                    logger.info(f"Destroyed orphaned droplet {droplet_id}")

            # A saved id that DO no longer lists is a droplet whose create
            # errored (or that was destroyed while we were down). Trusting it
            # sent a restart on 2026-09-17 through three "worker not healthy"
            # rounds — three minutes — before the destroy's 404 cleared it.
            listed_ids = {str(d.get('id')) for d in droplets}
            if self.gpu_droplet_id and str(self.gpu_droplet_id) not in listed_ids:
                logger.warning(
                    f"Saved droplet {self.gpu_droplet_id} is not in the account; "
                    f"clearing state"
                )
                self.gpu_droplet_id = None
                self.gpu_droplet_ip = None
                self.gpu_droplet_private_ip = None
                self.gpu_created_at = None
                self._save_state()

            if not droplets:
                logger.info("No orphaned GPU droplets found")
            elif self.gpu_droplet_id:
                logger.info(f"Found tracked GPU droplet: {self.gpu_droplet_id}")

        except Exception as e:
            logger.error(f"Error cleaning up orphaned droplets: {e}")

    def run(self):
        """Main orchestrator loop"""
        # First, clean up any orphaned droplets to prevent runaway costs
        self.cleanup_orphaned_droplets()
        self._last_sweep_at = time.time()

        logger.info("GPU Orchestrator starting...")

        while True:
            try:
                # Close stale database connections to prevent "connection already closed" errors
                # This is necessary for long-running processes that may outlive DB connection timeouts
                connection.close_if_unusable_or_obsolete()

                # Check if we need to create GPU droplet
                if self.should_create_gpu():
                    if self.create_gpu_droplet():
                        if self.wait_for_droplet_ready():
                            # Wait for cloud-init to complete (checks for .ready file)
                            logger.info("Waiting for GPU droplet initialization (cloud-init)...")
                            if self._wait_for_cloud_init():
                                # Transfer credentials securely (not via cloud-init)
                                if self._transfer_credentials():
                                    if self.start_gpu_worker():
                                        self._record_boot_success()
                                    else:
                                        # The health-check path below retries
                                        # the worker; the boot itself is done.
                                        # A worker that keeps dying trips
                                        # MAX_WORKER_FAILURES there.
                                        self._record_boot_failure(
                                            'worker did not start on the new droplet')
                                else:
                                    logger.error("Failed to transfer credentials, destroying droplet")
                                    self.destroy_gpu_droplet()
                                    self._record_boot_failure('credential transfer failed')
                            else:
                                logger.error("Cloud-init failed or timed out, destroying droplet")
                                self.destroy_gpu_droplet()
                                detail = self._last_cloud_init_error or 'no cloud-init output read'
                                self._record_boot_failure(f'cloud-init did not finish: {detail}')
                        elif self.gpu_droplet_id:
                            # Boot timed out with the droplet still on the
                            # books: tear it down now rather than paying for it
                            # until the worker-failure path gives up. (A 404
                            # during the wait has already cleared the id.)
                            logger.error("Droplet never became ready, destroying it")
                            self.destroy_gpu_droplet()
                            self._record_boot_failure('droplet never became ready')

                # Check if we should destroy GPU droplet
                if self.should_destroy_gpu():
                    self.destroy_gpu_droplet()

                # cleanup_orphaned_droplets() runs at startup only; the runtime
                # caps are should_destroy_gpu()'s. The hourly sweep below is the
                # one in-loop check: it touches nothing this process tracks, and
                # the lock file keeps the orchestrator single-instance, so there
                # is no second orchestrator whose droplet it could destroy.
                if time.time() - self._last_sweep_at >= self.SWEEP_INTERVAL:
                    self.sweep_untracked_droplets()
                    self._last_sweep_at = time.time()

                # Check GPU worker health if active and there's work to do
                pending = self.get_pending_heavy_jobs()
                processing = self.get_processing_jobs()

                if self.gpu_droplet_id:
                    # Restart the worker when there's work pending OR claimed:
                    # if the worker died mid-job the job stays 'processing',
                    # pending is 0, and neither the restart path nor the idle
                    # timer fired — the droplet billed idle for up to ~90 min
                    # until cleanup_stuck_jobs failed the job.
                    if (pending > 0 or processing > 0) and not self.check_gpu_worker_health():
                        logger.warning("GPU worker not healthy and work pending, attempting restart...")
                        # No worker process exists (pgrep found none), so any
                        # 'processing' job is orphaned — release it back to
                        # pending so the restarted worker re-claims it instead
                        # of leaving it wedged until cleanup_stuck_jobs' 90-min
                        # threshold while the droplet bills idle.
                        if processing > 0:
                            released = DocumentProcessingJob.objects.filter(
                                status='processing',
                                document_type__in=self.HEAVY_JOB_TYPES
                            ).update(status='pending', progress_message='Released after worker crash')
                            logger.warning(f"Released {released} orphaned processing job(s) back to pending")
                        if self.start_gpu_worker():
                            self.worker_start_failures = 0  # Reset on success
                            # A droplet whose first worker start failed
                            # was counted as a boot failure; a worker
                            # running on it now says the boot was fine.
                            self._record_boot_success()
                        else:
                            self.worker_start_failures += 1
                            logger.error(f"Worker start failed ({self.worker_start_failures}/{self.MAX_WORKER_FAILURES})")

                            if self.worker_start_failures >= self.MAX_WORKER_FAILURES:
                                logger.error("Too many worker failures, destroying droplet to stop costs")
                                self.destroy_gpu_droplet()
                                self.worker_start_failures = 0

                # Log status
                logger.debug(f"Queue status: {pending} pending, {processing} processing, GPU active: {bool(self.gpu_droplet_id)}")

            except Exception as e:
                logger.error(f"Orchestrator error: {e}")

            time.sleep(self.POLL_INTERVAL)


def main():
    """Entry point with exclusive lock"""
    # Acquire lock to prevent multiple instances
    if not acquire_lock():
        logger.error("Failed to acquire lock. Exiting.")
        sys.exit(1)

    # Register cleanup on exit
    atexit.register(release_lock)

    try:
        orchestrator = GPUOrchestrator()
        orchestrator.run()
    finally:
        release_lock()


if __name__ == '__main__':
    main()
