"""
Companion cases for the stale tests repaired in core/tests.py (b89, b160, b161).

Each class covers the behaviour the old fixture could not see: the future-date
half of the YYYYMMDD path, SSRF checks against every resolved address rather
than a patched function the code no longer calls, and the commodity-name
fallback's blank-over-guess rule. No network: DNS is mocked throughout.
"""

import socket
from datetime import datetime, timedelta
from unittest.mock import patch

from django.test import TestCase

from core.security_utils import (
    is_safe_document_url,
    is_safe_url,
    resolve_all_ips,
    validate_redirect_url,
)
from core.views import _infer_commodity_from_name
from mcp_servers.website_crawler import FUTURE_DATE_SLACK_DAYS, parse_date_comprehensive


class YyyymmddFutureDateTests(TestCase):
    """parse_date_comprehensive's YYYYMMDD path under the future-date clamp."""

    def test_future_yyyymmdd_is_rejected_but_text_kept(self):
        # test_yyyymmdd_embedded used 20261128 and went red once the clamp was
        # added: the clamp was right, the fixture was not. Relative here so it
        # never ages into the past.
        future = datetime.now() + timedelta(days=FUTURE_DATE_SLACK_DAYS + 30)
        text = f"{future:%Y%m%d} Max Resource Enters Agreement"
        date, cleaned = parse_date_comprehensive(text)
        self.assertIsNone(date)
        # Callers rely on the cleaned title even when the date is dropped.
        self.assertEqual(cleaned, text)

    def test_yyyymmdd_within_slack_is_kept(self):
        # Tomorrow's date is an overnight embargo or timezone skew, not a
        # parse error; the slack exists for exactly this.
        tomorrow = datetime.now() + timedelta(days=1)
        date, _ = parse_date_comprehensive(f"{tomorrow:%Y%m%d} Gold Corp Closes Financing")
        self.assertEqual(date, f"{tomorrow:%Y-%m-%d}")


class ResolvedAddressSsrfTests(TestCase):
    """is_safe_url and its callers must check every resolved address."""

    def test_private_record_behind_public_record_blocked(self):
        # resolve_all_ips replaced the first-address-only lookup because a host
        # with a public A record first and a private one second passed, while
        # the connection could land on the private one.
        for records in (['93.184.216.34', '10.0.0.5'], ['10.0.0.5', '93.184.216.34']):
            with patch('core.security_utils.resolve_all_ips', return_value=records):
                safe, reason = is_safe_url('https://mixed.example.com/', resolve_dns=True)
            self.assertFalse(safe, records)
            self.assertIn('10.0.0.5', reason)

    def test_metadata_address_record_blocked(self):
        with patch('core.security_utils.resolve_all_ips', return_value=['169.254.169.254']):
            safe, _ = is_safe_url('https://meta.example.com/', resolve_dns=True)
        self.assertFalse(safe)

    def test_all_public_records_pass(self):
        records = ['93.184.216.34', '2606:2800:220:1:248:1893:25c8:1946']
        with patch('core.security_utils.resolve_all_ips', return_value=records) as lookup:
            safe, _ = is_safe_url('https://example.com/page', resolve_dns=True)
        self.assertTrue(safe)
        lookup.assert_called_once_with('example.com')

    def test_resolve_dns_false_skips_lookup(self):
        with patch('core.security_utils.resolve_all_ips') as lookup:
            safe, _ = is_safe_url('https://example.com/page', resolve_dns=False)
        self.assertTrue(safe)
        lookup.assert_not_called()

    def test_allowlisted_document_domain_still_checks_dns(self):
        # The document allowlist is consulted only after is_safe_url passes, so
        # a SEDAR+ hostname answering with a private address is still refused.
        with patch('core.security_utils.resolve_all_ips', return_value=['10.1.2.3']):
            safe, _ = is_safe_document_url('https://sedarplus.ca/doc.pdf')
        self.assertFalse(safe)

    def test_redirect_to_host_resolving_private_blocked(self):
        answers = {'example.com': ['93.184.216.34'], 'internal.example.net': ['192.168.1.10']}
        with patch('core.security_utils.resolve_all_ips', side_effect=answers.get) as lookup:
            safe, _ = validate_redirect_url('https://example.com/a', 'https://internal.example.net/b')
        self.assertFalse(safe)
        lookup.assert_called_once_with('internal.example.net')

    def test_resolve_all_ips_returns_every_address(self):
        infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.5', 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 0)),
        ]
        with patch('core.security_utils.socket.getaddrinfo', return_value=infos):
            self.assertEqual(sorted(resolve_all_ips('mixed.example.com')), ['10.0.0.5', '93.184.216.34'])

    def test_resolve_all_ips_unresolvable_is_empty(self):
        with patch('core.security_utils.socket.getaddrinfo', side_effect=socket.gaierror):
            self.assertEqual(resolve_all_ips('nx.example.com'), [])


class CommodityNameFallbackTests(TestCase):
    """_infer_commodity_from_name: first-named metal wins, blank over a guess."""

    def test_creek_is_not_rare_earths(self):
        # A bare 'ree' substring filed 25 of the 28 ree-tagged projects on
        # 2026-08-24 as rare earths because their names contained "Creek".
        self.assertEqual(_infer_commodity_from_name('Gold Creek Project'), 'gold')
        self.assertEqual(_infer_commodity_from_name('Burro Creek Gold'), 'gold')
        self.assertEqual(_infer_commodity_from_name('Coyote Creek'), '')
        self.assertEqual(_infer_commodity_from_name('Three Greens Property'), '')

    def test_first_named_metal_wins(self):
        # Fixed-order checking made "Bright Angel Gold - Copper Project" copper
        # and "Cerro Bayo Gold-Silver Project" silver.
        self.assertEqual(_infer_commodity_from_name('Bright Angel Gold - Copper Project'), 'gold')
        self.assertEqual(_infer_commodity_from_name('Cerro Bayo Gold-Silver Project'), 'gold')
        self.assertEqual(_infer_commodity_from_name('Kliyul Copper-Gold Porphyry'), 'copper')

    def test_names_without_a_metal_are_blank(self):
        # The removed 'gold' default made Skyharbour, a uranium explorer, a
        # gold company. These carry no commodity word at all.
        for name in ('Acacia', 'Bulldog', 'Mystery Lake Project'):
            self.assertEqual(_infer_commodity_from_name(name), '', name)

    def test_every_guess_normalizes_to_a_model_key(self):
        # The guesser still speaks legacy codes ('pgm', 'ree', 'moly',
        # 'base metals', 'potash'); the saver maps them. A pattern added to the
        # guesser without a mapping would write a code the companies filter
        # never matches, which is how 16 projects went missing (b58).
        from core.claude_validator import normalize_commodity
        from core.models import Project

        keys = {key for key, _ in Project.COMMODITY_TYPES}
        probes = [
            'Vital Rare Earth Deposit', 'Base Metals Property', 'Madsen Gold Project',
            'Silver Queen', 'Copper Mountain', 'Zinc Hill', 'Nickel Rim',
            'Lithium Brine', 'Athabasca Uranium', 'Cobalt Camp', 'Graphite Creek',
            'Tungsten Ridge', 'Antimony Hill', 'Moly Brook', 'Vanadium Flats',
            'Manganese Bay', 'Potash Basin', 'Tin Cup', 'Lead Belt',
            'Iron Ore Range', 'Platinum Group Discovery', 'Palladium One Project',
        ]
        for name in probes:
            guess = _infer_commodity_from_name(name)
            self.assertTrue(guess, f'{name!r} no longer exercises a guesser pattern')
            self.assertIn(normalize_commodity(guess), keys, f'{name!r} -> {guess!r}')
        self.assertEqual(normalize_commodity(_infer_commodity_from_name('Palladium One Project')), 'platinum')
        self.assertEqual(normalize_commodity(_infer_commodity_from_name('Vital Rare Earth Deposit')), 'rare_earths')
