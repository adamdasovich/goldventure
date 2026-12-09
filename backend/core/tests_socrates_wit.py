"""Socrates' closing lines and counter-questions (core/socrates_wit.py,
2026-12-04; the Socrates Personality Layer doc, section 1; rollout 5).

What must hold: a closing line is one of the doc's nine word for word, is
offered to at most one answer in five and never the first, only on its
topics, a Bold one never in a conversation that names a company, and no
answer is sent an earlier one to copy; a counter-question is a template
filled from rows, after a hyped question about exactly one company, at most
one qualifying answer in four and never the first question.
"""

import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from core import socrates_wit as wit
from core.trading_calendar import today_et

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

DOC_LINES = [
    "Adjectives are free. Assays cost money.",
    "The press release has an opinion. The table has the numbers.",
    "A PEA is a question asked in the form of an answer.",
    "The cautionary statement is the paragraph the lawyers read twice.",
    "I know that I know nothing. The MD&A knows the cash balance.",
    "Know thyself. Also, know thy warrant schedule.",
    "Fully funded, as of the date of the release.",
    "Inferred ounces are the ones taken on trust. The report says so in writing.",
    "I have read the filing. The choice remains yours.",
]
# Adopted 2026-12-08 (the growth plan doc's "Copy adopted").
ADDED_LINES = [
    "'Up to' is a ceiling, not a forecast.",
    "Core length is what the drill saw. True width is what the deposit has.",
    "The form says what was bought. It never says why.",
    "A resource estimates what is there. A reserve is the part a study says pays to mine.",
]


class LinesTests(SimpleTestCase):
    def test_the_lines_are_the_docs_word_for_word(self):
        self.assertEqual([line.text for line in wit.CLOSING_LINES], DOC_LINES + ADDED_LINES)
        self.assertEqual({line.key for line in wit.CLOSING_LINES if line.tone == wit.BOLD},
                         {'warrants', 'fully_funded'})

    def test_the_added_lines_follow_their_own_topics(self):
        def keys(question):
            return [line.key for line in wit.eligible_lines(question, about_company=True)]
        self.assertEqual(keys("Has the up to $5M placement closed?"), ['up_to'])
        self.assertEqual(keys("What were the best intercepts in the last drill results?"), ['core_length'])
        self.assertEqual(keys("Did insiders buy in the last 90 days?"), ['insider_form'])
        self.assertEqual(keys("Does the project have a mineral reserve?"), ['reserve'])
        # The added topics leave the earlier lines' offers as they were.
        self.assertEqual(keys("How long will the cash last?"), ['mda'])
        self.assertEqual(keys("How much of the resource is Inferred?"), ['inferred'])

    def test_an_added_line_is_found_and_stripped_however_its_quotes_are_set(self):
        text = "The round is open.\n\n‘Up to’ is a ceiling, not a forecast.\n"
        self.assertEqual([line.key for line in wit.lines_in(text)], ['up_to'])
        self.assertEqual(wit.strip_lines(text), "The round is open.")

    def test_up_to_is_a_placement_only_before_an_amount(self):
        self.assertEqual(wit.topics_of("What is the most up to date resource category for the project?"),
                         {'resource'})
        self.assertEqual(wit.topics_of("Did it intersect up to 5 g/t gold?"), {'drill'})
        for question in ("Why was it up to $5 million?", "Why up to C$10M?", "Was it up to CAD 2M?",
                         "Up to 20,000,000 units at $0.10?", "What does 'up to' mean here?"):
            self.assertEqual(wit.topics_of(question), {'placement'}, question)

    def test_three_idioms_are_not_their_topics(self):
        self.assertEqual(wit.topics_of("Which hedge funds hold it?"), set())
        # The review of 2026-12-09: a hyphen, two separators, and funds as holders.
        for question in ("Which funds hold it?", "What institutional funds own shares?",
                         "Is there any hedge-fund ownership?", "Do hedge  funds like it?",
                         "Which pension - funds bought in?", "Have any funds sold out of the stock?",
                         "Which mutual-funds are holding it?"):
            self.assertEqual(wit.topics_of(question), set(), question)
        self.assertEqual(wit.topics_of("Does it have the funds to finish the drill program?"),
                         {'funding', 'drill'})
        self.assertEqual(wit.topics_of("How will it fund the next program?"), {'funding'})
        self.assertEqual(wit.topics_of("Are the funds held in escrow released yet?"), {'funding'})
        self.assertEqual(wit.topics_of("That raises questions about the CEO."), set())
        self.assertEqual(wit.topics_of("Does the CEO have a proven track record?"), set())
        # The money and reserve senses stay.
        self.assertEqual(wit.topics_of("How has it funded itself?"), {'funding'})
        self.assertEqual(wit.topics_of("Is it raising money?"), {'funding'})
        self.assertEqual(wit.topics_of("Which have a million proven ounces?"), {'reserve'})

    def test_a_question_off_every_topic_is_offered_nothing(self):
        self.assertEqual(wit.topics_of("Who is the CEO, and where is the head office?"), set())
        self.assertEqual(wit.eligible_lines("Who is the CEO?", about_company=False), ())

    def test_lines_follow_the_questions_topic(self):
        def keys(question, about_company=False, used=None):
            return [line.key for line in wit.eligible_lines(question, about_company=about_company, used=used)]
        self.assertEqual(keys("What did the latest press release say?"), ['adjectives', 'opinion'])
        self.assertEqual(keys("What does the PEA assume?"), ['pea', 'cautionary'])
        self.assertEqual(keys("What NPV does the feasibility study give?"), ['cautionary'])
        self.assertEqual(keys("How long will the cash last?", about_company=True), ['mda'])
        self.assertEqual(keys("How much of the resource is Inferred?"), ['inferred'])
        self.assertEqual(keys("Should I buy it?"), ['choice'])
        self.assertEqual(keys("Is Northern Bluff a good investment?"), ['choice'])

    def test_a_bold_line_only_when_no_company_is_named(self):
        question = "Which juniors carry the largest warrant overhang, and who calls itself fully funded?"
        self.assertEqual({line.key for line in wit.eligible_lines(question, about_company=False)},
                         {'warrants', 'fully_funded', 'mda'})
        self.assertEqual({line.key for line in wit.eligible_lines(question, about_company=True)}, {'mda'})

    def test_a_line_used_in_the_conversation_is_not_offered_again(self):
        self.assertEqual([line.key for line in wit.eligible_lines(
            "What did the release say?", about_company=True, used={'adjectives'})], ['opinion'])

    def test_the_offer_carries_only_the_eligible_lines_whole(self):
        lines = wit.eligible_lines("What does the PEA assume?", about_company=True)
        text = wit.offer_text(lines)
        self.assertIn("- A PEA is a question asked in the form of an answer. (only if ", text)
        self.assertIn("- The cautionary statement is the paragraph the lawyers read twice. (only if ", text)
        for other in DOC_LINES:
            if other not in [line.text for line in lines]:
                self.assertNotIn(other, text)
        self.assertIn("word for word", text)
        self.assertIn("[[follow-up]]", text)
        # The block hands over to the question (without it the model took the
        # note for the whole message on a question that names no company).
        self.assertTrue(text.endswith("The reader's question follows."))

    def test_a_line_is_found_however_the_model_set_it(self):
        self.assertEqual([line.key for line in wit.lines_in("Body.\n\n*Adjectives are free. Assays cost money.*")],
                         ['adjectives'])
        self.assertEqual([line.key for line in wit.lines_in(
            "Body.\n\nI know that I know nothing.\nThe MD&A  knows the cash balance.")], ['mda'])
        self.assertEqual(wit.lines_in("Adjectives are cheap. Assays cost money."), [])
        self.assertEqual(wit.lines_in(""), [])

    def test_the_history_the_model_is_sent_has_no_line_in_it(self):
        history = [
            {'role': 'user', 'content': "What about its warrants?"},
            {'role': 'assistant', 'content': "Body of the answer.\n\nKnow thyself. Also, know thy warrant schedule."},
            {'role': 'user', 'content': "And the PEA?"},
            {'role': 'assistant', 'content': "The PEA says this.\n\n_A PEA is a question asked in the form of an answer._"},
            {'role': 'assistant', 'content': "Adjectives are free. Assays cost money."},
        ]
        used = wit.strip_history(history)
        self.assertEqual(used, {'warrants', 'pea', 'adjectives'})
        self.assertEqual(history[1]['content'], "Body of the answer.")
        self.assertEqual(history[3]['content'], "The PEA says this.")
        # A turn that is nothing but the line stays as it is (an empty turn is refused by the API).
        self.assertEqual(history[4]['content'], "Adjectives are free. Assays cost money.")
        self.assertEqual(history[0]['content'], "What about its warrants?")
        self.assertEqual(wit.strip_history(None), set())

    def test_hype_markers(self):
        for question in ["Will it 10x?", "Is this going to the moon", "the next Barrick?", "It will double soon",
                         "you can't lose", "what is the price target", "How high can it go?",
                         "Is it undervalued?", "the next big discovery", "a ten-bagger", "a ten bagger"]:
            self.assertIsNotNone(wit.hype_marker(question), question)
        self.assertIsNone(wit.hype_marker("What did the latest drill results show?"))

    def test_a_companys_own_name_is_not_a_marker(self):
        names = ("Blue Moon Metals Inc.", "Blue Moon Metals")
        self.assertIsNone(wit.hype_marker("What did Blue Moon Metals announce?", names, "MOON"))
        self.assertIsNone(wit.hype_marker("How is MOON trading?", names, "MOON"))
        self.assertEqual(wit.hype_marker("Is Blue Moon Metals going to the moon?", names, "MOON"), "moon")

    def test_figures_print_as_a_reader_would_write_them(self):
        self.assertEqual([wit.millions(n) for n in (49_412_000, 12_000_000, 540_000)], ['49.4M', '12M', '0.5M'])
        self.assertEqual([wit.ounces_text(n) for n in (1_234_000, 850_400, 999_700)], ['1.2M', '850,000', '1M'])
        self.assertEqual([wit.money(n) for n in (999_999.4, 735_000, 46_300_000, 3_562)],
                         ['C$1.0M', 'C$735,000', 'C$46.3M', 'C$3,562'])
        self.assertEqual([wit.percent(s) for s in (0.006, 0.05, 0.074, 0.0996, 0.47, 1.0)],
                         ['0.6%', '5%', '7.4%', '10%', '47%', '100%'])
        self.assertEqual([wit.round_priced(v) for v in ('1.0184', '0.175', '3.50', 7, '0.4552')],
                         [False, True, True, True, False])
        self.assertEqual(wit.possessive("Metals Creek Resources"), "Metals Creek Resources'")
        self.assertEqual(wit.possessive("Banyan Gold"), "Banyan Gold's")

    def test_the_short_name_drops_the_legal_tail(self):
        def short(name):
            return wit.short_name(type('C', (), {'name': name})())
        self.assertEqual(short("Banyan Gold Corp."), "Banyan Gold")
        self.assertEqual(short("Agnico Eagle Mines Limited"), "Agnico Eagle Mines")
        self.assertEqual(short("1911 Gold Corporation"), "1911 Gold")
        self.assertEqual(short("Snowline Gold"), "Snowline Gold")


def _user(name="witreader"):
    return get_user_model().objects.create_user(username=name, email=f"{name}@example.com", password="x" * 12)


def _usage(user):
    from core.views.ai_chat import get_or_create_ai_usage
    return get_or_create_ai_usage(user)


def _company(**kw):
    from core.models import Company
    values = dict(name="Northern Bluff Resources Ltd.", status="public", exchange="tsxv", ticker_symbol="NBX",
                  is_active=True, shares_outstanding=59_100_000, shares_outstanding_source="tmx",
                  shares_outstanding_as_of=today_et() - timedelta(days=6), current_price=Decimal("0.20"))
    values.update(kw)
    return Company.objects.create(**values)


def _close(company, price, days_ago=1, currency="CAD"):
    from core.models import StockPrice
    return StockPrice.objects.create(company=company, close_price=Decimal(str(price)), currency=currency,
                                     date=today_et() - timedelta(days=days_ago))


def _round(company, days_ago, amount, classes=(), url="https://nbx.test/news/r", **kw):
    from core.models import Financing, FinancingStructure
    closed = today_et() - timedelta(days=days_ago)
    values = dict(company=company, financing_type="private_placement", status="closed", is_closed=True,
                  announced_date=closed, closing_date=closed, amount_raised_usd=Decimal(str(amount)),
                  press_release_url=url)
    values.update(kw)
    f = Financing.objects.create(**values)
    for i, (kind, price, count, extra) in enumerate(classes):
        FinancingStructure.objects.create(financing=f, kind=kind, price=Decimal(str(price)), securities_count=count,
                                          amount=Decimal(str(price)) * count, sort_order=i, **extra)
    return f


def _warrant(strike, ratio="1", expires_in=400):
    return {"warrants_per_unit": Decimal(ratio) if ratio is not None else None,
            "warrant_strike_price": Decimal(str(strike)),
            "warrant_expiry_date": today_et() + timedelta(days=expires_in)}


@override_settings(CACHES=LOCMEM)
class RateTests(TestCase):
    """The counters: who is offered a line, and when."""

    def setUp(self):
        cache.clear()
        self.user = _user()
        self.usage = _usage(self.user)

    def _ask(self, question, answer=None, *, use_line=True, counted=True, **kw):
        """One question through begin / the recorded answer / finish."""
        turn = wit.begin(self.user, self.usage, question, **kw)
        if counted:
            self.usage.record_usage(10)
        if answer is None:
            answer = "The body of the answer."
            if turn.offer and use_line:
                answer += "\n\n" + turn.offered[0].text
        turn.finish(answer, counted=counted)
        self.usage.refresh_from_db()
        return turn

    def test_the_columns_start_where_the_rate_starts(self):
        self.assertEqual((self.usage.wit_answers_since_line, self.usage.wit_qualifying_since_counter),
                         (wit.SINCE_LINE_START, wit.SINCE_COUNTER_START))

    def test_one_answer_in_five_and_never_the_first(self):
        question = "What did the latest press release say?"
        offered = [bool(self._ask(question).offer) for _ in range(12)]
        #          1st    2nd   3    4      5      6      7     8      9      10     11     12th
        self.assertEqual(offered, [False, True, False, False, False, False, True, False, False, False, False, True])

    def test_a_slot_the_answer_did_not_use_goes_back(self):
        question = "What does the PEA assume?"
        self._ask(question)
        first = self._ask(question, use_line=False)
        self.assertTrue(first.offer)
        self.assertEqual(self.usage.wit_answers_since_line, wit.SINCE_LINE_START)
        self.assertTrue(self._ask(question).offer)
        self.assertEqual(self.usage.wit_answers_since_line, 0)

    def test_a_question_off_topic_is_not_offered_and_counts_as_an_answer(self):
        self._ask("Who is the CEO?")
        turn = self._ask("Who chairs the board?")
        self.assertIsNone(turn.offer)
        self.assertEqual(self.usage.wit_answers_since_line, wit.SINCE_LINE_START + 2)

    def test_an_answer_that_was_given_back_spends_nothing(self):
        question = "How long will the cash last?"
        self._ask(question)
        before = self.usage.wit_answers_since_line
        turn = self._ask(question, answer="", counted=False)
        self.assertTrue(turn.offer)
        self.assertEqual(self.usage.wit_answers_since_line, wit.SINCE_LINE_START)
        self.assertGreaterEqual(before, wit.SINCE_LINE_START)

    def test_two_requests_cannot_both_take_the_slot(self):
        question = "What did the release say?"
        self._ask(question)
        one = wit.begin(self.user, self.usage, question)
        two = wit.begin(self.user, self.usage, question)
        self.assertTrue(one.offer)
        self.assertIsNone(two.offer)

    def test_a_line_with_no_offer_still_counts_against_the_rate(self):
        self._ask("Who is the CEO?")
        with self.assertLogs('core.socrates_wit', level='WARNING') as logs:
            turn = self._ask("Who chairs the board?", answer="Body.\n\nAdjectives are free. Assays cost money.")
        self.assertIsNone(turn.offer)
        self.assertEqual(self.usage.wit_answers_since_line, 0)
        self.assertIn('closing line with no offer', logs.output[0])

    def test_a_cross_examination_and_the_saturday_re_ask_get_nothing(self):
        question = "What did the release say?"
        self._ask(question)
        before = self.usage.wit_answers_since_line
        for mode in ('cross_examine', 'recurring'):
            history = [{'role': 'assistant', 'content': "Body.\n\nAdjectives are free. Assays cost money."}]
            turn = self._ask(question, mode=mode, history=history)
            self.assertIsNone(turn.offer)
            self.assertFalse(turn.active)
            # The earlier line is still kept from the model.
            self.assertEqual(history[0]['content'], "Body.")
        self.assertEqual(self.usage.wit_answers_since_line, before)

    def test_a_bold_line_is_kept_off_a_conversation_about_a_company(self):
        _company()
        cache.clear()
        self._ask("Who is the CEO?")
        question = "How large is the warrant overhang?"
        history = [{'role': 'user', 'content': "Tell me about Northern Bluff Resources."},
                   {'role': 'assistant', 'content': "It is a junior."}]
        turn = wit.begin(self.user, self.usage, question, history=history)
        self.assertIsNone(turn.offer)       # the only line on the topic is Bold
        turn = wit.begin(self.user, self.usage, question)
        self.assertEqual([line.key for line in turn.offered], ['warrants'])

    def test_a_line_already_in_the_conversation_is_not_offered_again(self):
        self._ask("Who is the CEO?")
        history = [{'role': 'user', 'content': "What did the release say?"},
                   {'role': 'assistant', 'content': "Body.\n\nAdjectives are free. Assays cost money."}]
        turn = wit.begin(self.user, self.usage, "And the release before it?", history=history)
        self.assertEqual([line.key for line in turn.offered], ['opinion'])
        self.assertNotIn("Adjectives are free", turn.offer)

    def test_a_usage_that_is_not_a_row_makes_no_offer_and_no_error(self):
        turn = wit.begin(self.user, mock.MagicMock(), "What did the release say?")
        self.assertIsNone(turn.offer)
        self.assertIsNone(turn.finish("Body.", counted=True))


@override_settings(CACHES=LOCMEM)
class CounterQuestionTests(TestCase):
    """The three templates, each filled from rows."""

    def setUp(self):
        cache.clear()
        self.user = _user("witasker")
        self.today = today_et()

    def test_the_largest_live_class_above_the_last_close(self):
        c = _company()
        _close(c, "0.20")
        _round(c, 300, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30"))])
        _round(c, 200, 600_000, [("wc_units", "0.15", 4_000_000, _warrant("0.25"))])
        self.assertEqual(
            wit.warrant_question(c, self.today),
            "10M Northern Bluff Resources warrants sit at C$0.30, 50% above the last close. "
            "What happens to the share count if the price gets there?")

    def test_warrants_that_do_not_qualify_are_passed_over(self):
        c = _company()
        _close(c, "0.20")
        # In the money, expired, a ratio that is assumed, a converted strike: none is asked about.
        _round(c, 400, 1_500_000, [("wc_units", "0.10", 15_000_000, _warrant("0.15"))])
        _round(c, 390, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30", expires_in=-5))])
        _round(c, 380, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30", ratio=None))])
        _round(c, 370, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.4552"))])
        self.assertIsNone(wit.warrant_question(c, self.today))
        # Too small to be an overhang.
        _round(c, 360, 80_000, [("wc_units", "0.20", 400_000, _warrant("0.30"))])
        self.assertIsNone(wit.warrant_question(c, self.today))

    def test_no_warrant_question_without_a_recent_close_in_canadian_dollars(self):
        c = _company()
        _round(c, 300, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30"))])
        self.assertIsNone(wit.warrant_question(c, self.today))                 # no close at all
        _close(c, "0.20", days_ago=30)
        self.assertIsNone(wit.warrant_question(c, self.today))                 # a stale one
        _close(c, "0.20", days_ago=1, currency="USD")
        self.assertIsNone(wit.warrant_question(c, self.today))
        asx = _company(name="Southern Reef Ltd", ticker_symbol="SRF", exchange="asx")
        _close(asx, "0.20")
        _round(asx, 300, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30"))])
        self.assertIsNone(wit.warrant_question(asx, self.today))

    def test_a_round_from_before_a_consolidation_is_not_asked_about(self):
        from core.models import ShareConsolidation
        c = _company()
        _close(c, "0.20")
        _round(c, 300, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30"))])
        ShareConsolidation.objects.create(company=c, old_shares=Decimal("5"), new_shares=Decimal("1"),
                                          last_old_day=self.today - timedelta(days=100), source="release")
        self.assertIsNone(wit.warrant_question(c, self.today))

    def _placement(self, c, amount="5000000", price="4.00", closed_days_ago=21, **kw):
        from core.models import Financing
        values = dict(company=c, financing_type='private_placement', status='closed', is_closed=True,
                      announced_date=self.today - timedelta(days=closed_days_ago + 9),
                      closing_date=self.today - timedelta(days=closed_days_ago),
                      price_per_share=Decimal(price), amount_raised_usd=Decimal(amount),
                      press_release_url="https://fgt.test/news/closing")
        values.update(kw)
        return Financing.objects.create(**values)

    def _take_up(self, c, tid, amount, price, days_ago=20, currency='CAD'):
        from core.models import InsiderFiling
        when = self.today - timedelta(days=days_ago)
        return InsiderFiling.objects.create(
            company=c, tmx_transaction_id=tid, tmx_type_code=7, category='private',
            insider_number=f'N{tid}', insider_name=f'Holder {tid}', relationship='Director',
            transaction_date=when, filing_date=when, security_designation='Common Shares',
            amount=Decimal(amount), unit_price=Decimal(price), price_currency=currency,
            market_value=abs(Decimal(amount) * Decimal(price)))

    def test_insiders_take_up_of_the_last_placement(self):
        c = _company(name="Found Gold Test Corp", ticker_symbol="FGT", current_price=Decimal("4.10"))
        self._placement(c)
        self._take_up(c, 1, 400_000, "4.00")
        with mock.patch('core.entitlements.meets_tier', return_value=True):
            self.assertEqual(
                wit.insider_question(c, self.user, self.today),
                "Insiders took 32% of Found Gold Test's last placement, C$1.6M of C$5.0M. "
                "How much of their own money is in the thesis?")
        # The dollars are a Prospector figure.
        with mock.patch('core.entitlements.meets_tier', return_value=False):
            self.assertIsNone(wit.insider_question(c, self.user, self.today))

    def test_no_insider_question_when_the_last_placement_is_not_settled(self):
        c = _company(name="Found Gold Test Corp", ticker_symbol="FGT", current_price=Decimal("4.10"))
        self._placement(c)
        self._take_up(c, 1, 400_000, "4.00")
        with mock.patch('core.entitlements.meets_tier', return_value=True):
            self.assertIsNotNone(wit.insider_question(c, self.user, self.today))
            # A newer round still open: "the last placement" would be that one.
            later = self._placement(c, closed_days_ago=2, status='announced', is_closed=False, closing_date=None,
                                    announced_date=self.today - timedelta(days=3))
            self.assertIsNone(wit.insider_question(c, self.user, self.today))
            later.delete()
            # Closed three days ago: its filings may not be in yet.
            fresh = self._placement(c, closed_days_ago=3)
            self.assertIsNone(wit.insider_question(c, self.user, self.today))
            fresh.delete()
            self.assertIsNotNone(wit.insider_question(c, self.user, self.today))

    def test_no_insider_question_on_filings_that_cannot_be_summed(self):
        c = _company(name="Found Gold Test Corp", ticker_symbol="FGT", current_price=Decimal("4.10"))
        self._placement(c)
        with mock.patch('core.entitlements.meets_tier', return_value=True):
            self.assertIsNone(wit.insider_question(c, self.user, self.today))      # no take-up matched
            self._take_up(c, 1, 400_000, "4.00", currency='USD')                    # a filing in US dollars
            self.assertIsNone(wit.insider_question(c, self.user, self.today))

    def test_a_bought_deal_after_the_placement_is_the_last_placement(self):
        # 2026-12-06, the owner's choice: Strike Point's question had quoted
        # its small placement though a bought deal closed after it.
        c = _company(name="Found Gold Test Corp", ticker_symbol="FGT", current_price=Decimal("4.10"))
        self._placement(c, closed_days_ago=60)
        self._take_up(c, 1, 400_000, "4.00", days_ago=58)
        deal = self._placement(c, amount="20000000", price="5.00", closed_days_ago=21, financing_type='bought_deal')
        with mock.patch('core.entitlements.meets_tier', return_value=True):
            # The bought deal is the last one on file and no insider filing matches it: no question.
            self.assertIsNone(wit.insider_question(c, self.user, self.today))
            self._take_up(c, 2, 200_000, "5.00", days_ago=20)
            question = wit.insider_question(c, self.user, self.today)
        self.assertEqual(question, "Insiders took 5% of Found Gold Test's last bought deal, C$1.0M of C$20.0M. "
                                   "How much of their own money is in the thesis?")
        deal.delete()

    def test_how_high_is_a_price_question_only(self):
        for text in ("How high can it go?", "how high will FGT run from here", "How high could the stock climb?"):
            self.assertIsNotNone(wit.hype_marker(text), text)
        for text in ("How high is the grade at Hole 12?", "How high are the inferred ounces?"):
            self.assertIsNone(wit.hype_marker(text), text)

    def test_a_meaning_question_with_no_company_gets_no_closing_line(self):
        for text in ("What does fully funded mean?", "What is a flow-through share?", "Define fully funded.",
                     "What is the meaning of inferred resources?"):
            self.assertEqual(wit.eligible_lines(text, about_company=False), (), text)
        # A question that names a company, or that is not a request for a meaning, is judged as before.
        self.assertTrue(wit.eligible_lines("Is a company that says it is fully funded really funded?",
                                           about_company=False))

    def _resource(self, project, category, ounces, days_ago=200):
        from core.models import ResourceEstimate
        day = self.today - timedelta(days=days_ago)
        return ResourceEstimate.objects.create(
            project=project, category=category, tonnes=Decimal("10000000"), gold_grade_gpt=Decimal("1.5"),
            gold_ounces=Decimal(str(ounces)), report_date=day, effective_date=day)

    def _project(self, c, commodity="gold", name="Bluff Project", flagship=True):
        from core.models import Project
        return Project.objects.create(company=c, name=name, project_stage="resource", primary_commodity=commodity,
                                      country="Canada", is_flagship=flagship, is_active=True)

    def test_the_inferred_share_of_a_gold_resource(self):
        c = _company()
        p = self._project(c)
        self._resource(p, 'indicated', 1_000_000)
        self._resource(p, 'inferred', 500_000)
        # An older estimate of the same project is not added to the newest.
        self._resource(p, 'inferred', 9_000_000, days_ago=900)
        self.assertEqual(
            wit.inferred_question(c),
            "Northern Bluff Resources carries 1.5M oz in its resource, 33% of it Inferred. "
            "How many of those ounces would you count before the next estimate?")

    def test_no_inferred_question_off_gold_or_with_little_inferred(self):
        silver = _company(name="Silver Bluff Corp.", ticker_symbol="SBF")
        p = self._project(silver, commodity="silver")
        self._resource(p, 'indicated', 1_000_000)
        self._resource(p, 'inferred', 500_000)
        self.assertIsNone(wit.inferred_question(silver))
        c = _company()
        p = self._project(c)
        self._resource(p, 'indicated', 1_000_000)
        self._resource(p, 'inferred', 50_000)       # under a tenth
        self.assertIsNone(wit.inferred_question(c))

    def test_only_a_hyped_question_about_exactly_one_company(self):
        c = _company()
        other = _company(name="Found Gold Test Corp", ticker_symbol="FGT")
        cache.clear()
        _close(c, "0.20")
        _round(c, 300, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30"))])
        hyped = "Is Northern Bluff Resources undervalued? Could it 10x?"
        picked = wit.counter_question(hyped, None, self.user)
        self.assertEqual(picked[0], 'warrants')
        self.assertIn("10M Northern Bluff Resources warrants sit at C$0.30", picked[1])
        self.assertEqual(wit.counter_question(hyped, None, self.user), picked)      # the same every time
        self.assertEqual(wit.counter_question("Could it 10x?", c, self.user), picked)   # a scoped question
        self.assertIsNone(wit.counter_question("What did Northern Bluff Resources announce?", None, self.user))
        self.assertIsNone(wit.counter_question("Which stock will 10x?", None, self.user))
        self.assertIsNone(wit.counter_question(
            "Will Northern Bluff Resources or Found Gold Test 10x first?", None, self.user))
        self.assertIsNone(wit.counter_question("Could Found Gold Test 10x?", c, self.user))
        # A company with nothing to fill a template from.
        self.assertIsNone(wit.counter_question("Could it 10x?", other, self.user))


def _events(response):
    body = b"".join(response.streaming_content).decode()
    return [json.loads(line[len("data: "):]) for line in body.splitlines() if line.startswith("data: ")]


@override_settings(CACHES=LOCMEM)
@mock.patch("core.views.ai_chat.OptimizedClaudeClient")
class PipelineTests(TestCase):
    """Both chat paths: the offer reaches the model through the turn
    context, and the counter-question takes the follow-up's place."""

    HYPED = "Is Northern Bluff Resources undervalued? Could it 10x?"
    COUNTER = ("10M Northern Bluff Resources warrants sit at C$0.30, 50% above the last close. "
               "What happens to the share count if the price gets there?")

    def setUp(self):
        cache.clear()
        self.user = _user("witpipe")
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.company = _company()
        _close(self.company, "0.20")
        _round(self.company, 300, 2_000_000, [("wc_units", "0.20", 10_000_000, _warrant("0.30"))])
        cache.clear()
        self.sent = []

    def _blocking_client(self, client_cls, answer="The body of the answer."):
        def chat(**kwargs):
            self.sent.append(kwargs)
            return {"message": answer, "follow_up": "What did the model ask next?", "tool_calls": [],
                    "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}
        client_cls.return_value.chat.side_effect = chat

    def _stream_client(self, client_cls, answer="The body of the answer."):
        def chat_stream(**kwargs):
            self.sent.append(kwargs)
            return iter([{"type": "text", "text": answer},
                         {"type": "done", "follow_up": "What did the model ask next?",
                          "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}}])
        client_cls.return_value.chat_stream.side_effect = chat_stream

    def _post(self, message, stream=False, **body):
        from core.models import UserAIUsage
        # The day's three questions are not what is under test.
        UserAIUsage.objects.filter(user=self.user).update(messages_today=0)
        url = "/api/claude/chat/stream/" if stream else "/api/claude/chat/"
        response = self.api.post(url, {"message": message, **body}, format="json")
        self.assertEqual(response.status_code, 200, getattr(response, 'content', b'')[:300])
        if stream:
            return next(e for e in _events(response) if e.get("type") == "done")
        return response.json()

    def test_the_offer_rides_on_the_turn_context_of_an_allowed_answer_only(self, client_cls):
        self._blocking_client(client_cls)
        self._post("What does the PEA assume?")                 # the first answer: never
        self.assertNotIn("Closing line.", self.sent[0]["turn_context"])
        self._post("What does the PEA assume?")
        context = self.sent[1]["turn_context"]
        self.assertIn("Closing line.", context)
        self.assertIn("A PEA is a question asked in the form of an answer.", context)
        self.assertNotIn("Adjectives are free", context)
        self._post("Who is the CEO?")                           # off topic
        self.assertNotIn("Closing line.", self.sent[2]["turn_context"])

    def test_a_cross_examination_carries_no_offer(self, client_cls):
        self._blocking_client(client_cls)
        self._post("What does the PEA assume?")
        self._post("Cross-examine that.", mode="cross_examine")
        self.assertNotIn("Closing line.", self.sent[1]["turn_context"])

    def test_the_history_reaches_the_model_without_an_earlier_line(self, client_cls):
        self._stream_client(client_cls)
        history = [{"role": "user", "content": "What did the release say?"},
                   {"role": "assistant", "content": "It said this.\n\nAdjectives are free. Assays cost money."}]
        self._post("And the one before it?", stream=True, conversation_history=history)
        self.assertEqual(self.sent[0]["conversation_history"][1]["content"], "It said this.")

    def test_a_counter_question_takes_the_follow_ups_place_and_is_saved(self, client_cls):
        from core.models import SocratesTurn
        self._blocking_client(client_cls)
        first = self._post(self.HYPED)                          # never on a first question
        self.assertEqual(first["follow_up"], "What did the model ask next?")
        second = self._post(self.HYPED)
        self.assertEqual(second["follow_up"], self.COUNTER)
        saved = SocratesTurn.objects.filter(role='assistant').order_by('-id').first()
        self.assertEqual(saved.follow_up, self.COUNTER)

    def test_one_qualifying_answer_in_four_on_the_stream(self, client_cls):
        self._stream_client(client_cls)
        got = [self._post(self.HYPED, stream=True)["follow_up"] == self.COUNTER for _ in range(7)]
        #                 1st    2nd   3      4      5      6     7th
        self.assertEqual(got, [False, True, False, False, False, True, False])

    def test_an_ordinary_question_keeps_the_models_follow_up(self, client_cls):
        self._stream_client(client_cls)
        self._post("Who is the CEO?", stream=True)
        done = self._post("What did Northern Bluff Resources announce?", stream=True)
        self.assertEqual(done["follow_up"], "What did the model ask next?")

    def test_no_counter_question_beside_a_closing_line(self, client_cls):
        hyped = "Should I buy Northern Bluff Resources? Will it 10x?"
        self._blocking_client(client_cls)
        self._post(hyped)
        self._blocking_client(client_cls, answer="Body.\n\nI have read the filing. The choice remains yours.")
        second = self._post(hyped)
        self.assertIn("Closing line.", self.sent[1]["turn_context"])
        self.assertEqual(second["follow_up"], "What did the model ask next?")

    def test_a_stream_that_fails_gives_the_slot_back(self, client_cls):
        from core.models import UserAIUsage
        self._blocking_client(client_cls)
        self._post("What does the PEA assume?")

        def broken(**kwargs):
            self.sent.append(kwargs)
            raise RuntimeError("the model call failed")
        client_cls.return_value.chat_stream.side_effect = broken
        response = self.api.post("/api/claude/chat/stream/", {"message": "What does the PEA assume?"}, format="json")
        events = _events(response)
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("Closing line.", self.sent[1]["turn_context"])
        self.assertEqual(UserAIUsage.objects.get(user=self.user).wit_answers_since_line, wit.SINCE_LINE_START)

    def test_the_saturday_re_ask_gets_neither(self, client_cls):
        from core.views.ai_chat import answer_question, get_or_create_ai_usage
        self._blocking_client(client_cls)
        self._post(self.HYPED)
        usage = get_or_create_ai_usage(self.user)
        usage.try_reserve_message()
        result = answer_question(self.user, "Should I buy Northern Bluff Resources? Will it 10x?", usage=usage,
                                 options={'mode': 'recurring', 'dialogue_id': None, 'save': False})
        self.assertNotIn("Closing line.", self.sent[1]["turn_context"])
        self.assertEqual(result["follow_up"], "What did the model ask next?")
