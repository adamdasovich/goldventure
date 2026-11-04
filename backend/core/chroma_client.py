"""
One chromadb HttpClient per process, for the code that runs inside a long-lived
gunicorn or Celery worker.

chromadb 1.3.7 gives every `chromadb.HttpClient(...)` a fresh random identity
(SharedSystemClient._get_identifier_from_settings: a uuid4 for FastAPI
clients), and each one leaves its System, with an httpx connection pool, in
the class-level `SharedSystemClient._identifier_to_system` for the life of the
process: three per client, measured on the server on 2026-11-04, nothing ever
removes them. The profile lookup, the company screener tool, the vector
cleanup signal and the news embed task each built one per call, so a worker's
cache grew with every company page, screener question and embed run until the
worker was recycled.

`chroma_client()` builds the client once and hands the same one back. Short-
lived processes (management commands, the chromadb_isolated subprocess) can
keep building their own.

`read_timeout` gives the client's HTTP session a bound. chromadb builds that
session with httpx `timeout=None` and has no setting to change it, so it is
set on the session after construction (private attributes, checked: a
chromadb that renames them gets no timeout rather than an error). Because
construction itself makes requests (the tenant and identity checks) on the
unbounded session, a bounded client is built only after a bounded heartbeat
answers. Each distinct `read_timeout` is its own client, so bounding one
caller never bounds another.
"""
import logging
import os
import threading

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 5.0

_lock = threading.Lock()
_clients = {}


def _host_port():
    return os.environ.get('CHROMA_HOST', 'localhost'), int(os.environ.get('CHROMA_PORT', 8002))


def heartbeat(read_timeout):
    """One bounded GET of Chroma's heartbeat; raises if it does not answer."""
    import httpx

    host, port = _host_port()
    httpx.get(f'http://{host}:{port}/api/v2/heartbeat',
              timeout=httpx.Timeout(read_timeout, connect=CONNECT_TIMEOUT_S)).raise_for_status()


def _bound_session(client, read_timeout):
    import httpx

    session = getattr(getattr(client, '_server', None), '_session', None)
    if isinstance(session, httpx.Client):
        session.timeout = httpx.Timeout(read_timeout, connect=CONNECT_TIMEOUT_S)
    else:
        logger.warning('chroma_client: no httpx session on the client; read_timeout %s not applied',
                       read_timeout)


def chroma_client(read_timeout=None):
    """
    This process's HttpClient for CHROMA_HOST:CHROMA_PORT, built on first use.

    `read_timeout` (seconds): None keeps chromadb's own unbounded session (the
    callers that wrote and read without a bound before still do); a number
    bounds this client's requests, and the first call checks the heartbeat
    before building it.

    The cache is keyed on `chromadb.HttpClient` too, so a test that patches
    it gets its own mock client and never leaves one behind for the next.
    """
    import chromadb

    factory = chromadb.HttpClient
    key = (factory, read_timeout)
    client = _clients.get(key)
    if client is not None:
        return client
    with _lock:
        client = _clients.get(key)
        if client is None:
            from chromadb.config import Settings as ChromaSettings

            if read_timeout is not None:
                heartbeat(read_timeout)
            host, port = _host_port()
            client = factory(host=host, port=port, settings=ChromaSettings(anonymized_telemetry=False))
            if read_timeout is not None:
                _bound_session(client, read_timeout)
            _clients[key] = client
    return client
