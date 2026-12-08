"""Tests for the dismissal gate fixes and the flag-creation paths (group A1).

    DB_NAME=goldventure_fix_a1 ./venv/Scripts/python.exe manage.py test core.tests_fix_a1 --noinput

Titles and URLs are the production rows behind each bug (2026-09-28).
Jev is switched off (TYPESAFE_API_KEY=''), so every flag decision runs the
keyword path; notifications and the automatic Claude extraction are patched.
"""
import importlib
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import (
    Company, DismissedNewsURL, Financing, NewsRelease,
    NewsReleaseFlag, NewsReportFlag, User,
)


@override_settings(TYPESAFE_API_KEY='')
class A1Base(TestCase):
    def setUp(self):
        from core import tasks_financing
        # A new flag must not queue a (billable) Claude read or touch the
        # shared Redis daily cap.
        p = patch.object(tasks_financing, 'auto_extraction_enabled', return_value=False)
        p.start()
        self.addCleanup(p.stop)
        n = patch('core.notifications.send_financing_flag_notification')
        self.notify = n.start()
        self.addCleanup(n.stop)
        self.company = Company.objects.create(name='Test Corp', is_active=True)
        self.user = User.objects.create_superuser(username='rev', email='r@example.com', password='x' * 12)

    def dismissed(self, title, url, release_date, reason='false_positive', company=None):
        return DismissedNewsURL.objects.create(
            company=company or self.company, url=url, title=title, reason=reason,
            normalized_url=DismissedNewsURL.normalize_url(url),
            normalized_title=DismissedNewsURL.normalize_title(title),
            release_date=release_date,
        )

    def gate(self, title, url, release_date, reason='false_positive'):
        return DismissedNewsURL.is_similar_to_dismissed(
            company=self.company, url=url, title=title, release_date=release_date, reason=reason,
        )


class GateDateWindowTests(A1Base):
    """b01: a title/slug match suppresses only near the dismissed release."""

    def test_grizzly_placement_200_days_later_is_not_suppressed(self):
        self.dismissed('Grizzly Announces Private Placement',
                       'https://www.grizzlydiscoveries.com/news/2026/rizzlynnouncesrivatelacement20260227060502',
                       date(2026, 2, 27))
        similar, _ = self.gate('Grizzly Announces Private Placement',
                               'https://www.grizzlydiscoveries.com/news/2026/rizzlynnouncesrivatelacement20260915060502',
                               date(2026, 9, 15))
        self.assertFalse(similar)

    def test_same_title_a_few_days_apart_is_still_suppressed(self):
        row = self.dismissed('Grizzly Announces Private Placement',
                             'https://www.grizzlydiscoveries.com/news/2026/a20260227', date(2026, 2, 27))
        similar, matched = self.gate('Grizzly Announces Private Placement',
                                     'https://www.grizzlydiscoveries.com/news/2026/b20260302', date(2026, 3, 2))
        self.assertTrue(similar)
        self.assertEqual(matched, row)

    def test_perseverance_upsize_is_not_suppressed(self):
        self.dismissed('Perseverance Metals Upsizes Private Placement to up to C$7,500,000',
                       'https://perseverancemetals.com/perseverance-metals-upsizes-private-placement-to-up-to-c7500000/',
                       date(2026, 3, 2))
        similar, _ = self.gate('Perseverance Metals Upsizes Private Placement Financing to up to C$10,000,000',
                               'https://perseverancemetals.com/perseverance-metals-upsizes-private-placement-financingto-up-to-c10000000/',
                               date(2026, 9, 17))
        self.assertFalse(similar)

    def test_clean_air_closing_43_days_after_the_upsize_is_not_suppressed(self):
        self.dismissed('Clean Air Metals and Fiore-backed Springbok Ventures Announce Upsize of Non-Brokered Private Placement',
                       'https://cleanairmetals.ca/news-media/news-releases/clean-air-metals-upsize/', date(2026, 8, 10))
        similar, _ = self.gate(
            'Clean Air Metals and Fiore-backed Springbok Ventures Announce Closing of Non-Brokered Private '
            'Placement and Transaction Updates',
            'https://cleanairmetals.ca/news-media/news-releases/clean-air-metals-closing/', date(2026, 9, 22))
        self.assertFalse(similar)

    def test_white_gold_pea_filing_is_not_suppressed_in_the_report_scope(self):
        self.dismissed('White Gold Corp. Announces Positive Preliminary Economic Assessment with C$1.9 Billion '
                       'After-Tax NPV, 38% IRR and 1.7 Year Payback Period on the White Gold Project, Yukon, Canada',
                       'https://whitegoldcorp.ca/white-gold-corp-announces-positive-pea', date(2026, 8, 10),
                       reason='report_false_positive')
        similar, _ = self.gate('White Gold Corp. Announces Filing of Preliminary Economic Assessment with C$1.86 '
                               'Billion After-Tax NPV, 41% IRR and 1.5 Year Payback Period on the White Gold '
                               'Project, Yukon, Canada',
                               'https://whitegoldcorp.ca/white-gold-corp-announces-filing-of-pea', date(2026, 9, 25),
                               reason='report_false_positive')
        self.assertFalse(similar)

    def test_exact_url_suppresses_regardless_of_date(self):
        url = 'https://example.com/news/test-corp-announces-private-placement'
        self.dismissed('Test Corp Announces Private Placement', url, date(2026, 1, 1))
        similar, _ = self.gate('Anything', url, date(2026, 9, 1))
        self.assertTrue(similar)

    def test_unknown_release_date_is_treated_as_inside(self):
        self.dismissed('Grizzly Announces Private Placement', 'https://g.example/news/a', date(2026, 2, 27))
        similar, _ = self.gate('Grizzly Announces Private Placement', 'https://g.example/news/b', None)
        self.assertTrue(similar)

    def test_undated_dismissal_is_bounded_by_the_day_it_was_dismissed(self):
        row = self.dismissed('Test Corp Announces Private Placement', 'https://e.example/news/a', None)
        DismissedNewsURL.objects.filter(id=row.id).update(
            dismissed_at=timezone.make_aware(timezone.datetime(2026, 3, 1, 12)))
        later, _ = self.gate('Test Corp Announces Private Placement', 'https://e.example/news/b', date(2026, 9, 1))
        self.assertFalse(later)
        close, _ = self.gate('Test Corp Announces Private Placement', 'https://e.example/news/c', date(2026, 3, 5))
        self.assertTrue(close)

    def test_listing_page_url_matches_nothing_by_url(self):
        # Nevada Lithium's dismissals are listing pages; identity ''.
        self.dismissed('Nevada Lithium Closes Private Placement', 'https://nevadalithium.com/news-releases/',
                       date(2026, 7, 21))
        similar, _ = self.gate('Nevada Lithium Reports Drill Results', 'https://nevadalithium.com/news-releases/',
                               date(2026, 7, 22))
        self.assertFalse(similar)

    def test_query_identified_releases_do_not_all_match_one_dismissal(self):
        # Every BeMetals release is /news/index.php?content_id=N; the old
        # normaliser dropped the query and matched them all to one another.
        self.dismissed('BeMetals Closes Upsized Flow-Through Financing',
                       'https://www.bemetalscorp.com/news/index.php?content_id=217', date(2026, 7, 28))
        similar, _ = self.gate('BeMetals Announces Effective Date of Name Change',
                               'https://www.bemetalscorp.com/news/index.php?content_id=218', date(2026, 7, 29))
        self.assertFalse(similar)

    def test_best_title_match_is_returned_not_the_first(self):
        # b90
        first = self.dismissed('Test Corp Announces Private Placement of Units', 'https://e.example/n/1',
                               date(2026, 9, 1))
        best = self.dismissed('Test Corp Announces Private Placement', 'https://e.example/n/2', date(2026, 9, 2))
        similar, matched = self.gate('Test Corp Announces Private Placement', 'https://e.example/n/3',
                                     date(2026, 9, 3))
        self.assertTrue(similar)
        self.assertLess(first.id, best.id)
        self.assertEqual(matched, best)


class NormalizeUrlTests(A1Base):
    """b92: a WordPress repost under another date path shares the slug."""

    def test_capacitor_repost_normalises_to_the_original(self):
        a = DismissedNewsURL.normalize_url(
            'https://capacitormetals.com/2026/09/15/capacitor-metals-provides-bloom-project-update-and-receives-93k-cad/')
        b = DismissedNewsURL.normalize_url(
            'https://capacitormetals.com/2026/09/23/capacitor-metals-provides-bloom-project-update-and-receives-93k-cad-2/')
        self.assertEqual(a, b)

    def test_repost_is_suppressed_by_slug_inside_the_window(self):
        self.dismissed('Capacitor Metals provides Bloom Project update -and receives $93K CAD',
                       'https://capacitormetals.com/2026/09/23/capacitor-metals-provides-bloom-project-update-and-receives-93k-cad-2/',
                       date(2026, 9, 23))
        similar, _ = self.gate('Bloom update',  # title unlike, so only the slug can match
                               'https://capacitormetals.com/2026/09/15/capacitor-metals-provides-bloom-project-update-and-receives-93k-cad/',
                               date(2026, 9, 15))
        self.assertTrue(similar)

    def test_query_id_is_kept(self):
        self.assertEqual(DismissedNewsURL.normalize_url('https://www.goldmining.com/news/index.php?content_id=723'),
                         'https://www.goldmining.com/news/index.php?content_id=723')
        self.assertEqual(DismissedNewsURL.normalize_url('https://finance.yahoo.com/news/x-202000586.html?.tsrc=rss'),
                         'https://finance.yahoo.com/news/x-202000586.html')


class DismissalRowTests(A1Base):
    """b02: dismissals record the release date; bulk clears record nothing."""

    def release(self, title, day=date(2026, 9, 20), url=None):
        return NewsRelease.objects.create(company=self.company, title=title, release_date=day,
                                          url=url or f'https://example.com/{abs(hash(title)) % 100000}')

    def flag(self, title, day=date(2026, 9, 20)):
        return NewsReleaseFlag.objects.create(news_release=self.release(title, day), detected_keywords=['financing'])

    def test_single_dismiss_writes_row_with_release_date(self):
        f = self.flag('Test Corp Grants Options')
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.post(f'/api/news-flags/{f.id}/dismiss/', {'notes': 'options grant'}, format='json')
        self.assertEqual(r.status_code, 200)
        row = DismissedNewsURL.objects.get(url=f.news_release.url)
        self.assertEqual(row.release_date, date(2026, 9, 20))

    def test_bulk_dismiss_writes_no_suppression_rows(self):
        a, b = self.flag('Test Corp Announces Placement'), self.flag('Test Corp Upsizes Placement')
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.post('/api/news-flags/bulk-dismiss/', {'flag_ids': [a.id, b.id]}, format='json')
        self.assertEqual(r.data['dismissed'], 2)
        self.assertEqual(DismissedNewsURL.objects.count(), 0)
        a.refresh_from_db()
        self.assertEqual(a.status, 'reviewed_false_positive')

    def test_report_dismissal_records_release_date(self):
        rel = self.release('Test Corp Files NI 43-101 Technical Report', date(2026, 9, 1))
        flag = NewsReportFlag.objects.create(news_release=rel, detected_keywords=['43-101'])
        flag.dismiss_as_false_positive(self.user, 'x')
        self.assertEqual(DismissedNewsURL.objects.get(reason='report_false_positive').release_date, date(2026, 9, 1))


class SupersedeTests(A1Base):
    """b02 / b53: link a step to its round instead of dismissing it."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def round(self, announced, amount='1000000', closing=None, company=None):
        return Financing.objects.create(
            company=company or self.company, financing_type='private_placement', status='announced',
            announced_date=announced, closing_date=closing, amount_raised_usd=Decimal(amount),
            is_closed=bool(closing),
        )

    def flag(self, title, day, stage=None, amount=None):
        rel = NewsRelease.objects.create(company=self.company, title=title, release_date=day,
                                         url=f'https://example.com/{day}-{abs(hash(title)) % 100000}')
        terms = {'stage': stage, 'total_amount': amount} if stage else None
        return NewsReleaseFlag.objects.create(news_release=rel, detected_keywords=['private placement'],
                                              extracted_terms=terms)

    def test_single_supersede_links_and_writes_no_row(self):
        fin = self.round(date(2026, 8, 1), closing=date(2026, 9, 10))
        f = self.flag('Test Corp Upsizes Private Placement', date(2026, 8, 20), stage='upsize')
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        f.refresh_from_db()
        self.assertEqual(f.status, 'reviewed_financing')
        self.assertEqual(f.created_financing, fin)
        self.assertEqual(DismissedNewsURL.objects.count(), 0)

    def test_new_announcement_months_after_a_round_is_not_folded_into_it(self):
        # Grizzly: February round, a new placement announced in September
        self.round(date(2026, 2, 27))
        f = self.flag('Grizzly Announces Private Placement', date(2026, 9, 15), stage='announcement')
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(r.status_code, 400)
        f.refresh_from_db()
        self.assertEqual(f.status, 'pending')

    def test_unread_flag_is_treated_as_a_possible_new_round(self):
        self.round(date(2026, 5, 1))
        f = self.flag('Test Corp Announces Private Placement', date(2026, 9, 1))
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_announcement_amount_must_agree(self):
        self.round(date(2026, 9, 1), amount='5000000')
        f = self.flag('Test Corp Announces $2M Placement', date(2026, 9, 2), stage='announcement', amount='2000000')
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_explicit_round_of_another_company_is_refused(self):
        other = Company.objects.create(name='Other Corp', is_active=True)
        fin = self.round(date(2026, 9, 1), company=other)
        f = self.flag('Test Corp Upsizes Placement', date(2026, 9, 5), stage='upsize')
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {'financing_id': fin.id}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_explicit_round_links_when_matching_is_ambiguous(self):
        self.round(date(2026, 8, 1), closing=date(2026, 9, 10))
        second = self.round(date(2026, 8, 15), closing=date(2026, 9, 12))
        f = self.flag('Test Corp Closes First Tranche', date(2026, 9, 1), stage='tranche_closing')
        rounds = self.client.get(f'/api/news-flags/{f.id}/rounds/').data
        self.assertIsNone(rounds['match_id'])
        self.assertEqual(len(rounds['rounds']), 2)
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {'financing_id': second.id}, format='json')
        self.assertEqual(r.status_code, 200)
        f.refresh_from_db()
        self.assertEqual(f.created_financing, second)

    def test_upsize_of_an_open_round_is_refused(self):
        # Perseverance: round #425 open at C$8,000,005, the 09-17 upsize to
        # C$10M must go through the upsize flow, not be linked unrecorded.
        fin = self.round(date(2026, 9, 3), amount='8000005')
        f = self.flag('Perseverance Upsizes Private Placement to C$10M', date(2026, 9, 17),
                      stage='upsize', amount='10000000')
        self.assertIsNone(self.client.get(f'/api/news-flags/{f.id}/rounds/').data['match_id'])
        auto = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(auto.status_code, 400)
        self.assertIn('still open', auto.data['error'])
        chosen = self.client.post(f'/api/news-flags/{f.id}/supersede/', {'financing_id': fin.id}, format='json')
        self.assertEqual(chosen.status_code, 400)
        self.assertIn('upsize', chosen.data['error'])
        bulk = self.client.post('/api/news-flags/bulk-supersede/', {'flag_ids': [f.id]}, format='json')
        self.assertEqual(bulk.data['linked'], 0)
        self.assertEqual([u['id'] for u in bulk.data['unmatched']], [f.id])
        f.refresh_from_db()
        fin.refresh_from_db()
        self.assertEqual(f.status, 'pending')
        self.assertIsNone(f.created_financing)
        self.assertEqual(fin.amount_raised_usd, Decimal('8000005'))

    def test_closing_and_tranche_of_an_open_round_are_refused(self):
        fin = self.round(date(2026, 8, 1), amount='3000000')
        for stage, amount in (('final_closing', '3000000'), ('tranche_closing', '1000000'), (None, None)):
            f = self.flag(f'Test Corp Closes Placement {stage}', date(2026, 9, 1), stage=stage, amount=amount)
            auto = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
            chosen = self.client.post(f'/api/news-flags/{f.id}/supersede/', {'financing_id': fin.id}, format='json')
            self.assertEqual((auto.status_code, chosen.status_code), (400, 400), stage)
            f.refresh_from_db()
            self.assertEqual(f.status, 'pending', stage)
        fin.refresh_from_db()
        self.assertFalse(fin.is_closed)

    def test_announcement_of_an_open_round_links(self):
        fin = self.round(date(2026, 9, 1), amount='2000000')
        f = self.flag('Test Corp Announces $2M Placement', date(2026, 9, 3), stage='announcement', amount='2000000')
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        f.refresh_from_db()
        self.assertEqual(f.created_financing, fin)

    def test_tranche_is_not_linked_to_a_closed_round_by_elimination(self):
        # A round that closed 08-20 and one still open: the 09-01 tranche is
        # more likely the open round's, so nothing is linked automatically.
        self.round(date(2026, 6, 1), closing=date(2026, 8, 20))
        self.round(date(2026, 8, 10))
        f = self.flag('Test Corp Closes First Tranche', date(2026, 9, 1), stage='tranche_closing')
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('2 recorded rounds', r.data['error'])

    def test_bulk_supersede_links_matches_and_leaves_the_rest_pending(self):
        fin = self.round(date(2026, 3, 1), amount='2000000', closing=date(2026, 4, 1))
        ann = self.flag('Test Corp Announces $2M Placement', date(2026, 3, 2), stage='announcement', amount='2000000')
        new_round = self.flag('Test Corp Announces Placement', date(2026, 9, 1), stage='announcement')
        r = self.client.post('/api/news-flags/bulk-supersede/', {'flag_ids': [ann.id, new_round.id]}, format='json')
        self.assertEqual(r.data['linked'], 1)
        self.assertEqual([u['id'] for u in r.data['unmatched']], [new_round.id])
        ann.refresh_from_db()
        new_round.refresh_from_db()
        self.assertEqual(ann.created_financing, fin)
        self.assertEqual(new_round.status, 'pending')
        self.assertEqual(DismissedNewsURL.objects.count(), 0)

    def test_facility_headline_is_not_suggested_as_an_equity_rounds_step(self):
        # Osisko Development's US$450M Appian facility (flag 2697) beside a
        # bought deal announced ten days later: the review page must not
        # suggest the bought deal, as supersede_recorded_flags no longer does.
        deal = self.round(date(2026, 7, 31), amount='150000000', closing=date(2026, 8, 20))
        f = self.flag('Test Corp Enters Into US$450 Million Senior Secured Credit Facility',
                      date(2026, 7, 21))
        rounds = self.client.get(f'/api/news-flags/{f.id}/rounds/').data
        self.assertIsNone(rounds['match_id'])
        self.assertIn(f'#{deal.id} is an equity round', rounds['reason'])
        r = self.client.post(f'/api/news-flags/{f.id}/supersede/', {}, format='json')
        self.assertEqual(r.status_code, 400)
        f.refresh_from_db()
        self.assertEqual(f.status, 'pending')

    def test_facility_headline_still_matches_a_debt_round_and_a_placement_word_lets_equity_match(self):
        loan = Financing.objects.create(
            company=self.company, financing_type='debt', status='closed',
            announced_date=date(2026, 7, 20), closing_date=date(2026, 7, 21),
            amount_raised_usd=Decimal('5000000'), is_closed=True)
        f = self.flag('Test Corp Closes $5M Term Loan', date(2026, 7, 21))
        self.assertEqual(self.client.get(f'/api/news-flags/{f.id}/rounds/').data['match_id'], loan.id)
        loan.delete()
        deal = self.round(date(2026, 9, 1), closing=date(2026, 9, 10))
        both = self.flag('Test Corp Closes Private Placement and Credit Facility', date(2026, 9, 10),
                         stage='tranche_closing')
        self.assertEqual(self.client.get(f'/api/news-flags/{both.id}/rounds/').data['match_id'], deal.id)


class ScrapeFlaggerTests(A1Base):
    """b01 at the call sites: the scrape flaggers pass the release date."""

    def test_maybe_flag_financing_flags_a_repeat_title_months_later(self):
        from core.tasks import _maybe_flag_financing
        today = timezone.localtime().date()
        self.dismissed('Grizzly Announces Private Placement', 'https://g.example/news/old', today - timedelta(days=200))
        rel = NewsRelease.objects.create(company=self.company, title='Grizzly Announces Private Placement',
                                         release_date=today - timedelta(days=1), url='https://g.example/news/new')
        flag = _maybe_flag_financing(rel, self.company, rel.title, rel.url, rel.release_date, is_new_company=False)
        self.assertIsNotNone(flag)
        self.assertEqual(flag.detection_source, 'keywords')

    def test_maybe_flag_financing_still_skips_a_near_duplicate(self):
        from core.tasks import _maybe_flag_financing
        today = timezone.localtime().date()
        self.dismissed('Grizzly Announces Private Placement', 'https://g.example/news/old', today - timedelta(days=3))
        rel = NewsRelease.objects.create(company=self.company, title='Grizzly Announces Private Placement',
                                         release_date=today - timedelta(days=1), url='https://g.example/news/new')
        self.assertIsNone(
            _maybe_flag_financing(rel, self.company, rel.title, rel.url, rel.release_date, is_new_company=False))

    def test_maybe_flag_report_flags_the_pea_filing(self):
        from core.tasks import _maybe_flag_report
        today = timezone.localtime().date()
        self.dismissed('White Gold Corp. Announces Positive Preliminary Economic Assessment on the White Gold Project',
                       'https://w.example/pea-results', today - timedelta(days=46), reason='report_false_positive')
        rel = NewsRelease.objects.create(
            company=self.company, release_date=today - timedelta(days=1), url='https://w.example/pea-filing',
            title='White Gold Corp. Announces Filing of Preliminary Economic Assessment on the White Gold Project')
        _maybe_flag_report(rel, self.company, rel.title, rel.url, rel.release_date, is_new_company=False)
        self.assertTrue(NewsReportFlag.objects.filter(news_release=rel).exists())


class OnboardingNewsTests(A1Base):
    """b31 / b32 / b33 / b91: onboarding leaves the news, and its flagging, to
    the scrape task. Its own saver wrote CompanyNews alone and went with that
    table (2026-11-26); a NewsRelease written before the scrape task would make
    it treat the company as existing (7-day window instead of 90)."""

    def test_onboarding_has_no_news_saver(self):
        import core.views.onboarding as onboarding
        self.assertFalse(hasattr(onboarding, '_save_news'))
        self.assertNotIn('_save_news', open(onboarding.__file__, encoding='utf-8').read().split(
            'def _save_scraped_company_data', 1)[1].split('def _queue_management_read', 1)[0])


class BackfillFinancingFlagsTests(A1Base):
    """b91: the backfill uses the dismissal gate and decide()."""

    def run_cmd(self, *args):
        out = StringIO()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.backup_root = Path(tmp.name)
        with override_settings(BASE_DIR=self.backup_root):
            call_command('backfill_financing_flags', *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_gate_and_detection_source(self):
        today = timezone.localtime().date()
        self.dismissed('Test Corp Announces Private Placement', 'https://e.example/n/old', today - timedelta(days=12))
        dup = NewsRelease.objects.create(company=self.company, title='Test Corp Announces Private Placement',
                                         release_date=today - timedelta(days=10), url='https://e.example/n/dup')
        real = NewsRelease.objects.create(company=self.company, title='Test Corp Closes Flow-Through Financing',
                                          release_date=today - timedelta(days=5), url='https://e.example/n/real')
        out = self.run_cmd('--months', '1', '--apply')
        self.assertIn('Suppressed by dismissals: 1', out)
        self.assertFalse(NewsReleaseFlag.objects.filter(news_release=dup).exists())
        flag = NewsReleaseFlag.objects.get(news_release=real)
        self.assertEqual(flag.detection_source, 'keywords')
        backups = list((self.backup_root / 'data_backups').glob('backfill_financing_flags-*.json'))
        self.assertEqual(len(backups), 1)
        self.assertIn(f'"id": {flag.id}', backups[0].read_text())

    def test_jev_verdict_can_withhold_a_flag(self):
        from core.financing_decisions import FinancingAssessment
        today = timezone.localtime().date()
        NewsRelease.objects.create(company=self.company, title='Test Corp Warrant Expiry Extension',
                                   release_date=today - timedelta(days=3), url='https://e.example/n/w')
        low = FinancingAssessment(probability=0.05, financing_type='none', type_confidence=0.9,
                                  model='jev-test', input_tokens=10)
        with patch('core.financing_decisions.assess', return_value=low):
            out = self.run_cmd('--months', '1', '--apply')
        self.assertEqual(NewsReleaseFlag.objects.count(), 0)
        self.assertIn('Not flagged on Jev', out)

    def test_dry_run_is_the_default_and_creates_nothing(self):
        today = timezone.localtime().date()
        NewsRelease.objects.create(company=self.company, title='Test Corp Private Placement',
                                   release_date=today - timedelta(days=3), url='https://e.example/n/p')
        with patch('core.financing_decisions.assess') as assess:
            out = self.run_cmd('--months', '1')
            self.run_cmd('--months', '1', '--dry-run')
            self.run_cmd('--months', '1', '--dry-run', '--apply')
        assess.assert_not_called()
        self.assertIn('Re-run with --apply', out)
        self.assertEqual(NewsReleaseFlag.objects.count(), 0)
        self.assertFalse((self.backup_root / 'data_backups').exists())


class MigrationBackfillTests(A1Base):
    """0085 fills release_date and recomputes normalized_url."""

    def test_forwards(self):
        from django.apps import apps
        mig = importlib.import_module('core.migrations.0091_dismissednewsurl_release_date')
        rel = NewsRelease.objects.create(company=self.company, title='BeMetals Closes Financing',
                                         release_date=date(2026, 7, 20),
                                         url='https://www.bemetalscorp.com/news/index.php?content_id=217')
        NewsRelease.objects.create(company=self.company, title='Nevada Lithium Closes Placement',
                                   release_date=date(2026, 7, 21), url='https://nevadalithium.com/news/nl-closes')
        by_url = DismissedNewsURL.objects.create(company=self.company, url=rel.url, title=rel.title,
                                                 normalized_url='https://www.bemetalscorp.com/news/index.php')
        by_title = DismissedNewsURL.objects.create(company=self.company, url='https://nevadalithium.com/news-releases/',
                                                   title='Nevada Lithium Closes Placement')
        mig.forwards(apps, None)
        by_url.refresh_from_db()
        by_title.refresh_from_db()
        self.assertEqual(by_url.release_date, date(2026, 7, 20))
        self.assertEqual(by_url.normalized_url, 'https://www.bemetalscorp.com/news/index.php?content_id=217')
        self.assertEqual(by_title.release_date, date(2026, 7, 21))

    def test_frozen_identity_matches_the_model_today_and_joins_by_identity(self):
        from django.apps import apps
        from core.models.news import news_url_identity
        mig = importlib.import_module('core.migrations.0091_dismissednewsurl_release_date')
        for url in ('https://www.bemetalscorp.com/news/index.php?content_id=217',
                    'https://x.example/news/', 'https://x.example/2026/', 'https://x.example/news/page/2',
                    'https://x.example/en/news/default.aspx', 'https://youtube.com/watch?v=abc-1',
                    'https://x.example/news-releases/closes-placement/'):
            self.assertEqual(mig.news_url_identity(url), news_url_identity(url), url)
        rel = NewsRelease.objects.create(company=self.company, title='Closes Placement',
                                         release_date=date(2026, 6, 2), url='https://www.x.example/news/closes-placement')
        row = DismissedNewsURL.objects.create(company=self.company, url='http://x.example/news/closes-placement/',
                                              title='Different wording')
        mig.forwards(apps, None)
        row.refresh_from_db()
        self.assertEqual(row.release_date, rel.release_date)


class ReflagSuppressedReleasesTests(A1Base):
    """b08: the remediation command replays the gate and flags what it dropped."""

    def run_cmd(self, *args):
        out = StringIO()
        call_command('reflag_suppressed_releases', *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_dry_run_then_apply(self):
        today = timezone.localtime().date()
        self.dismissed('Grizzly Announces Private Placement', 'https://g.example/news/feb', today - timedelta(days=200))
        lost = NewsRelease.objects.create(company=self.company, title='Grizzly Announces Private Placement',
                                          release_date=today - timedelta(days=13), url='https://g.example/news/sep')
        # A real duplicate stays suppressed and is not a candidate
        self.dismissed('Test Corp Upsizes Placement', 'https://g.example/news/u1', today - timedelta(days=20))
        NewsRelease.objects.create(company=self.company, title='Test Corp Upsizes Placement',
                                   release_date=today - timedelta(days=19), url='https://g.example/news/u2')

        out = self.run_cmd()
        self.assertIn('1 release(s) the old gate suppressed', out)
        self.assertEqual(NewsReleaseFlag.objects.count(), 0)

        with tempfile.TemporaryDirectory() as tmp, \
                patch('core.management.commands.reflag_suppressed_releases.backup_dir', return_value=Path(tmp)):
            out = self.run_cmd('--apply')
            backups = list(Path(tmp).glob('reflag_suppressed_releases-*.json'))
            self.assertEqual(len(backups), 1)
            self.assertIn(str(NewsReleaseFlag.objects.get(news_release=lost).id), backups[0].read_text())
        self.assertIn('1 financing flag(s)', out)
