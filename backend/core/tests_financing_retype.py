"""Jev's financing type asked again with the release text after the flag's
read (2026-12-11, part 5; core.tasks_financing.retype_with_text). Jev is
always mocked."""
from datetime import date
from unittest.mock import patch

from core import tasks_financing
from core.financing_decisions import FinancingAssessment
from core.models import NewsRelease, NewsReleaseFlag
from core.tests_financing_lifecycle import LifecycleBase

ASSESS = 'core.financing_decisions.assess'


def reading(kind):
    return FinancingAssessment(probability=0.99, financing_type=kind, type_confidence=1.0, model='jev-test',
                               input_tokens=100, stage='update')


class RetypeWithTextTests(LifecycleBase):
    def make(self, text, kind='private_placement'):
        release = NewsRelease.objects.create(
            company=self.company, title="Selkirk Copper Closes US$30 Million Financing with Queen's Road Capital",
            release_type='financing', release_date=date(2026, 9, 20), url='https://example.com/selkirk',
            full_text=text)
        return NewsReleaseFlag.objects.create(news_release=release, detected_keywords=['financing'],
                                              jev_financing_type=kind)

    def test_the_text_reading_replaces_the_headlines(self):
        flag = self.make('The Company has closed its US$30 million unsecured convertible debentures ...')
        with patch(ASSESS, return_value=reading('debt')) as ask:
            self.assertEqual(tasks_financing.retype_with_text(flag.id), 'debt')
        self.assertIn('convertible debentures', ask.call_args[0][1])
        flag.refresh_from_db()
        self.assertEqual(flag.jev_financing_type, 'debt')

    def test_nothing_without_a_text_an_answer_or_a_change(self):
        flag = self.make('')
        with patch(ASSESS) as ask:
            self.assertEqual(tasks_financing.retype_with_text(flag.id), '')
        self.assertEqual(ask.call_count, 0)
        flag = self.make('The Company closed a private placement of units ...')
        for answer in (None, reading('private_placement')):
            with patch(ASSESS, return_value=answer):
                self.assertEqual(tasks_financing.retype_with_text(flag.id), '')
        with patch(ASSESS, side_effect=RuntimeError('down')):
            self.assertEqual(tasks_financing.retype_with_text(flag.id), '')
        flag.refresh_from_db()
        self.assertEqual(flag.jev_financing_type, 'private_placement')

    def test_the_read_asks_it_only_from_a_text(self):
        flag = self.make('The Company has closed its convertible debentures ...')
        with patch('core.financing_extraction.extract_for_flag', return_value=({'source': 'text'}, False)), \
                patch.object(tasks_financing, 'retype_with_text') as retype:
            tasks_financing.extract_financing_terms_task.run(flag.id, refresh=True, allow_browser=False)
        retype.assert_called_once_with(flag.id)
        with patch('core.financing_extraction.extract_for_flag', return_value=({'source': 'summary'}, False)), \
                patch.object(tasks_financing, 'retype_with_text') as retype:
            tasks_financing.extract_financing_terms_task.run(flag.id, refresh=True, allow_browser=False)
        self.assertEqual(retype.call_count, 0)
