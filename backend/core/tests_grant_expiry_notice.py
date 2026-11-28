"""
The trial-end email states the free plan's Socrates cap as it is.

Until 2026-11-27 its template said "AI chat drops to 5 messages a day",
typed, two months after the cap became 3 (item 11 of the Ask Socrates
engagement plan). The email is skipped while the beta is on, so it would have
been wrong on the day the beta ends. The number now comes from
CHAT_LIMITS['explorer'].
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from core.email_service import EmailService
from core.entitlements import CHAT_LIMITS


def _send(first_name='Jane', **kw):
    user = SimpleNamespace(id=1, email='reader@example.com', first_name=first_name)
    subscription = SimpleNamespace(
        trial_end=timezone.now() + timedelta(days=3),
        current_period_end=None,
        get_tier_display=lambda: 'Prospector',
    )
    with mock.patch.object(EmailService, 'is_configured', return_value=True), \
            mock.patch.object(EmailService, '_send_html', return_value=True) as sent:
        ok = EmailService.send_grant_expiry_notice(user, subscription, 3, **kw)
    return ok, sent


class GrantExpiryCapTests(SimpleTestCase):
    def test_states_the_free_cap_from_chat_limits(self):
        ok, sent = _send()
        self.assertTrue(ok)
        _to, _subject, html, text, _label = sent.call_args.args
        line = f"Ask Socrates drops to {CHAT_LIMITS['explorer']} questions a day"
        self.assertIn(line, html)
        self.assertIn(line, text)
        self.assertNotIn('5 messages', html)

    def test_follows_the_limit_when_it_changes(self):
        with mock.patch.dict(CHAT_LIMITS, {'explorer': 4}):
            _ok, sent = _send()
        self.assertIn('Ask Socrates drops to 4 questions a day', sent.call_args.args[2])

    def test_plain_text_part_prints_characters_not_entities(self):
        # "&bull; Ask Socrates drops to ..." until 2026-11-28: strip_tags
        # does not unescape. The apostrophe is autoescape's &#x27;.
        _ok, sent = _send(first_name="O'Neil")
        _to, _subject, html, text, _label = sent.call_args.args
        self.assertIn('&bull;', html)
        self.assertNotRegex(text, r'&(?:[a-z]+|#\d+|#x[0-9a-f]+);')
        self.assertIn('•', text)
        self.assertIn("O'Neil, your early access is ending", text)
