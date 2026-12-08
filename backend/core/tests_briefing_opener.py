"""The briefing's opening line (core/briefing_opener.py, 2026-12-08)."""

from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from core.briefing_opener import candidates, opener


def _block(financings=0, buys=0, sells=0, news=0):
    return {'news': [{}] * news, 'financings': [{}] * financings, 'documents': [],
            'insider': {'buy_count': buys, 'sell_count': sells}}


def _briefing(blocks, session='2026-12-07', **stats):
    base = {'news_count': 0, 'financing_count': 0, 'document_count': 0,
            'insider_buy_count': 0, 'insider_sell_count': 0, 'day_up': 0, 'day_down': 0}
    base.update(stats)
    return {'has_watchlist': True, 'company_count': len(blocks), 'window_days': 7,
            'session_date': session, 'stats': base, 'companies': blocks}


class CandidateTests(SimpleTestCase):
    def keys(self, b):
        return [k for k, _ in candidates(b)]

    def test_no_watchlist_no_line(self):
        self.assertEqual(candidates({'has_watchlist': False}), [])
        self.assertIsNone(opener({'has_watchlist': False}, 1, date(2026, 12, 8)))

    def test_a_quiet_week(self):
        out = dict(candidates(_briefing([_block(), _block()])))
        self.assertEqual(out['quiet'], "Nothing filed at your 2 companies in the past 7 days. "
                                        "Nobody is obliged to have news.")
        self.assertNotIn('tape', out)  # no session moves

    def test_releases_and_no_financing(self):
        out = dict(candidates(_briefing([_block(news=3), _block()], news_count=3)))
        self.assertIn('3 releases and no financings at your 2 companies', out['releases_no_financing'])
        self.assertNotIn('quiet', out)

    def test_financing_counts_companies(self):
        b = _briefing([_block(financings=2), _block(financings=1), _block()], financing_count=3)
        out = dict(candidates(b))
        self.assertTrue(out['financing'].startswith("2 of your companies recorded a financing"))
        self.assertNotIn('releases_no_financing', out)

    def test_insiders_say_none(self):
        b = _briefing([_block(buys=2), _block()], insider_buy_count=2)
        out = dict(candidates(b))
        self.assertIn("buys at 1 of your 2 companies and sales at none", out['insiders'])

    def test_the_tape_only_without_releases(self):
        b = _briefing([_block(), _block()], day_up=1, day_down=1)
        out = dict(candidates(b))
        self.assertEqual(out['tape'], "1 up, 1 down at Monday's close, and no releases in the past 7 days. "
                                      "The tape has spoken; the filings have not.")
        b = _briefing([_block(news=1), _block()], news_count=1, day_up=1)
        self.assertNotIn('tape', self.keys(b))

    def test_one_company(self):
        b = _briefing([_block(buys=1)], insider_buy_count=1)
        out = dict(candidates(b))
        self.assertIn("Insiders filed 1 buy and 0 sales at your company", out['insiders'])

    def test_the_pick_is_stable_for_a_day_and_moves_with_it(self):
        b = _briefing([_block(financings=1, buys=1, news=1)], news_count=1, financing_count=1,
                      insider_buy_count=1)
        day = date(2026, 12, 8)
        self.assertEqual(opener(b, 7, day), opener(b, 7, day))
        picks = {opener(b, 7, date(2026, 12, d))['key'] for d in range(1, 29)}
        self.assertGreater(len(picks), 1)

    def test_insider_sales_with_no_buys(self):
        out = dict(candidates(_briefing([_block(sells=2), _block()], insider_sell_count=2)))
        self.assertEqual(out['insider_sales'], "Insiders filed sales at 1 of your 2 companies and no buys "
                                                "in the past 7 days. The form has no field for reasons.")
        out = dict(candidates(_briefing([_block(sells=1, buys=1)], insider_sell_count=1, insider_buy_count=1)))
        self.assertNotIn('insider_sales', out)

    def test_five_releases_or_more(self):
        out = dict(candidates(_briefing([_block(news=4), _block(news=1)], news_count=5)))
        self.assertEqual(out['many_releases'], "5 releases below from your 2 companies. "
                                               "Start with the ones that have tables.")
        self.assertNotIn('many_releases', dict(candidates(_briefing([_block(news=4)], news_count=4))))

    def test_long_documents_only(self):
        block = _block()
        block['documents'] = [{'document_type': 'mda'}, {'document_type': 'presentation'},
                              {'document_type': 'ni43101'}]
        out = dict(candidates(_briefing([block], document_count=3)))
        self.assertEqual(out['documents'], "2 technical reports and financial filings arrived at your company "
                                           "in the past 7 days. They are where the numbers live.")
        block['documents'] = [{'document_type': 'presentation'}, {'document_type': 'factsheet'}]
        self.assertNotIn('documents', dict(candidates(_briefing([block], document_count=2))))

    def test_a_quiet_weekend_on_a_monday_only(self):
        monday = date(2026, 12, 7)
        friday_release = _block(news=1)
        friday_release['news'] = [{'date': '2026-12-04'}]
        b = _briefing([friday_release, _block()], news_count=1)
        self.assertEqual(dict(candidates(b, monday))['quiet_weekend'],
                         "The weekend brought no release or financing at your 2 companies. It usually doesn't.")
        self.assertNotIn('quiet_weekend', dict(candidates(b, date(2026, 12, 8))))
        friday_release['news'] = [{'date': '2026-12-06'}]
        self.assertNotIn('quiet_weekend', dict(candidates(b, monday)))

    def test_never_raises(self):
        self.assertIsNone(opener({'has_watchlist': True, 'stats': 'bad', 'companies': None}, 1,
                                 date(2026, 12, 8)))


LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "briefing-opener"}}


@override_settings(CACHES=LOCMEM)
class ViewTests(TestCase):
    def test_the_briefing_carries_it(self):
        cache.clear()
        user = get_user_model().objects.create_user(username="r", email="r@x.test", password="x" * 16)
        api = APIClient()
        api.force_authenticate(user)
        with mock.patch("core.views.dashboard.build_briefing",
                        return_value=_briefing([_block(), _block()])):
            r = api.get("/api/dashboard/daily-briefing/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["opener"]["key"], "quiet")
