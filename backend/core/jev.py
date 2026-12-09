"""
Thin wrapper around the TypeSafe SDK for Jev, a "System One" decision model.

Jev is not a language model. It takes a text/JSON ``state`` plus a map of typed
questions (``Noul`` yes/no probability, ``Choice`` over a fixed option set,
``Score`` on an ordered rubric) and returns probabilities, never prose. It
cannot hallucinate a value outside the declared type, it answers every
question in one parallel pass, and it costs $0.042 per million input tokens
with output free. Docs: https://docs.typesafe.ai/api

What it is bad at (docs.typesafe.ai/model-jaggedness/jev-1.13): arithmetic,
comparing dates, counting, multi-step reasoning, and text that tries to steer
it. Ask it for a judgment a knowledgeable reader makes in a second, keep
thresholds and side effects in code.

Configuration (settings.py):
    TYPESAFE_API_KEY   required; without it every caller takes its keyword path
    TYPESAFE_BASE_URL  optional; https://openrouter.ai/api routes through
                       OpenRouter with an OpenRouter key, empty = TypeSafe direct
    JEV['ENABLED']     kill switch, JEV_ENABLED=false in .env
    JEV['MODEL']       'jev-latest' unless pinned

The client is built lazily on first use in each process, never at import:
Celery prefork forks after importing tasks, and an httpx pool created before
the fork would be shared across children.

Outages: one attempt plus one retry per call (the SDK default of two retries
with a 10s timeout made a dead endpoint cost ~35s per release), and after
BREAKER_FAILURES consecutive failures the process stops calling for
BREAKER_OPEN_SECONDS so a scrape of thirty releases loses under a minute, not
a quarter of an hour. Both are per process; each Celery child has its own.
"""
import logging
import threading
import time

from django.conf import settings

logger = logging.getLogger(__name__)

_client = None
_client_lock = threading.Lock()

BREAKER_FAILURES = 3
BREAKER_OPEN_SECONDS = 600
_consecutive_failures = 0
_breaker_open_until = 0.0


def _conf(key, default=None):
    return getattr(settings, 'JEV', {}).get(key, default)


def is_enabled() -> bool:
    return bool(getattr(settings, 'TYPESAFE_API_KEY', '')) and bool(_conf('ENABLED', True))


def get_client():
    """Process-wide TypeSafeClient, or None when Jev is not configured."""
    global _client
    if not is_enabled():
        return None
    if _client is None:
        with _client_lock:
            if _client is None:
                from typesafe_sdk import RetryPolicy, TypeSafeClient
                _client = TypeSafeClient(
                    api_key=settings.TYPESAFE_API_KEY,
                    base_url=getattr(settings, 'TYPESAFE_BASE_URL', '') or None,
                    model=_conf('MODEL', 'jev-latest'),
                    timeout=_conf('TIMEOUT', 10.0),
                    retry=RetryPolicy(max_retries=1),
                )
    return _client


def breaker_open() -> bool:
    return time.monotonic() < _breaker_open_until


def _record_failure() -> None:
    global _consecutive_failures, _breaker_open_until
    _consecutive_failures += 1
    if _consecutive_failures >= BREAKER_FAILURES:
        _breaker_open_until = time.monotonic() + BREAKER_OPEN_SECONDS
        logger.warning(
            "Jev: %d consecutive failures, not calling for %ds", _consecutive_failures, BREAKER_OPEN_SECONDS,
        )


def _record_success() -> None:
    global _consecutive_failures, _breaker_open_until
    _consecutive_failures = 0
    _breaker_open_until = 0.0


def ask(state, questions, *, purpose: str = ''):
    """
    One ``system_one`` call. Returns the SystemOneResponse, or None when Jev is
    disabled, the breaker is open, or the call fails for any reason. Callers
    must treat None as "no opinion" and fall back to their deterministic path;
    a classifier outage must never stop a scrape.
    """
    if breaker_open():
        return None
    try:
        client = get_client()
    except ImportError as exc:
        logger.warning("Jev unavailable: %s", exc)
        return None
    if client is None:
        return None
    try:
        response = client.system_one(state, questions)
    except Exception as exc:  # noqa: BLE001 - any SDK/network error means "no opinion"
        # Celery's soft time limit arrives as an Exception subclass raised
        # inside whatever is running; it belongs to the task, not to us.
        if type(exc).__name__ == 'SoftTimeLimitExceeded':
            raise
        _record_failure()
        logger.warning("Jev call failed (%s): %s: %s", purpose or 'unspecified', type(exc).__name__, exc)
        return None
    _record_success()
    logger.debug(
        "Jev %s: model=%s input_tokens=%s",
        purpose or 'call', response.model, getattr(response.usage, 'input_tokens', '?'),
    )
    return response


def company_label(company) -> str:
    """How a state names `company`: its name, and its former names when it
    has any, "Auro Metals Inc. (formerly Tincorp Metals Inc.)". '' for None.

    Jev reads `company` literally, so a headline under a former name read as
    another company's news: of 615 such headlines at the 35 companies with a
    former name (replay of 2026-12-08), 136 were item_kind 'unrelated' at
    0.75 or more and real financings were read at about 0.2; named this way,
    none was unrelated and the financings read 0.9 or more, while 400 other
    releases of the same companies kept their item kind (the one change was
    also a former name) and moved only at a threshold's edge."""
    if company is None:
        return ''
    return label_of(getattr(company, 'name', '') or '', getattr(company, 'former_names_list', None) or [])


def label_of(name: str, former_names) -> str:
    """company_label from the parts: a name and its former names, most
    recent first (Company.former_names_list), or the raw `former_names`
    text, one per line."""
    name = (name or '').strip()
    if isinstance(former_names, str):
        former_names = former_names.splitlines()
    former = [f.strip() for f in former_names or () if f and f.strip() and f.strip().casefold() != name.casefold()]
    if not name or not former:
        return name
    return f"{name} (formerly {'; earlier '.join(former)})"


def reset_client() -> None:
    """Drop the cached client and close the breaker (tests, key rotation)."""
    global _client
    with _client_lock:
        _client = None
    _record_success()
