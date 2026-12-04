"""jmi.rocks, the short address (2026-12-04): the weekly X post links through it,
and the email footers name it. No database, no network."""

from datetime import date

from django.test import SimpleTestCase


class WeeklyPostLinkTests(SimpleTestCase):
    def test_the_weekly_post_links_through_jmi_rocks(self):
        from core.social.weekly_post import compose_weekly_post
        text = compose_weekly_post(date(2026, 11, 27), {'financings': {'count': 13, 'total_amount_usd': 292100000}})
        self.assertTrue(text.endswith(
            ' Full report: https://jmi.rocks/reports/weekly/2026-11-27'
            '?utm_source=x&utm_medium=social&utm_campaign=weekly_report'), text)
        self.assertNotIn('juniorminingintelligence.com', text)

    def test_the_tag_does_not_count_against_the_post(self):
        """X counts any link as 23 characters: a post that fitted with the bare
        address keeps every clause with the tagged one."""
        from core.social.weekly_post import compose_weekly_post
        snapshot = {
            'financings': {'count': 13, 'total_amount_usd': 292100000,
                           'by_commodity': [{'commodity': 'Gold', 'amount_usd': 200000000, 'count': 9}]},
            'insider_activity': {'buyers': [{'ticker': 'NFG'}], 'buyer_count': 14},
            'metals': [{'metal': 'XAU', 'label': 'Gold', 'wow_change_pct': 1.2}],
        }
        text = compose_weekly_post(date(2026, 11, 27), snapshot)
        self.assertIn('insiders net buyers at 14 companies, NFG led', text)
        self.assertIn('spot gold +1.2% on the week', text)


class FooterTests(SimpleTestCase):
    def test_the_socrates_note_and_the_cap_reminder_name_it(self):
        import inspect

        from core import socrates_cap, socrates_emails
        for fn in (socrates_emails.note_html, socrates_emails.note_text,
                   socrates_cap.reminder_html, socrates_cap.reminder_text):
            self.assertIn('jmi.rocks', inspect.getsource(fn), fn.__name__)

    def test_the_outreach_footers_name_it(self):
        from core.management.commands import send_claim_outreach, send_directory_outreach, send_ir_outreach
        import inspect
        for mod in (send_claim_outreach, send_directory_outreach, send_ir_outreach):
            self.assertIn('Junior Mining Intelligence (jmi.rocks), {postal}', inspect.getsource(mod.render), mod.__name__)
