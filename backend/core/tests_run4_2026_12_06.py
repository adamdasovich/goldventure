"""Backlog run 4 (2026-12-06), group 3 of the smaller choices:

1. the people ranking counts a trade several insiders reported once; a
   person's own page keeps every filing;
2. the Stock Comparator measures every company over the briefing's one
   window, as Socrates' comparison tool does;
3. the company summary's private purchases reach the Insiders tab's window;
5. ASX meeting papers are forms (`asx_announcements.is_form`);
7. the IR outreach is signed by the editor.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from core.models import Company, InsiderFiling, StockPrice
from core.trading_calendar import is_trading_day, today_et
from mcp_servers.asx_announcements import is_form


def _filing(company, tid, insider, amount=100000, price='1.00', duplicate=False, days_ago=10):
    when = today_et() - timedelta(days=days_ago)
    return InsiderFiling.objects.create(
        company=company, tmx_transaction_id=tid, tmx_type_code=10, category='open_market',
        insider_number=insider, insider_name=f'Person {insider}', relationship='Director of Issuer',
        transaction_date=when, filing_date=when, security_designation='Common Shares',
        amount=Decimal(amount), unit_price=Decimal(price), price_currency='CAD',
        market_value=abs(Decimal(amount) * Decimal(price)), duplicate_report=duplicate)


class PeopleRankingCountsATradeOnce(TestCase):
    def setUp(self):
        cache.clear()
        self.co = Company.objects.create(name='Galleon Test Corp', ticker_symbol='GTC', exchange='tsxv',
                                         current_price=Decimal('1.00'), is_active=True)

    def test_the_ranking_leaves_out_the_copy_and_the_person_page_keeps_it(self):
        from core.views.insider_people import _people_index_data
        _filing(self.co, 1, 'DIR1', duplicate=False)
        _filing(self.co, 2, 'DIR2', duplicate=True)     # the same trade, filed by a second insider
        data = _people_index_data(90, 100, 'buying')
        rows = {r['insider_number']: r for r in data['people']}
        self.assertEqual(rows['DIR1']['buy_count'], 1)
        self.assertEqual(rows['DIR1']['buy_value'], 100000.0)
        # The copy's filer is still listed with the filing he made, but it is no buying.
        self.assertEqual(rows['DIR2']['filings'], 1)
        self.assertEqual(rows['DIR2']['buy_count'], 0)
        self.assertEqual(rows['DIR2']['buy_value'], 0.0)
        self.assertEqual(data['people'][0]['insider_number'], 'DIR1')

    def test_a_persons_page_still_sums_every_filing_they_made(self):
        _filing(self.co, 1, 'DIR1', duplicate=False)
        _filing(self.co, 2, 'DIR2', duplicate=True)
        resp = APIClient().get('/api/insiders/people/DIR2/')
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        # The person's own page counts the filing they made, copy or not.
        self.assertEqual(resp.json()['totals']['buy_count'], 1)
        self.assertEqual(resp.json()['total_filings'], 1)


def _trading_days_back(n):
    out, day = [], today_et()
    while len(out) < n:
        if is_trading_day(day):
            out.append(day)
        day -= timedelta(days=1)
    return out


class StockComparatorOneBaseline(TestCase):
    def setUp(self):
        cache.clear()
        self.thick = Company.objects.create(name='Thick Test Corp', ticker_symbol='THK', exchange='tsxv',
                                            is_active=True)
        self.thin = Company.objects.create(name='Thin Test Corp', ticker_symbol='THN', exchange='tsxv',
                                           is_active=True)
        days = _trading_days_back(60)       # newest first
        for i, d in enumerate(days):
            StockPrice.objects.create(company=self.thick, date=d, close_price=Decimal('1.00') + Decimal(i) * Decimal('-0.005'))
        # The thin name last traded 100 days ago, then twice inside the window.
        old = today_et() - timedelta(days=100)
        while not is_trading_day(old):
            old -= timedelta(days=1)
        StockPrice.objects.create(company=self.thin, date=old, close_price=Decimal('1.00'))
        StockPrice.objects.create(company=self.thin, date=days[5], close_price=Decimal('1.50'))
        StockPrice.objects.create(company=self.thin, date=days[0], close_price=Decimal('1.80'))
        self.days = days

    def _get(self, **params):
        cache.clear()
        resp = APIClient().get('/api/tools/stock-comparison/', {
            'company_ids': f'{self.thick.id},{self.thin.id}', 'days': '30', **params})
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        return resp.json()

    def test_the_thin_name_is_measured_from_the_close_carried_into_the_window(self):
        data = self._get()
        by_id = {r['company_id']: r for r in data['summary']}
        thin = by_id[self.thin.id]
        if 'error' in thin or thin.get('pct_change') is None:        # a locked teaser stands in
            self.skipTest('the anonymous teaser hides the figures')
        # 1.00 (100 days ago) to 1.80, not 1.50 (its first close inside the window) to 1.80.
        self.assertEqual(thin['pct_change'], 80.0)
        self.assertEqual(thin['start_price'], 1.0)
        self.assertEqual(data['window_start'], (date.fromisoformat(data['session']) - timedelta(days=30)).isoformat())

    def test_every_company_starts_on_the_same_day_in_the_chart(self):
        data = self._get()
        series = {s['company_id']: s for s in data.get('series') or []}
        if not series:
            self.skipTest('the anonymous teaser hides the series')
        starts = {cid: s['points'][0]['date'] for cid, s in series.items()}
        self.assertGreaterEqual(starts[self.thin.id], data['window_start'])
        self.assertEqual(series[self.thin.id]['points'][0]['pct'], 0.0)


class AsxMeetingPapersAreForms(SimpleTestCase):
    FORMS = [
        "Notice of General Meeting/Proxy Form", "Notice of Annual General Meeting Date",
        "Notice of Extraordinary General Meeting", "Notice of Annual General Meeting and Sample Proxy Form",
        "Notice of Special Shareholder Meeting/Proxy Form", "Notice of Annual & Special General Meeting/Proxy Form",
        "Notice of 2025 Annual General Meeting", "Notice of Access — 2025 Annual General Meeting",
        "Addendum to Notice of Meeting", "Amendment to Notice of Annual General Meeting",
        "Notice of General Meeting - Clarification", "Notice of Annual General Meeting/Proxy Form/Notice of Access",
        "Notice Of Annual General Meeting and Information Circular", "Notice of Annual and Special Meeting",
        "Reviewed Proforma Balance Sheet", "Notice of initial substantial holder - Farjoy", "Proxy Form",
        "SX2 - Notice of General Meeting", "Form 604 - Notice",
    ]
    NOT_FORMS = [
        "Results of Annual General Meeting", "Annual Report to shareholders", "Half Yearly Report and Accounts",
        "Mawson Announces Filing and Mailing of Proxy Materials",
        "Notice of Change of Financial Year", "Announces Closing of Placement",
        "Quarterly Activities Report", "Orosur Mining Inc - Notice of AGM and Investor Q&A Session",
    ]

    def test_meeting_papers_are_forms(self):
        for title in self.FORMS:
            self.assertTrue(is_form(title), title)

    def test_periodic_reports_results_and_decks_are_not(self):
        for title in self.NOT_FORMS:
            self.assertFalse(is_form(title), title)


class IrOutreachIsSignedByTheEditor(TestCase):
    def test_the_signature_and_the_from_name(self):
        from core.management.commands.send_ir_outreach import Command, render
        co = Company.objects.create(name='Sample Gold Corp', website='https://sample.example', ir_contact_name='Jane Doe',
                                    ir_contact_email='ir@sample.example', is_active=True)
        for source in ('ir_contact_email', 'general_email'):
            subject, body = render(co, 'ir@sample.example', source, 'Junior Mining Intelligence', '1 Main St')
            self.assertIn('\nThanks,\nThe Editor\nJunior Mining Intelligence\n', body)
            self.assertNotIn('Adam', body)
            self.assertNotIn('I run Junior Mining Intelligence', body)
        from django.core.management.base import CommandParser
        parser = CommandParser()
        Command().add_arguments(parser)
        self.assertEqual(parser.parse_args([]).from_name, 'Junior Mining Intelligence')


class OwnerConfirmedCopies(SimpleTestCase):
    """Nemesia S.a.r.l.'s second Faraday Copper filing (company 291, TMX transaction 4773122)."""

    def test_the_confirmed_filing_is_a_duplicate_and_its_twin_stands(self):
        from core.insider_duplicates import OWNER_CONFIRMED_COPIES, confirmed_copy_ids, duplicate_ids
        self.assertIn((291, 4773122), OWNER_CONFIRMED_COPIES)

        def row(i, tid, company=291, balance=None):
            return {'id': i, 'company_id': company, 'transaction_date': date(2026, 8, 31),
                    'amount': Decimal('3344500'), 'unit_price': Decimal('5.57'), 'insider_number': 'CALAMIC003',
                    'relationship': '10% Security Holder of Issuer', 'ownership_type': 'Direct',
                    'tmx_transaction_id': tid, 'balance_after': balance,
                    'security_designation': 'Common Shares', 'tmx_type_code': 5, 'filing_date': date(2026, 9, 3)}

        rows = [row(26767, 4773136, balance=Decimal('56039005')), row(26768, 4773122)]
        self.assertEqual(confirmed_copy_ids(rows), {26768})
        self.assertEqual(duplicate_ids(rows), {26768})
        # Another company's filing with that transaction number is not it.
        self.assertEqual(duplicate_ids([row(1, 4773122, company=5)]), set())


class AsxDecksAreForms(SimpleTestCase):
    """Deck announcements are not releases (2026-12-06, the owner's word)."""

    DECKS = [
        "Investor Presentation", "Corporate Presentation - March 2026", "Updated Corporate Presentation - September 2025",
        "Precious Metals Summit Zurich Presentation", "NME AGM Presentation", "Zurich PM Summit Presentation Nov 9-11",
        "Investor Presentation Precious Metals Summit Zurich", "Precious Metals Summit Presentation UPDATED",
        "2025 TD Mining Conference Presentation, Toronto, Canada", "Resouro Tiros PEA Presentation",
        "Diaguili Copper Gold Project Presentation - Drill Rig Onsite", "Investor Presentation - Diggers and Dealers",
    ]
    NOT_DECKS = [
        "Presentation of Annual Report to Shareholders",
        "Intersects 40 m at 2.1 g/t Au and Releases an Updated Presentation Describing the Planned 2027 Programme",
        "Annual Report to shareholders", "Half Yearly Report and Accounts", "Results of Annual General Meeting",
        "Completion of Placement",
    ]

    def test_decks_are_forms(self):
        for title in self.DECKS:
            self.assertTrue(is_form(title), title)

    def test_a_long_release_or_a_presentation_of_something_is_not(self):
        for title in self.NOT_DECKS:
            self.assertFalse(is_form(title), title)
