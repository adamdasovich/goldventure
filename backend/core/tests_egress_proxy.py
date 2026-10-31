"""
Egress proxy plumbing (mcp_servers/egress_proxy.py): the setting and
Company.use_egress_proxy together pick the proxy; each fetch route gets its
transport's form of it, and nothing gets one without both.
"""
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from mcp_servers import egress_proxy, management_scraper, website_crawler

PROXY = 'http://user:s3cret@proxy.example:8080'


def _company(flag):
    return SimpleNamespace(name='Solitario Resources', use_egress_proxy=flag)


class ProxyDecisionTests(SimpleTestCase):
    @override_settings(SCRAPER_EGRESS_PROXY_URL=PROXY)
    def test_the_flag_and_the_setting_together_pick_the_proxy(self):
        self.assertEqual(egress_proxy.proxy_url_for(_company(True)), PROXY)

    @override_settings(SCRAPER_EGRESS_PROXY_URL=PROXY)
    def test_a_company_without_the_flag_goes_direct(self):
        self.assertEqual(egress_proxy.proxy_url_for(_company(False)), '')
        self.assertEqual(egress_proxy.proxy_url_for(None), '')

    @override_settings(SCRAPER_EGRESS_PROXY_URL='')
    def test_the_flag_alone_goes_direct_until_a_proxy_is_bought(self):
        self.assertEqual(egress_proxy.proxy_url_for(_company(True)), '')

    @override_settings(SCRAPER_EGRESS_PROXY_URL=PROXY)
    def test_the_log_line_names_the_company_and_the_host_but_never_the_credentials(self):
        with self.assertLogs('mcp_servers.egress_proxy', 'INFO') as logs:
            egress_proxy.proxy_url_for(_company(True), 'team pages')
        line = '\n'.join(logs.output)
        self.assertIn('Solitario Resources', line)
        self.assertIn('team pages', line)
        self.assertIn('proxy.example:8080', line)
        self.assertNotIn('s3cret', line)
        self.assertNotIn('user:', line)

    @override_settings(SCRAPER_EGRESS_PROXY_URL=PROXY)
    def test_the_direct_route_logs_nothing(self):
        with self.assertNoLogs('mcp_servers.egress_proxy', 'INFO'):
            egress_proxy.proxy_url_for(_company(False))


class PlainFetchTests(SimpleTestCase):
    """management_scraper._fetch_plain: `proxies=` reaches requests.get only
    with a proxy URL."""

    def _fetch(self, proxy_url):
        resp = mock.MagicMock()
        resp.is_redirect = False
        resp.status_code = 200
        resp.headers = {}
        resp.iter_content.return_value = [b'<html><body><p>Jane Doe</p><p>CEO</p></body></html>']
        with mock.patch('requests.get', return_value=resp) as get, \
                mock.patch.object(management_scraper, 'is_safe_candidate_url', lambda url: True):
            out = management_scraper._fetch_plain('https://x.com/team', proxy_url)
        return out, get.call_args

    def test_without_a_proxy_url_requests_gets_no_proxies(self):
        out, call = self._fetch('')
        self.assertEqual(call.args[0], 'https://x.com/team')
        self.assertNotIn('proxies', call.kwargs)
        self.assertIn('Jane Doe', out[0])
        self.assertEqual(out[1], 'https://x.com/team')

    def test_with_a_proxy_url_both_schemes_go_through_it(self):
        out, call = self._fetch(PROXY)
        self.assertEqual(call.kwargs['proxies'], {'http': PROXY, 'https': PROXY})
        self.assertIn('Jane Doe', out[0])

    def test_the_default_is_the_direct_route(self):
        resp = mock.MagicMock()
        resp.is_redirect = False
        resp.status_code = 200
        resp.headers = {}
        resp.iter_content.return_value = [b'<html></html>']
        with mock.patch('requests.get', return_value=resp) as get, \
                mock.patch.object(management_scraper, 'is_safe_candidate_url', lambda url: True):
            management_scraper._fetch_plain('https://x.com/team')
        self.assertNotIn('proxies', get.call_args.kwargs)


class CrawlerConfigTests(SimpleTestCase):
    def test_management_run_configs_carry_the_proxy_only_when_given(self):
        crawler_config, patient_config = management_scraper._run_configs('')
        self.assertIsNone(crawler_config.proxy_config)
        self.assertIsNone(patient_config.proxy_config)

        crawler_config, patient_config = management_scraper._run_configs(PROXY)
        for cfg in (crawler_config, patient_config):
            self.assertEqual(cfg.proxy_config.server, 'http://proxy.example:8080')
            self.assertEqual((cfg.proxy_config.username, cfg.proxy_config.password), ('user', 's3cret'))
        self.assertGreaterEqual(patient_config.delay_before_return_html, management_scraper._CHALLENGE_WAIT_S)
        self.assertLess(crawler_config.delay_before_return_html, management_scraper._CHALLENGE_WAIT_S)

    def test_a_proxied_read_gets_a_browser_context_of_its_own(self):
        """The nightly run shares one browser across companies. crawl4ai
        keys its Playwright contexts by the run config's proxy_config, so a
        proxied company's pages come from a context the direct companies
        never touch, and the next company is back on the direct one."""
        from crawl4ai import BrowserConfig
        from crawl4ai.browser_manager import BrowserManager

        manager = BrowserManager(browser_config=BrowserConfig(headless=True, verbose=False))
        direct, _ = management_scraper._run_configs('')
        proxied, _ = management_scraper._run_configs(PROXY)
        other, _ = management_scraper._run_configs('http://other.example:3128')
        signatures = {manager._make_config_signature(c) for c in (direct, proxied, other)}
        self.assertEqual(len(signatures), 3)

    def test_news_browser_config_carries_the_proxy_only_when_given(self):
        self.assertIsNone(website_crawler._news_browser_config('').proxy_config)
        cfg = website_crawler._news_browser_config(PROXY)
        self.assertEqual(cfg.proxy_config.server, 'http://proxy.example:8080')
        self.assertEqual((cfg.proxy_config.username, cfg.proxy_config.password), ('user', 's3cret'))
        self.assertTrue(cfg.headless)

    def test_aiohttp_form_splits_the_credentials_off_the_url(self):
        proxy, auth = egress_proxy.aiohttp_proxy(PROXY)
        self.assertEqual(proxy, 'http://proxy.example:8080')
        self.assertEqual((auth.login, auth.password), ('user', 's3cret'))
        self.assertEqual(egress_proxy.aiohttp_proxy(''), (None, None))
        proxy, auth = egress_proxy.aiohttp_proxy('http://proxy.example:8080')
        self.assertEqual(proxy, 'http://proxy.example:8080')
        self.assertIsNone(auth)

    def test_requests_form(self):
        self.assertIsNone(egress_proxy.requests_proxies(''))
        self.assertEqual(egress_proxy.requests_proxies(PROXY), {'http': PROXY, 'https': PROXY})

    def test_proxy_host_drops_the_credentials(self):
        self.assertEqual(egress_proxy.proxy_host(PROXY), 'proxy.example:8080')
        self.assertEqual(egress_proxy.proxy_host('http://proxy.example'), 'proxy.example')
