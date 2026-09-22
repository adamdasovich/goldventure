"""
Host resource guard for batch pipelines.

Nothing in the platform checked free memory or load before starting work;
the caps were all on the consuming side (systemd MemoryMax per Celery unit)
and the failure mode was the whole box thrashing — see the 2026-09-14 API
hang, when an embedding crawl and production did not fit in 8 GB together.
The droplet is now 8 vCPU / 16 GB, which is room to run the financial hunt
alongside the technical chain, but only while something watches the margin.

This module reads /proc directly (no psutil dependency) and answers one
question: is there headroom to start the next unit of work? Batch tasks call
`wait_for_headroom()` between companies and stop the run — leaving the rest
for tomorrow — if the box stays busy.

Thresholds come from settings.FINANCIAL_PIPELINE and default to values
sized for the 16 GB box. On a host without /proc (local Windows dev) every
reading is None and the guard always answers yes.
"""

import logging
import os
import time
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULTS = {
    # Refuse to start a company crawl below this much MemAvailable. A scrape
    # slot with Chromium is ~1 GB; 2.5 GB leaves the two other slots and
    # gunicorn's next worker recycle room.
    'MIN_FREE_MEMORY_MB': 2500,
    # 1-minute load average divided by CPU count. 0.9 on 8 vCPUs is load 7.2:
    # the four scrape slots at ~1.4 cores each plus Postgres.
    'MAX_LOAD_PER_CPU': 0.9,
    # /proc/pressure/memory 'some avg60': the share of the last minute in
    # which at least one task stalled on memory. 20% is the point at which
    # the 2026-08-20 batch was measurably slowing everything else.
    'MAX_MEMORY_PSI_SOME_AVG60': 20.0,
    # How long a task waits for headroom before giving up the run.
    'RESOURCE_WAIT_MAX_S': 180,
    'RESOURCE_WAIT_POLL_S': 15,
}


def _settings() -> Dict:
    try:
        from django.conf import settings
        cfg = getattr(settings, 'FINANCIAL_PIPELINE', {}) or {}
    except Exception:
        cfg = {}
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    return merged


def _read_meminfo() -> Dict[str, int]:
    out: Dict[str, int] = {}
    try:
        with open('/proc/meminfo') as fh:
            for line in fh:
                key, _, rest = line.partition(':')
                parts = rest.split()
                if parts and parts[0].isdigit():
                    out[key.strip()] = int(parts[0])  # kB
    except (OSError, ValueError):
        pass
    return out


def _read_psi_memory() -> Optional[float]:
    """'some avg60' from /proc/pressure/memory, or None."""
    try:
        with open('/proc/pressure/memory') as fh:
            for line in fh:
                if line.startswith('some'):
                    for token in line.split():
                        if token.startswith('avg60='):
                            return float(token[6:])
    except (OSError, ValueError):
        pass
    return None


def snapshot() -> Dict:
    """Current host readings. Every value is None where unreadable."""
    mem = _read_meminfo()
    load1 = load5 = None
    try:
        load1, load5, _ = os.getloadavg()
    except (OSError, AttributeError):
        pass
    cpu_count = os.cpu_count() or 1
    kb = lambda key: (mem[key] // 1024) if key in mem else None  # noqa: E731
    swap_total, swap_free = kb('SwapTotal'), kb('SwapFree')
    return {
        'available': bool(mem) and load1 is not None,
        'mem_total_mb': kb('MemTotal'),
        'mem_available_mb': kb('MemAvailable'),
        'swap_used_mb': (swap_total - swap_free) if swap_total is not None and swap_free is not None else None,
        'load1': round(load1, 2) if load1 is not None else None,
        'load5': round(load5, 2) if load5 is not None else None,
        'cpu_count': cpu_count,
        'memory_psi_some_avg60': _read_psi_memory(),
        'sampled_at': time.time(),
    }


def check_headroom(snap: Optional[Dict] = None) -> Tuple[bool, str]:
    """(ok, reason) against the configured thresholds."""
    cfg = _settings()
    snap = snap or snapshot()
    if not snap.get('available'):
        return True, 'resource readings unavailable on this host; not enforced'

    free = snap.get('mem_available_mb')
    if free is not None and free < cfg['MIN_FREE_MEMORY_MB']:
        return False, f"{free} MB available, below the {cfg['MIN_FREE_MEMORY_MB']} MB floor"

    load1 = snap.get('load1')
    cpus = snap.get('cpu_count') or 1
    if load1 is not None and load1 > cfg['MAX_LOAD_PER_CPU'] * cpus:
        return False, f"load1 {load1} exceeds {cfg['MAX_LOAD_PER_CPU']} x {cpus} CPUs"

    psi = snap.get('memory_psi_some_avg60')
    if psi is not None and psi > cfg['MAX_MEMORY_PSI_SOME_AVG60']:
        return False, f"memory pressure some/avg60 {psi}% exceeds {cfg['MAX_MEMORY_PSI_SOME_AVG60']}%"

    return True, (f"{free} MB free, load1 {load1}/{cpus} CPUs"
                  + (f", psi {psi}%" if psi is not None else ''))


def wait_for_headroom(max_wait_s: Optional[int] = None,
                      poll_s: Optional[int] = None) -> Tuple[bool, int, Dict]:
    """
    Block until the host has headroom or the wait expires.

    Returns (ok, seconds_waited, last_snapshot). Callers that get ok=False
    should end the run rather than push on: the point is to yield to
    whatever is already using the box.
    """
    cfg = _settings()
    max_wait_s = cfg['RESOURCE_WAIT_MAX_S'] if max_wait_s is None else max_wait_s
    poll_s = cfg['RESOURCE_WAIT_POLL_S'] if poll_s is None else poll_s
    waited = 0
    snap = snapshot()
    ok, reason = check_headroom(snap)
    while not ok and waited < max_wait_s:
        logger.info(f"[RESOURCE] Waiting for headroom: {reason}")
        time.sleep(poll_s)
        waited += poll_s
        snap = snapshot()
        ok, reason = check_headroom(snap)
    if not ok:
        logger.warning(f"[RESOURCE] No headroom after {waited}s: {reason}")
    return ok, waited, snap


class RunMeter:
    """Accumulates the extremes of the snapshots seen during one run."""

    def __init__(self):
        self.mem_min: Optional[int] = None
        self.mem_max: Optional[int] = None
        self.load_max: Optional[float] = None
        self.psi_max: Optional[float] = None
        self.waits_s = 0
        self.samples = 0

    def observe(self, snap: Dict, waited_s: int = 0):
        self.samples += 1
        self.waits_s += waited_s
        free = snap.get('mem_available_mb')
        if free is not None:
            self.mem_min = free if self.mem_min is None else min(self.mem_min, free)
            self.mem_max = free if self.mem_max is None else max(self.mem_max, free)
        load1 = snap.get('load1')
        if load1 is not None:
            self.load_max = load1 if self.load_max is None else max(self.load_max, load1)
        psi = snap.get('memory_psi_some_avg60')
        if psi is not None:
            self.psi_max = psi if self.psi_max is None else max(self.psi_max, psi)

    def as_dict(self) -> Dict:
        return {
            'mem_available_min_mb': self.mem_min,
            'mem_available_max_mb': self.mem_max,
            'load1_max': self.load_max,
            'memory_psi_max': self.psi_max,
            'resource_waits_seconds': self.waits_s,
            'samples': self.samples,
        }
