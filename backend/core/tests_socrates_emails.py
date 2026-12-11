"""
Ask Socrates in the emails (core/socrates_emails.py): the Friday Snapshot's
block, the welcome email's first box, the one-time first-question note and
its unsubscribe-from-everything link.

    manage.py test core.tests_socrates_emails
"""

import re
from datetime import date, datetime, timedelta
from html import unescape
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from celery.exceptions import SoftTimeLimitExceeded
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import socrates_emails
from core.email_service import EmailService, add_utm
from core.models import SocratesDialogue, User, UserAIUsage
from core.models.users import WeeklyMailLog
from core.views.dashboard import all_email_token, weekly_report_email_token

SITE = 'https://juniorminingintelligence.com'


def hrefs(html):
    """Every href in `html`, as a mail client would follow it."""
    return [unescape(h) for h in re.findall(r'href="([^"]+)"', html)]


def query(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


SNAPSHOT = {
    'top_developments': [
        {'company_name': 'Equinox Gold', 'company_id': 101, 'weekly_return_pct': -18.1,
         'catalyst': None},
        {'company_name': 'Aurania  Resources', 'company_id': 259, 'weekly_return_pct': -50.72,
         'catalyst': {'kind': 'release', 'title': 'Aurania Intersects 10.10 g/t Gold'}},
        {'company_name': 'OceanaGold', 'company_id': 141,
         'catalyst': {'kind': 'release', 'title': 'Drill Results at Didipio'}},
    ],
}


class AskUrlTests(SimpleTestCase):
    def test_the_question_arrives_as_typed_and_the_click_is_tagged(self):
        q = 'Which copper juniors in British Columbia have a market cap under C$50 million?'
        url = socrates_emails.ask_url(q, 'welcome_socrates')
        self.assertTrue(url.startswith(f'{SITE}/ask-socrates?'))
        self.assertEqual(query(url), {
            'q': q, 'utm_source': 'email', 'utm_medium': 'email',
            'utm_campaign': 'welcome_socrates',
        })

    def test_a_company_scopes_the_dialogue(self):
        url = socrates_emails.ask_url('What changed?', 'x', company_id=38)
        self.assertEqual(query(url)['company'], '38')
        self.assertNotIn('company', query(socrates_emails.ask_url('What changed?', 'x')))

    def test_the_emails_own_tagging_leaves_these_links_alone(self):
        # add_utm tags every site link with the email's campaign; a link that
        # carries its own keeps it, or GA4 could not tell the block's clicks.
        from django.utils.html import escape
        url = socrates_emails.ask_url('What changed at A & B?', 'snapshot_socrates')
        html = f'<a href="{escape(url)}">x</a> <a href="{SITE}/dashboard">y</a>'
        tagged = add_utm(html, 'weekly_report')
        first, second = hrefs(tagged)
        self.assertEqual(first, url)
        self.assertEqual(query(second)['utm_campaign'], 'weekly_report')


class WeeklyQuestionTests(SimpleTestCase):
    def test_the_first_development_with_something_behind_it(self):
        q = socrates_emails.weekly_question(SNAPSHOT, date(2026, 11, 20))
        self.assertEqual(
            q['question'],
            'What did Aurania Resources announce in the week ending November 20, '
            'and what does it change for the company?',
        )
        self.assertEqual(q['company_id'], 259)
        self.assertEqual(q['kind'], 'development')

    def test_the_price_move_is_never_in_the_question(self):
        # The week's biggest mover is sometimes an unrestated consolidation.
        q = socrates_emails.weekly_question(SNAPSHOT, date(2026, 11, 20))['question']
        self.assertNotIn('%', q)
        self.assertNotIn('50', q)

    def test_the_week_is_named_by_its_date_not_this_week(self):
        # Friday's email is opened on Monday.
        q = socrates_emails.weekly_question(SNAPSHOT, '2026-11-06')['question']
        self.assertIn('the week ending November 6,', q)
        self.assertNotIn('this week', q.lower())

    def test_no_development_with_a_release_is_the_general_question(self):
        for snapshot in (None, {}, {'top_developments': []},
                         {'top_developments': [{'company_name': 'Equinox Gold', 'catalyst': None}]},
                         {'top_developments': [{'company_name': '', 'catalyst': {'title': 'T'}}]}):
            q = socrates_emails.weekly_question(snapshot, date(2026, 11, 20))
            self.assertEqual(q, {'question': socrates_emails.FIRST_QUESTION,
                                 'company_id': None, 'kind': 'default'})

    def test_a_week_that_is_not_a_date_is_the_general_question(self):
        q = socrates_emails.weekly_question(SNAPSHOT, 'last Friday')
        self.assertEqual(q['kind'], 'default')

    def test_a_company_id_that_is_not_a_number_is_dropped(self):
        snap = {'top_developments': [{'company_name': 'A Co', 'company_id': '12; x',
                                      'catalyst': {'title': 'T'}}]}
        self.assertIsNone(socrates_emails.weekly_question(snap, date(2026, 11, 20))['company_id'])


class SnapshotBlockTests(SimpleTestCase):
    report = SimpleNamespace(html='', data_snapshot=SNAPSHOT, week_ending=date(2026, 11, 20))

    def test_the_block_links_the_question_under_the_company(self):
        block = socrates_emails.snapshot_block_html(self.report)
        self.assertIn('Ask Socrates about this week', block)
        (href,) = hrefs(block)
        self.assertEqual(query(href), {
            'q': 'What did Aurania Resources announce in the week ending November 20, '
                 'and what does it change for the company?',
            'company': '259', 'utm_source': 'email', 'utm_medium': 'email',
            'utm_campaign': 'snapshot_socrates',
        })

    def test_a_company_name_cannot_write_markup_into_the_email(self):
        snap = {'top_developments': [{'company_name': '<b>Evil</b> "Co" & Sons', 'company_id': 1,
                                      'catalyst': {'title': 'T'}}]}
        block = socrates_emails.snapshot_block_html(
            SimpleNamespace(data_snapshot=snap, week_ending=date(2026, 11, 20)))
        self.assertNotIn('<b>', block)
        self.assertIn('&lt;b&gt;Evil&lt;/b&gt;', block)
        (href,) = hrefs(block)
        self.assertIn('<b>Evil</b> "Co" & Sons', query(href)['q'])

    def test_without_a_development_the_heading_does_not_claim_the_week(self):
        block = socrates_emails.snapshot_block_html(
            SimpleNamespace(data_snapshot={}, week_ending=date(2026, 11, 20)))
        self.assertNotIn('about this week', block)
        self.assertIn(socrates_emails.FIRST_QUESTION, unescape(block))

    def test_the_marker_takes_the_block_once(self):
        for marker in ('<!-- socrates-block -->', '<!--socrates-block-->', '<!--  socrates-block  -->'):
            html = f'<p>top</p>{marker}<p>reports</p>{marker}'
            out = socrates_emails.inject_snapshot_block(html, '<div>BLOCK</div>')
            self.assertTrue(out.startswith('<p>top</p><div>BLOCK</div><p>reports</p>'), marker)
            self.assertEqual(out.count('BLOCK'), 1)

    def test_a_report_stored_before_the_marker_is_left_as_it_is(self):
        html = '<html><body><h2>Top Developments</h2></body></html>'
        self.assertEqual(socrates_emails.inject_snapshot_block(html, '<div>BLOCK</div>'), html)
        self.assertEqual(socrates_emails.inject_snapshot_block('', '<div>BLOCK</div>'), '')

    def test_a_backslash_in_the_block_is_not_a_group_reference(self):
        out = socrates_emails.inject_snapshot_block('<!-- socrates-block -->', r'a\1b\g<0>')
        self.assertEqual(out, r'a\1b\g<0>')

    def test_the_template_puts_the_marker_under_the_summary_at_full_width(self):
        # Between the summary and the two-column table, so the block is the
        # page's width. Inside the left column it was about 150px wide on a
        # phone and 1,905px down.
        html = render_to_string('reports/weekly_industry.html', {
            'executive_summary_html': 'SUMMARY', 'top_developments_html': 'TOPDEVS',
            'technical_reports_html': 'TECHREPORTS',
        })
        self.assertEqual(len(socrates_emails.SNAPSHOT_MARKER.findall(html)), 1)
        marker = socrates_emails.SNAPSHOT_MARKER.search(html).start()
        self.assertLess(html.index('SUMMARY'), marker)
        self.assertLess(marker, html.index('<table class="two-col">'))
        self.assertLess(marker, html.index('TOPDEVS'))
        # ... and the block lands there, outside any table cell.
        out = socrates_emails.inject_snapshot_block(html, '<div>BLOCK</div>')
        self.assertLess(out.index('SUMMARY'), out.index('BLOCK'))
        self.assertLess(out.index('BLOCK'), out.index('<td class="left">'))


class SnapshotEmailTests(SimpleTestCase):
    """EmailService.send_weekly_industry_report: the block goes into the
    email, and a failure in it never stops the report."""

    user = SimpleNamespace(id=7, email='reader@example.test')

    def send(self, html, block_error=None):
        report = SimpleNamespace(html=html, data_snapshot=SNAPSHOT, week_ending=date(2026, 11, 20))
        patches = [
            mock.patch.object(EmailService, 'is_configured', return_value=True),
            mock.patch.object(EmailService, '_send_html', return_value=True),
            mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': '1 Test St'}),
            mock.patch('core.views.dashboard._announcements', return_value=[]),
        ]
        if block_error is not None:
            patches.append(mock.patch('core.socrates_emails.snapshot_block_html',
                                      side_effect=block_error))
        started = [p.start() for p in patches]
        try:
            sent = EmailService.send_weekly_industry_report(
                self.user, report, 'https://x.test/r/', 'https://x.test/u/')
            return sent, started[1]
        finally:
            for p in patches:
                p.stop()

    BODY = ('<html><body><div class="exec">The summary</div><!-- socrates-block -->'
            '<h2>Top Developments</h2><p>rest</p></body></html>')

    def test_the_block_is_in_the_mail_with_its_own_campaign(self):
        sent, send = self.send(self.BODY)
        self.assertTrue(sent)
        html = send.call_args[0][2]
        self.assertIn('Ask Socrates about this week', html)
        self.assertNotIn('socrates-block', html)
        ask = [h for h in hrefs(html) if '/ask-socrates' in h]
        self.assertEqual(len(ask), 1)
        self.assertEqual(query(ask[0])['utm_campaign'], 'snapshot_socrates')
        self.assertLess(html.index('The summary'), html.index('Ask Socrates about this week'))
        self.assertLess(html.index('Ask Socrates about this week'), html.index('Top Developments'))
        # The plain-text part carries the question too.
        self.assertIn('What did Aurania Resources announce', send.call_args[0][3])

    def test_an_older_report_goes_out_without_one(self):
        sent, send = self.send('<html><body><h2>Top Developments</h2></body></html>')
        self.assertTrue(sent)
        self.assertNotIn('/ask-socrates', send.call_args[0][2])

    def test_a_failed_block_still_sends_the_report(self):
        sent, send = self.send(self.BODY, block_error=RuntimeError('snapshot'))
        self.assertTrue(sent)
        self.assertIn('Top Developments', send.call_args[0][2])
        self.assertNotIn('/ask-socrates', send.call_args[0][2])

    def test_the_soft_limit_is_raised_not_swallowed(self):
        with self.assertRaises(SoftTimeLimitExceeded):
            self.send(self.BODY, block_error=SoftTimeLimitExceeded())

    def test_the_plain_text_part_prints_characters_not_entities(self):
        # strip_tags does not unescape: "Gold &amp; Silver &mdash; up" until 2026-11-28.
        sent, send = self.send('<html><body><p>Gold &amp; Silver &mdash; up</p></body></html>')
        self.assertTrue(sent)
        text = send.call_args[0][3]
        self.assertIn('Gold & Silver — up', text)
        self.assertIn('Unsubscribe: https://x.test/u/', text)

    CITE = ('Junior Mining Intelligence, "Weekly Snapshot, week ending November 20, 2026", '
            'https://juniorminingintelligence.com/reports/weekly/2026-11-20 (CC BY 4.0).')

    def test_the_footer_cites_the_week_above_the_unsubscribe_line(self):
        # The SEO audit's area 6 (2026-12-11): the citation the report page
        # offers, and a link to its "Use these figures" block.
        sent, send = self.send(self.BODY)
        self.assertTrue(sent)
        html, text = send.call_args[0][2], send.call_args[0][3]
        self.assertIn('Cite as: ' + self.CITE, unescape(html))
        self.assertIn('Cite as: ' + self.CITE, text)
        self.assertLess(html.index('Cite as:'), html.index('Unsubscribe'))
        self.assertIn('to embed.\nYou are receiving', text)
        use = [h for h in hrefs(html) if '#use-these-figures' in h]
        self.assertEqual(len(use), 1)
        self.assertTrue(use[0].startswith(f'{SITE}/reports/weekly/2026-11-20?'))
        self.assertTrue(use[0].endswith('#use-these-figures'))
        self.assertEqual(query(use[0])['utm_campaign'], 'weekly_report')
        # The citation's address is text: a copy of it carries no tags.
        self.assertNotIn('2026-11-20?utm', unescape(html).split('Cite as: ')[1].split(' (CC BY 4.0)')[0])

    def test_the_citation_is_the_report_pages_word_for_word(self):
        # weeklyCiteLine in the frontend gives the page's "Copy the citation".
        from pathlib import Path

        from django.conf import settings

        from core.email_service import snapshot_cite_line
        ts = Path(settings.BASE_DIR).parent / 'frontend' / 'lib' / 'weeklyReportLinks.ts'
        if not ts.exists():
            self.skipTest('no frontend checkout beside the backend')
        source = ts.read_text(encoding='utf-8')
        shape = ('`Junior Mining Intelligence, "Weekly Snapshot, week ending ${label}", '
                 '${weeklyReportUrl(weekEnding)} (CC BY 4.0).`')
        self.assertIn(shape, source)
        self.assertIn('return `${SITE}/reports/weekly/${weekEnding}`;', source)
        self.assertIn(f'const SITE = "{SITE}";', source)
        self.assertEqual(snapshot_cite_line(date(2026, 11, 20)), self.CITE)
        self.assertIn('week ending December 4, 2026"', snapshot_cite_line(date(2026, 12, 4)))


class WelcomeEmailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='jane-doe', email='jane@example.test', password='a long enough phrase',
            first_name='Jane', last_name='Doe')

    def render(self):
        with mock.patch.object(EmailService, 'is_configured', return_value=True), \
                mock.patch.object(EmailService, '_send_html', return_value=True) as send:
            self.assertTrue(EmailService.send_welcome_email(self.user))
        return send.call_args[0][2]

    def check(self, html):
        self.assertIn('Start with a question for Socrates', html)
        # rindex: the template's opening comment lists its sections too, and
        # names the watchlist box before the body does.
        self.assertLess(html.index('Start with a question for Socrates'),
                        html.rindex('Start with a watchlist'))
        self.assertLess(html.rindex('Start with a watchlist'),
                        html.index('Community Forums'))
        ask = [h for h in hrefs(html) if '/ask-socrates' in h]
        self.assertEqual([query(h)['q'] for h in ask],
                         [q['question'] for q in socrates_emails.WELCOME_QUESTIONS])
        self.assertEqual({query(h)['utm_campaign'] for h in ask}, {'welcome_socrates'})
        self.assertEqual(query(ask[2])['company'], '38')
        # His old row in the feature list is gone: no link to an empty box.
        self.assertNotIn('🤖 Ask Socrates', html)
        self.assertNotIn(f'href="{SITE}/ask-socrates"', html)
        # The rest of the email is still tagged as before.
        dashboard = [h for h in hrefs(html) if '/dashboard' in h]
        self.assertTrue(dashboard)
        self.assertEqual({query(h)['utm_campaign'] for h in dashboard}, {'welcome'})
        # Nothing of the template language reaches the reader.
        self.assertNotIn('{{', html)
        self.assertNotIn('socrates_box_html', html)

    @override_settings(BETA_FREE_ACCESS=True)
    def test_the_beta_copy(self):
        html = self.render()
        self.check(html)
        self.assertIn('Three questions a day, free.', html)

    def test_the_plain_text_part_prints_characters_not_entities(self):
        self.user.first_name = "O'Neil"
        self.user.save()
        with mock.patch.object(EmailService, 'is_configured', return_value=True), \
                mock.patch.object(EmailService, '_send_html', return_value=True) as send:
            self.assertTrue(EmailService.send_welcome_email(self.user))
        html, text = send.call_args[0][2], send.call_args[0][3]
        self.assertRegex(html, r'&(?:[a-z]+|#\d+|#x[0-9a-f]+);')
        self.assertNotRegex(text, r'&(?:[a-z]+|#\d+|#x[0-9a-f]+);')

    @override_settings(BETA_FREE_ACCESS=False)
    def test_the_copy_outside_the_beta(self):
        html = self.render()
        self.check(html)
        # No subscription row: the free tier's three.
        self.assertIn('Three questions a day, free.', html)

    @override_settings(BETA_FREE_ACCESS=False)
    def test_an_account_with_no_daily_limit_is_not_told_of_one(self):
        with mock.patch('core.entitlements.chat_limit_for', return_value=0):
            box = socrates_emails.welcome_box_html(self.user)
        self.assertNotIn('a day', box)
        self.assertIn('Each of these opens him with the question typed in', box)


class FirstQuestionNoteTests(TestCase):
    """Who the note goes to, that it goes once, and what it says."""

    NOW = timezone.make_aware(datetime(2026, 12, 10, 15, 15))
    START = date(2026, 12, 1)

    def setUp(self):
        patcher = mock.patch.object(socrates_emails, 'NOTE_START', self.START)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._n = 0

    def user(self, days_old, **fields):
        self._n += 1
        u = User.objects.create_user(
            username=f'reader-{self._n}', email=f'reader{self._n}@example.test',
            password='a long enough phrase', first_name='Jane', **fields)
        User.objects.filter(pk=u.pk).update(date_joined=self.NOW - timedelta(days=days_old))
        u.refresh_from_db()
        return u

    def due(self, existing=False):
        return [u.id for u in socrates_emails.note_candidates(now=self.NOW, existing=existing)]

    def test_two_days_old_and_never_asked(self):
        u = self.user(3)
        self.assertEqual(self.due(), [u.id])

    def test_not_before_two_days(self):
        self.user(1)
        self.user(1.9)
        self.assertEqual(self.due(), [])

    def test_an_account_that_asked_is_left_alone(self):
        counted = self.user(3)
        UserAIUsage.objects.create(user=counted, total_messages=1)
        saved = self.user(3)
        SocratesDialogue.objects.create(user=saved, title='A question')
        zero = self.user(3)
        UserAIUsage.objects.create(user=zero, total_messages=0)
        self.assertEqual(self.due(), [zero.id])

    def test_an_account_that_turned_the_friday_email_off_gets_no_other(self):
        self.user(3, email_weekly_industry_report_enabled=False)
        self.assertEqual(self.due(), [])

    def test_staff_inactive_and_addressless_accounts_are_not_readers(self):
        self.user(3, is_staff=True)
        self.user(3, is_superuser=True)
        self.user(3, is_active=False)
        blank = self.user(3)
        User.objects.filter(pk=blank.pk).update(email='')
        self.assertEqual(self.due(), [])

    def test_the_daily_task_takes_new_accounts_and_the_one_off_the_older(self):
        new = self.user(3)            # joined Dec 7
        missed = self.user(8)         # joined Dec 2: a day the worker was down
        old = self.user(12)           # joined Nov 28, before NOTE_START
        older = self.user(90)
        self.assertEqual(self.due(), [missed.id, new.id])
        self.assertEqual(self.due(existing=True), [older.id, old.id])

    def test_a_new_account_missed_for_more_than_the_window_is_let_go(self):
        later = self.NOW + timedelta(days=30)
        u = self.user(3)
        self.assertEqual(
            [x.id for x in socrates_emails.note_candidates(now=later)], [])
        # ... and it is not the one-off's either: it was never an "existing" account.
        self.assertNotIn(u.id, [x.id for x in socrates_emails.note_candidates(now=later, existing=True)])

    def run_notes(self, sends=True, **kwargs):
        with mock.patch.object(EmailService, 'send_first_question_note',
                               return_value=sends) as send:
            lines = []
            result = socrates_emails.run_first_question_notes(
                now=self.NOW, report=lines.append, **kwargs)
        return result, send, lines

    def test_a_dry_run_sends_and_logs_nothing_and_shows_no_address(self):
        u = self.user(3)
        result, send, lines = self.run_notes()
        self.assertEqual((result['due'], result['would_send'], result['sent']), (1, 1, 0))
        send.assert_not_called()
        self.assertFalse(WeeklyMailLog.objects.exists())
        self.assertEqual(len(lines), 1)
        self.assertIn(f'user {u.id} ', lines[0])
        self.assertNotIn('@', lines[0])

    def test_it_is_sent_once(self):
        u = self.user(3)
        result, send, _ = self.run_notes(apply=True)
        self.assertEqual(result['sent'], 1)
        token = send.call_args[0][1]
        self.assertTrue(token.startswith(f'{SITE}/api/email/unsubscribe/?token='))
        self.assertEqual(
            list(WeeklyMailLog.objects.values_list('user_id', 'kind')),
            [(u.id, 'first_question')])
        again, send, _ = self.run_notes(apply=True)
        self.assertEqual((again['due'], again['sent']), (0, 0))
        send.assert_not_called()

    def test_a_send_that_failed_is_tried_again_next_time(self):
        self.user(3)
        result, _, _ = self.run_notes(apply=True, sends=False)
        self.assertEqual((result['sent'], result['failed']), (0, 1))
        self.assertFalse(WeeklyMailLog.objects.exists())
        self.assertEqual(len(self.due()), 1)

    def test_the_limit_takes_the_oldest_first(self):
        first = self.user(60)
        self.user(50)
        result, send, _ = self.run_notes(apply=True, existing=True, limit=1)
        self.assertEqual((result['due'], result['sent']), (2, 1))
        self.assertEqual(send.call_args[0][0].id, first.id)

    def test_the_note_says_one_thing(self):
        u = self.user(3)
        html = socrates_emails.note_html(u, 'https://x.test/u/?token=t', '1 Test St, Toronto')
        self.assertIn('Hi Jane,', html)
        self.assertIn('three questions a day for Socrates', html)
        self.assertIn(socrates_emails.FIRST_QUESTION, unescape(html))
        links = hrefs(html)
        ask = [h for h in links if '/ask-socrates?' in h]
        self.assertEqual(len(ask), 1)
        self.assertEqual(query(ask[0]), {
            'q': socrates_emails.FIRST_QUESTION, 'utm_source': 'email',
            'utm_medium': 'email', 'utm_campaign': 'first_question'})
        self.assertIn('https://x.test/u/?token=t', links)
        self.assertIn('Unsubscribe from all emails', html)
        self.assertIn('1 Test St, Toronto', html)
        self.assertIn('It is sent once.', html)
        text = socrates_emails.note_text(u, 'https://x.test/u/?token=t', '1 Test St, Toronto')
        for needed in (socrates_emails.FIRST_QUESTION, ask[0], 'https://x.test/u/?token=t',
                       '1 Test St, Toronto'):
            self.assertIn(needed, text)
        self.assertEqual(socrates_emails.note_subject(u),
                         'You have three questions a day. Here is one worth asking.')

    def test_a_name_cannot_write_markup_and_no_name_is_a_plain_greeting(self):
        u = self.user(3)
        u.first_name = '<i>Jo</i>'
        self.assertNotIn('<i>Jo', socrates_emails.note_html(u, 'https://x.test/u/', '1 Test St'))
        u.first_name = ''
        self.assertIn('Hello,', socrates_emails.note_html(u, 'https://x.test/u/', '1 Test St'))

    def test_no_postal_address_or_unsubscribe_link_no_send(self):
        u = self.user(3)
        with mock.patch.object(EmailService, 'is_configured', return_value=True), \
                mock.patch.object(EmailService, '_send_html', return_value=True) as send:
            with mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': ''}):
                self.assertFalse(EmailService.send_first_question_note(u, 'https://x.test/u/'))
            with mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': '1 Test St'}):
                self.assertFalse(EmailService.send_first_question_note(u, ''))
                send.assert_not_called()
                self.assertTrue(EmailService.send_first_question_note(u, 'https://x.test/u/'))
        args, kwargs = send.call_args
        self.assertEqual(args[0], u.email)
        self.assertEqual(args[1], 'You have three questions a day. Here is one worth asking.')
        self.assertEqual(kwargs['from_email'], 'info@juniorminingintelligence.com')
        # The unsubscribe link reaches the reader untagged.
        self.assertIn('href="https://x.test/u/"', args[2])

    def test_the_task_is_the_daily_run_and_never_the_one_off(self):
        from core.tasks_socrates import send_first_question_notes_task
        with mock.patch('core.socrates_emails.run_first_question_notes',
                        return_value={'sent': 0}) as run:
            send_first_question_notes_task()
        run.assert_called_once_with(apply=True)


class UnsubscribeFromEverythingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='jane-doe', email='jane@example.test', password='a long enough phrase',
            email_briefing_enabled=True, email_alerts_enabled=True)
        self.other = User.objects.create_user(
            username='john-roe', email='john@example.test', password='a long enough phrase',
            email_briefing_enabled=True, email_alerts_enabled=False)

    def flags(self, user):
        user.refresh_from_db()
        return (user.email_weekly_industry_report_enabled, user.email_briefing_enabled,
                user.email_alerts_enabled)

    def test_one_click_stops_all_three_for_that_account_only(self):
        r = self.client.get('/api/email/unsubscribe/', {'token': all_email_token(self.user)})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'unsubscribed from Junior Mining Intelligence emails')
        self.assertEqual(self.flags(self.user), (False, False, False))
        self.assertEqual(self.flags(self.other), (True, True, False))
        # ... and the account no longer qualifies for the note.
        User.objects.filter(pk=self.user.pk).update(
            date_joined=timezone.now() - timedelta(days=3))
        with mock.patch.object(socrates_emails, 'NOTE_START', date(2026, 1, 1)):
            self.assertEqual(socrates_emails.note_candidates(), [])

    def test_a_bad_token_changes_nothing(self):
        for token in ('', 'nonsense', weekly_report_email_token(self.user)):
            r = self.client.get('/api/email/unsubscribe/', {'token': token})
            self.assertContains(r, 'invalid or has expired')
        self.assertEqual(self.flags(self.user), (True, True, True))

    def test_the_other_routes_still_clear_one_flag_each(self):
        r = self.client.get('/api/weekly-report-email/unsubscribe/',
                            {'token': weekly_report_email_token(self.user)})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.flags(self.user), (False, True, True))
        # A token for everything is not a token for one flag's route.
        r = self.client.get('/api/briefing-email/unsubscribe/',
                            {'token': all_email_token(self.user)})
        self.assertContains(r, 'invalid or has expired')
        self.assertEqual(self.flags(self.user), (False, True, True))
