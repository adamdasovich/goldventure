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
"""
import logging
import threading

from django.conf import settings

logger = logging.getLogger(__name__)

_client = None
_client_lock = threading.Lock()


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
                from typesafe_sdk import TypeSafeClient
                _client = TypeSafeClient(
                    api_key=settings.TYPESAFE_API_KEY,
                    base_url=getattr(settings, 'TYPESAFE_BASE_URL', '') or None,
                    model=_conf('MODEL', 'jev-latest'),
                    timeout=_conf('TIMEOUT', 10.0),
                )
    return _client


def ask(state, questions, *, purpose: str = ''):
    """
    One ``system_one`` call. Returns the SystemOneResponse, or None when Jev is
    disabled or the call fails for any reason. Callers must treat None as
    "no opinion" and fall back to their deterministic path; a classifier
    outage must never stop a scrape.

    The SDK already retries 429/529 and connection errors twice with backoff.
    """
    client = get_client()
    if client is None:
        return None
    try:
        response = client.system_one(state, questions)
    except Exception as exc:  # noqa: BLE001 - any SDK/network error means "no opinion"
        logger.warning("Jev call failed (%s): %s: %s", purpose or 'unspecified', type(exc).__name__, exc)
        return None
    logger.debug(
        "Jev %s: model=%s input_tokens=%s",
        purpose or 'call', response.model, getattr(response.usage, 'input_tokens', '?'),
    )
    return response


def reset_client() -> None:
    """Drop the cached client (tests, key rotation)."""
    global _client
    with _client_lock:
        _client = None
