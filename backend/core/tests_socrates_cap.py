"""The reader at the daily cap (core/socrates_cap.py, item 10 of the
engagement plan): the count a surface asks for when it opens, the count on
the refusal, the reminder a reader asks for, and the cap screen's one tap
for "Ask this every Saturday".
"""
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import socrates_cap
from core.email_service import EmailService
from core.models import Company, SocratesDialogue, SocratesReminder, SocratesTurn, UserAIUsage
from core.views import ai_chat

User = get_user_model()
TORONTO = ZoneInfo('America/Toronto')


def at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=TORONTO)


def cap(user, used=3):
    """`user` with `used` of today's three questions spent."""
    usage = ai_chat.get_or_create_ai_usage(user)
    UserAIUsage.objects.filter(pk=usage.pk).update(
        messages_today=used, last_reset_date=timezone.localdate())
    return usage


class ResetsAtTests(SimpleTestCase):
    def test_it_is_the_coming_toronto_midnight(self):
        self.assertEqual(socrates_cap.resets_at(at(2026, 11, 27, 23, 50)), at(2026, 11, 28, 0, 0))
        # The reader who capped at 00:37 and was told "after midnight": the
        # reset was 23 hours away, not behind them.
        self.assertEqual(socrates_cap.resets_at(at(2026, 11, 26, 0, 37)), at(2026, 11, 27, 0, 0))

    def test_an_instant_given_in_another_zone_is_read_in_toronto(self):
        utc = datetime(2026, 11, 28, 3, 0, tzinfo=ZoneInfo('UTC'))   # 22:00 on the 27th in Toronto
        self.assertEqual(socrates_cap.resets_at(utc), at(2026, 11, 28, 0, 0))

    def test_the_iso_form_carries_the_offset(self):
        self.assertTrue(socrates_cap.resets_at(at(2026, 11, 27, 12, 0)).isoformat().endswith('-05:00'))
        self.assertTrue(socrates_cap.resets_at(at(2026, 7, 1, 12, 0)).isoformat().endswith('-04:00'))

    def test_the_night_the_clocks_change(self):
        # 2026-03-08 has 23 hours in Toronto; its midnight is still its start.
        self.assertEqual(socrates_cap.resets_at(at(2026, 3, 7, 23, 0)), at(2026, 3, 8, 0, 0))
        self.assertEqual(socrates_cap.resets_at(at(2026, 3, 8, 12, 0)), at(2026, 3, 9, 0, 0))


class CleanQuestionTests(SimpleTestCase):
    def test_one_line_and_cut(self):
        self.assertEqual(socrates_cap.clean_question('  Who led\n\tthe round?\x00 '), 'Who led the round?')
        self.assertEqual(len(socrates_cap.clean_question('x' * 900)), socrates_cap.QUESTION_MAX)
        self.assertEqual(socrates_cap.clean_question(None), '')
        self.assertEqual(socrates_cap.clean_question(42), '')


@override_settings(BETA_FREE_ACCESS=True)
class UsageEndpointTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_it_needs_a_session(self):
        self.assertIn(APIClient().get('/api/socrates/usage/').status_code, (401, 403))

    def test_a_fresh_account(self):
        r = self.client.get('/api/socrates/usage/')
        self.assertEqual(r.status_code, 200)
        u = r.data['usage_remaining']
        self.assertEqual((u['messages_today'], u['message_limit']), (0, 3))
        resets = datetime.fromisoformat(u['resets_at'])
        self.assertGreater(resets, timezone.now())
        self.assertLessEqual(resets - timezone.now(), timedelta(hours=25))
        # The same moment as seconds from the server's now, which is what
        # the page counts down by (a reader's own clock may be wrong).
        self.assertGreater(u['resets_in'], 0)
        self.assertLessEqual(u['resets_in'], 25 * 3600)
        self.assertLess(abs((resets - timezone.now()).total_seconds() - u['resets_in']), 5)
        self.assertIsNone(r.data['reminder'])
        # On for a new account since 2026-12-08 (migration 0174).
        self.assertTrue(r.data['saturday_email'])

    def test_the_count_as_it_stands_without_an_answer(self):
        cap(self.user, 3)
        u = self.client.get('/api/socrates/usage/').data['usage_remaining']
        self.assertEqual((u['messages_today'], u['message_limit']), (3, 3))

    def test_yesterdays_count_is_not_todays(self):
        usage = cap(self.user, 3)
        UserAIUsage.objects.filter(pk=usage.pk).update(
            last_reset_date=timezone.localdate() - timedelta(days=1))
        u = self.client.get('/api/socrates/usage/').data['usage_remaining']
        self.assertEqual(u['messages_today'], 0)

    def test_the_saturday_email_and_a_pending_reminder_show(self):
        User.objects.filter(pk=self.user.pk).update(email_briefing_enabled=True)
        self.user.refresh_from_db()
        self.client.force_authenticate(self.user)
        cap(self.user, 3)
        self.client.post('/api/socrates/reminder/', {'question': 'Who led it?'}, format='json')
        r = self.client.get('/api/socrates/usage/')
        self.assertTrue(r.data['saturday_email'])
        self.assertEqual(r.data['reminder']['due_date'],
                         (timezone.localdate() + timedelta(days=1)).isoformat())
        self.assertEqual(r.data['reminder']['question'], 'Who led it?')

    def test_a_superuser_has_no_cap(self):
        admin = User.objects.create_user(username='admin', email='a@x.test', password='x' * 16,
                                         is_superuser=True)
        c = APIClient()
        c.force_authenticate(admin)
        usage = ai_chat.get_or_create_ai_usage(admin)
        UserAIUsage.objects.filter(pk=usage.pk).update(daily_message_limit=0)
        self.assertEqual(c.get('/api/socrates/usage/').data['usage_remaining']['message_limit'], 0)


@override_settings(BETA_FREE_ACCESS=True)
class RefusalTests(TestCase):
    def test_the_fourth_question_is_refused_with_the_count(self):
        user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        cap(user, 3)
        c = APIClient()
        c.force_authenticate(user)
        for url in ('/api/claude/chat/stream/', '/api/claude/chat/'):
            r = c.post(url, {'message': 'And who was the lead agent on it?'}, format='json')
            self.assertEqual(r.status_code, 429, url)
            self.assertTrue(r.data['limit_reached'])
            u = r.data['usage_remaining']
            self.assertEqual((u['messages_today'], u['message_limit']), (3, 3))
            self.assertIn('resets_at', u)
            self.assertGreater(u['resets_in'], 0)
        # A refusal takes nothing.
        self.assertEqual(UserAIUsage.objects.get(user=user).messages_today, 3)


@override_settings(BETA_FREE_ACCESS=True)
class ReminderRequestTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        self.other = User.objects.create_user(username='other', email='other@x.test', password='x' * 16)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.company = Company.objects.create(name='Acme Gold Corp')
        self.tomorrow = timezone.localdate() + timedelta(days=1)

    def post(self, **body):
        return self.client.post('/api/socrates/reminder/', body, format='json')

    def test_only_at_the_cap(self):
        cap(self.user, 2)
        r = self.post(question='Who led it?')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(SocratesReminder.objects.count(), 0)

    def test_it_is_for_tomorrow_with_the_kept_question(self):
        cap(self.user, 3)
        mine = SocratesDialogue.objects.create(user=self.user, company=self.company, title='Placements')
        r = self.post(question='  Who led\nthe round? ', dialogue_id=mine.pk)
        self.assertEqual(r.status_code, 201)
        row = SocratesReminder.objects.get()
        self.assertEqual((row.user_id, row.due_date, row.question), (self.user.pk, self.tomorrow, 'Who led the round?'))
        self.assertEqual((row.dialogue_id, row.company_id), (mine.pk, self.company.pk))
        self.assertEqual(r.data['reminder']['due_date'], self.tomorrow.isoformat())
        send_at = datetime.fromisoformat(r.data['reminder']['send_at']).astimezone(TORONTO)
        self.assertEqual((send_at.date(), send_at.hour, send_at.minute), (self.tomorrow, 7, 30))

    def test_another_readers_dialogue_is_not_attached(self):
        cap(self.user, 3)
        theirs = SocratesDialogue.objects.create(user=self.other, title='Not mine')
        self.post(question='Who led it?', dialogue_id=theirs.pk, company_id=self.company.pk)
        row = SocratesReminder.objects.get()
        self.assertIsNone(row.dialogue_id)
        self.assertEqual(row.company_id, self.company.pk)

    def test_asking_again_replaces_the_question(self):
        cap(self.user, 3)
        self.post(question='First')
        self.post(question='Second', dialogue_id='not a number', company_id='nor this')
        self.assertEqual(list(SocratesReminder.objects.values_list('question', flat=True)), ['Second'])

    def test_no_question_is_still_a_reminder(self):
        cap(self.user, 3)
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(SocratesReminder.objects.get().question, '')

    def test_it_can_be_taken_back(self):
        cap(self.user, 3)
        self.post(question='Who led it?')
        self.assertEqual(self.client.delete('/api/socrates/reminder/').status_code, 204)
        self.assertEqual(SocratesReminder.objects.count(), 0)
        self.assertIsNone(self.client.get('/api/socrates/usage/').data['reminder'])

    def test_unsubscribing_from_everything_takes_it_back(self):
        from core.views.dashboard import all_email_token

        cap(self.user, 3)
        self.post(question='Who led it?')
        sent = SocratesReminder.objects.create(
            user=self.user, due_date=timezone.localdate() - timedelta(days=3),
            question='An earlier one', outcome='sent', sent_at=timezone.now())
        theirs = SocratesReminder.objects.create(
            user=self.other, due_date=self.tomorrow, question='Not mine to cancel')
        r = APIClient().get(f'/api/email/unsubscribe/?token={all_email_token(self.user)}')
        self.assertEqual(r.status_code, 200)
        left = set(SocratesReminder.objects.values_list('pk', flat=True))
        self.assertEqual(left, {sent.pk, theirs.pk})
        # A bad token cancels nothing and is told so by the page.
        r = APIClient().get('/api/email/unsubscribe/?token=not-a-token')
        self.assertIn('invalid or has expired', r.content.decode())
        self.assertTrue(SocratesReminder.objects.filter(pk=theirs.pk).exists())

    def test_an_account_with_no_address_is_told(self):
        User.objects.filter(pk=self.user.pk).update(email='')
        self.user.refresh_from_db()
        self.client.force_authenticate(self.user)
        cap(self.user, 3)
        self.assertEqual(self.post(question='Who led it?').status_code, 400)

    def test_it_needs_a_session(self):
        self.assertIn(APIClient().post('/api/socrates/reminder/', {}, format='json').status_code, (401, 403))


@override_settings(BETA_FREE_ACCESS=True)
class ReminderRunTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='reader', email='reader@x.test',
                                             password='x' * 16, first_name='Jane')
        self.today = timezone.localdate()
        self.morning = timezone.now()
        self.dialogue = SocratesDialogue.objects.create(user=self.user, title='Placements')

    def row(self, due=None, question='Who was the lead agent on it?', user=None, **more):
        return SocratesReminder.objects.create(
            user=user or self.user, due_date=due or self.today, question=question,
            dialogue=more.pop('dialogue', self.dialogue), **more)

    def run_it(self, apply=True, postal='1 Test St', sent_ok=True):
        lines = []
        with mock.patch.object(EmailService, 'is_configured', return_value=True), \
                mock.patch.object(EmailService, '_send_html', return_value=sent_ok) as send, \
                mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': postal}):
            result = socrates_cap.run_cap_reminders(apply=apply, report=lines.append, now=self.morning)
        return result, send, lines

    def test_a_dry_run_sends_and_marks_nothing(self):
        r = self.row()
        result, send, lines = self.run_it(apply=False)
        self.assertEqual((result['due'], result['would_send'], result['sent']), (1, 1, 0))
        send.assert_not_called()
        r.refresh_from_db()
        self.assertEqual((r.outcome, r.sent_at), ('', None))
        self.assertNotIn('reader@x.test', ' '.join(lines))
        self.assertNotIn('lead agent', ' '.join(lines))

    def test_it_is_sent_once(self):
        r = self.row()
        result, send, _ = self.run_it()
        self.assertEqual(result['sent'], 1)
        r.refresh_from_db()
        self.assertEqual(r.outcome, 'sent')
        self.assertIsNotNone(r.sent_at)
        to, subject, html, text = send.call_args.args[:4]
        self.assertEqual(to, 'reader@x.test')
        self.assertEqual(subject, 'Your three questions for Socrates are back')
        self.assertIn('Hi Jane,', html)
        self.assertIn('&ldquo;Who was the lead agent on it?&rdquo;', html)
        self.assertIn(f'dialogue={self.dialogue.pk}', html)
        self.assertIn('q=Who+was+the+lead+agent+on+it%3F', html)
        self.assertIn('utm_campaign=cap_reminder', html)
        self.assertIn('Unsubscribe from all emails', html)
        self.assertIn('1 Test St', html)
        self.assertIn('Who was the lead agent on it?', text)
        self.assertIn('/api/email/unsubscribe/?token=', text)
        # A second run, or a redelivered task, finds nothing.
        result, send, _ = self.run_it()
        self.assertEqual((result['due'], result['sent']), (0, 0))
        send.assert_not_called()

    def test_tomorrows_are_left_for_tomorrow(self):
        r = self.row(due=self.today + timedelta(days=1))
        result, send, _ = self.run_it()
        self.assertEqual(result['due'], 0)
        send.assert_not_called()
        r.refresh_from_db()
        self.assertEqual(r.outcome, '')

    def test_a_reader_who_is_already_back_gets_nothing(self):
        r = self.row()
        usage = ai_chat.get_or_create_ai_usage(self.user)
        UserAIUsage.objects.filter(pk=usage.pk).update(messages_today=1, last_reset_date=self.today)
        result, send, _ = self.run_it()
        self.assertEqual((result['back'], result['sent']), (1, 0))
        send.assert_not_called()
        r.refresh_from_db()
        self.assertEqual(r.outcome, 'back')

    def test_yesterdays_three_do_not_count_as_being_back(self):
        self.row()
        usage = ai_chat.get_or_create_ai_usage(self.user)
        UserAIUsage.objects.filter(pk=usage.pk).update(
            messages_today=3, last_reset_date=self.today - timedelta(days=1))
        result, send, _ = self.run_it()
        self.assertEqual(result['sent'], 1)

    def test_a_row_found_a_day_late_goes_and_two_days_late_does_not(self):
        late = self.row(due=self.today - timedelta(days=1))
        other = User.objects.create_user(username='two', email='two@x.test', password='x' * 16)
        stale = self.row(due=self.today - timedelta(days=2), user=other, dialogue=None)
        result, send, _ = self.run_it()
        self.assertEqual((result['sent'], result['expired']), (1, 1))
        late.refresh_from_db()
        stale.refresh_from_db()
        self.assertEqual((late.outcome, stale.outcome), ('sent', 'expired'))
        self.assertIsNone(stale.sent_at)

    def test_no_postal_address_no_email(self):
        r = self.row()
        result, send, _ = self.run_it(postal='')
        self.assertEqual((result['sent'], result['failed']), (0, 1))
        send.assert_not_called()
        r.refresh_from_db()
        self.assertEqual((r.outcome, r.sent_at), ('failed', None))

    def test_a_failed_send_is_marked_and_not_tried_again(self):
        r = self.row()
        result, _, _ = self.run_it(sent_ok=False)
        self.assertEqual(result['failed'], 1)
        r.refresh_from_db()
        self.assertEqual((r.outcome, r.sent_at), ('failed', None))
        result, send, _ = self.run_it()
        self.assertEqual(result['due'], 0)
        send.assert_not_called()

    def test_a_closed_account_is_not_mailed(self):
        r = self.row()
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        result, send, _ = self.run_it()
        send.assert_not_called()
        r.refresh_from_db()
        self.assertEqual(r.outcome, 'failed')

    def test_the_question_is_escaped(self):
        self.row(question='<script>alert(1)</script> & "quoted"')
        _, send, _ = self.run_it()
        html = send.call_args.args[2]
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;quoted&quot;', html)

    def test_with_no_question_the_note_still_has_its_link(self):
        self.row(question='')
        _, send, _ = self.run_it()
        html, text = send.call_args.args[2:4]
        self.assertIn('Ask Socrates &rarr;', html)
        self.assertNotIn('kept for you', html)
        self.assertNotIn('q=', html.split('utm_source')[0].split('ask-socrates?')[-1])
        self.assertIn('Ask Socrates: https://juniorminingintelligence.com/ask-socrates?', text)

    def test_the_note_says_what_its_link_opens(self):
        self.row()
        other = User.objects.create_user(username='two', email='two@x.test', password='x' * 16)
        self.row(user=other, dialogue=None)
        _, send, _ = self.run_it()
        by_address = {c.args[0]: c.args[2] for c in send.call_args_list}
        self.assertIn('opens your conversation with the question in the box',
                      ' '.join(by_address['reader@x.test'].split()))
        self.assertIn('opens Ask Socrates with the question in the box',
                      ' '.join(by_address['two@x.test'].split()))

    def test_the_command_is_a_dry_run_unless_told_to_send(self):
        from io import StringIO

        from django.core.management import call_command

        r = self.row()
        out = StringIO()
        with mock.patch.object(EmailService, 'is_configured', return_value=True), \
                mock.patch.object(EmailService, '_send_html', return_value=True) as send, \
                mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': '1 Test St'}):
            call_command('send_cap_reminders', stdout=out)
            send.assert_not_called()
            r.refresh_from_db()
            self.assertEqual(r.outcome, '')
            self.assertIn('would_send=1', out.getvalue())
            self.assertNotIn('reader@x.test', out.getvalue())
            call_command('send_cap_reminders', '--send', stdout=out)
            self.assertEqual(send.call_count, 1)
        r.refresh_from_db()
        self.assertEqual(r.outcome, 'sent')

    def test_the_commands_preview_writes_a_sample_and_sends_nothing(self):
        import os
        import tempfile
        from io import StringIO

        from django.core.management import call_command

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(EmailService, '_send_html', return_value=True) as send:
            path = os.path.join(tmp, 'reminder.html')
            out = StringIO()
            call_command('send_cap_reminders', '--preview', path, stdout=out)
            send.assert_not_called()
            with open(path, encoding='utf-8') as f:
                html = f.read()
        self.assertIn('Hi Jane,', html)
        self.assertIn('Ask it &rarr;', html)
        self.assertIn('nothing was sent', out.getvalue())
        self.assertEqual(SocratesReminder.objects.count(), 0)

    def test_no_template_syntax_reaches_the_mail(self):
        self.row()
        _, send, _ = self.run_it()
        html, text = send.call_args.args[2:4]
        for body in (html, text):
            self.assertNotIn('{{', body)
            self.assertNotIn('{%', body)
            self.assertNotIn('None', body)


class ReminderUrlTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        self.company = Company.objects.create(name='Acme Gold Corp')

    def url(self, **fields):
        return socrates_cap.reminder_url(SocratesReminder(user=self.user, due_date=timezone.localdate(), **fields))

    def test_the_dialogue_is_the_place_and_the_company_only_without_one(self):
        d = SocratesDialogue.objects.create(user=self.user, company=self.company, title='t')
        both = self.url(dialogue=d, company=self.company, question='Who led it?')
        self.assertIn(f'dialogue={d.pk}', both)
        self.assertNotIn('company=', both)
        only_company = self.url(company=self.company, question='Who led it?')
        self.assertIn(f'company={self.company.pk}', only_company)
        self.assertIn('q=Who+led+it%3F', only_company)

    def test_nothing_kept(self):
        bare = self.url()
        self.assertTrue(bare.startswith('https://juniorminingintelligence.com/ask-socrates?utm_source=email'))
        self.assertNotIn('q=', bare)


@override_settings(BETA_FREE_ACCESS=True)
class SaturdayOneTapTests(TestCase):
    """The cap screen's "Ask this every Saturday": the re-ask and the
    Saturday email it is mailed in, switched on together."""

    def setUp(self):
        # The Saturday email is off here (on for a new account since
        # 2026-12-08): these tests are about what switches it on.
        self.user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16,
                                             email_briefing_enabled=False)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def dialogue(self, title='Placements'):
        d = SocratesDialogue.objects.create(user=self.user, title=title)
        SocratesTurn.objects.create(dialogue=d, role='user', content='Which juniors closed a placement?')
        SocratesTurn.objects.create(dialogue=d, role='assistant', content='Three did.')
        return d

    def patch(self, d, **body):
        return self.client.patch(f'/api/socrates/dialogues/{d.pk}/', body, format='json')

    def email_on(self):
        return User.objects.get(pk=self.user.pk).email_briefing_enabled

    def test_one_tap_switches_both_on(self):
        d = self.dialogue()
        r = self.patch(d, recurring_weekly=True, saturday_email=True)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data['recurring_weekly'])
        self.assertTrue(r.data['saturday_email'])
        self.assertTrue(SocratesDialogue.objects.get(pk=d.pk).recurring_weekly)
        self.assertTrue(self.email_on())

    def test_the_menus_switch_alone_leaves_the_email_as_it_was(self):
        d = self.dialogue()
        r = self.patch(d, recurring_weekly=True)
        self.assertTrue(r.data['recurring_weekly'])
        self.assertFalse(r.data['saturday_email'])
        self.assertFalse(self.email_on())

    def test_the_email_flag_alone_does_nothing(self):
        d = self.dialogue()
        self.patch(d, saturday_email=True)
        self.assertFalse(self.email_on())
        self.patch(d, recurring_weekly=False, saturday_email=True)
        self.assertFalse(self.email_on())

    def test_a_refused_fourth_leaves_the_email_off(self):
        for i in range(3):
            self.patch(self.dialogue(f'd{i}'), recurring_weekly=True)
        r = self.patch(self.dialogue('fourth'), recurring_weekly=True, saturday_email=True)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.email_on())

    def test_switching_the_question_off_leaves_the_email_on(self):
        d = self.dialogue()
        self.patch(d, recurring_weekly=True, saturday_email=True)
        r = self.patch(d, recurring_weekly=False)
        self.assertFalse(r.data['recurring_weekly'])
        self.assertTrue(self.email_on())
