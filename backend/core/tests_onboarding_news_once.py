"""
Onboarding crawls a new company's news once (core/claude_validator.py,
core/tasks.py).

Found 2026-11-23 from Canuc 457's onboarding of 2026-11-20: the news page was
read on both `interactive` slots, 27 s apart. `scrape_and_save_company_task`
queues the full news scrape after the save, then runs the verification at
once; the verification found no release on file (the first crawl had only
started) and queued a second.
"""

from types import SimpleNamespace
from unittest import mock

from django.test import TestCase

from core.models import Company


def _claude(text='{"status": "complete", "score": 95, "issues": []}'):
    client = mock.Mock()
    client.messages.create.return_value = SimpleNamespace(content=[SimpleNamespace(text=text)])
    return client


class VerificationNewsTriggerTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Canuc Resources Corporation', is_active=True,
                                              status='public')

    def _verify(self, **kwargs):
        from core import claude_validator
        with mock.patch.object(claude_validator, 'get_claude_client', return_value=_claude()), \
                mock.patch('core.tasks.scrape_company_news_task.delay') as delay:
            claude_validator.verify_onboarded_company(self.company.id, **kwargs)
        return delay

    def test_a_caller_that_queued_the_scrape_gets_no_second(self):
        self.assertFalse(self._verify(news_scrape_queued=True).called)

    def test_on_its_own_it_still_queues_one_for_a_company_without_news(self):
        self.assertEqual(self._verify().call_count, 1)
