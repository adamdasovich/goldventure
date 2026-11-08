"""core.chroma_client: one HttpClient per process and read timeout.

    ./venv/bin/python manage.py test core.tests_chroma_client --noinput

SimpleTestCase: chromadb.HttpClient and the heartbeat are mocked, nothing
reaches a Chroma server and no test database is created.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
from django.test import SimpleTestCase

from core import chroma_client as cc


def _factory():
    """A stand-in for chromadb.HttpClient whose clients carry a real httpx
    session, as chromadb 1.3.7's do (client._server._session)."""
    def make(**_kwargs):
        return SimpleNamespace(_server=SimpleNamespace(_session=httpx.Client(timeout=None)))
    return MagicMock(side_effect=make)


class ChromaClientTests(SimpleTestCase):

    def test_one_client_per_process(self):
        factory = _factory()
        with patch('chromadb.HttpClient', factory):
            first = cc.chroma_client()
            second = cc.chroma_client()
        self.assertIs(first, second)
        factory.assert_called_once()
        # No bound asked for: chromadb's own unbounded session is left alone.
        self.assertIsNone(first._server._session.timeout.read)

    def test_a_bounded_client_is_its_own_and_checks_the_heartbeat_first(self):
        factory = _factory()
        order = []
        factory.side_effect = lambda **kw: order.append('build') or SimpleNamespace(
            _server=SimpleNamespace(_session=httpx.Client(timeout=None)))
        with patch('chromadb.HttpClient', factory), \
                patch.object(cc, 'heartbeat', side_effect=lambda t: order.append(f'heartbeat {t}')):
            plain = cc.chroma_client()
            bounded = cc.chroma_client(read_timeout=7)
            again = cc.chroma_client(read_timeout=7)
        self.assertIsNot(plain, bounded)
        self.assertIs(bounded, again)
        self.assertEqual(order, ['build', 'heartbeat 7', 'build'])
        self.assertEqual(bounded._server._session.timeout.read, 7)
        self.assertEqual(bounded._server._session.timeout.connect, cc.CONNECT_TIMEOUT_S)
        self.assertIsNone(plain._server._session.timeout.read)

    def test_a_failed_heartbeat_builds_and_caches_nothing(self):
        factory = _factory()
        with patch('chromadb.HttpClient', factory), \
                patch.object(cc, 'heartbeat', side_effect=httpx.ConnectTimeout('down')):
            with self.assertRaises(httpx.ConnectTimeout):
                cc.chroma_client(read_timeout=9)
        factory.assert_not_called()
        self.assertNotIn((factory, 9), cc._clients)

    def test_a_patched_factory_never_leaks_into_later_callers(self):
        mock_factory = _factory()
        with patch('chromadb.HttpClient', mock_factory):
            mocked = cc.chroma_client(read_timeout=None)
        real_factory = _factory()
        with patch('chromadb.HttpClient', real_factory):
            other = cc.chroma_client(read_timeout=None)
        self.assertIsNot(mocked, other)


def _processor():
    """NewsContentProcessor without its tokenizer download (as tests_fix_c)."""
    from mcp_servers.news_content_processor import NewsContentProcessor
    proc = NewsContentProcessor.__new__(NewsContentProcessor)
    proc._chroma_client = None
    return proc


class NewsContentProcessorClientTests(SimpleTestCase):
    """A processor is built per release body and per chat request; each one
    used to leave its own HttpClient in chromadb for the worker's life."""

    def test_processors_share_the_process_client(self):
        from mcp_servers.news_content_processor import HEARTBEAT_TIMEOUT_S
        factory = _factory()
        with patch('chromadb.HttpClient', factory), patch.object(cc, 'heartbeat') as beat:
            first, second = _processor(), _processor()
            self.assertIs(first.chroma_client, second.chroma_client)
            self.assertIs(first.chroma_client, cc.chroma_client())
        factory.assert_called_once()
        self.assertEqual([c.args for c in beat.call_args_list], [(HEARTBEAT_TIMEOUT_S,)] * 2)

    def test_a_failed_heartbeat_is_checked_again_on_next_use(self):
        factory = _factory()
        proc = _processor()
        with patch('chromadb.HttpClient', factory), \
                patch.object(cc, 'heartbeat', side_effect=[httpx.ReadTimeout('wedged'), None]):
            with self.assertRaises(httpx.ReadTimeout):
                proc.chroma_client
            self.assertIsNone(proc._chroma_client)
            self.assertIs(proc.chroma_client, cc.chroma_client())
