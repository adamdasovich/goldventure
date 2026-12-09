"""Jev's reading of a Socrates answer (2026-12-08): queued after the save,
stored on the turn, and `negative` taken from its outcome. Jev is mocked."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from core.models import SocratesDialogue, SocratesTurn
from core.socrates_quality import negative_from

NOTHING = "I don't have any filings for AMEX Gold on the platform."


class NegativeRuleTests(SimpleTestCase):
    def test_the_outcome_decides_at_its_gate(self):
        self.assertTrue(negative_from({'outcome': 'nothing', 'confidence': 0.9}, 'A long answer.'))
        self.assertFalse(negative_from({'outcome': 'answered', 'confidence': 0.9}, 'No news releases were found '
                                                                                  'this week; the record shows...'))
        # Below the gate, and without labels, the phrase regex reads it.
        self.assertTrue(negative_from({'outcome': 'answered', 'confidence': 0.4}, 'No news releases were found.'))
        self.assertTrue(negative_from(None, 'No news releases were found.'))


class LabelTaskTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='r1', email='r1@example.com', password='x' * 12)
        self.d = SocratesDialogue.objects.create(user=user, title='q')
        SocratesTurn.objects.create(dialogue=self.d, role='user', content='Do a full dossier on AMEX Gold')
        self.a = SocratesTurn.objects.create(dialogue=self.d, role='assistant', content=NOTHING, negative=False)

    def test_labels_are_stored_and_negative_follows(self):
        from core.tasks_socrates import label_socrates_turn_task
        labels = {'outcome': 'nothing', 'confidence': 0.93, 'stock_view': 0.02, 'disputes': 0.01}
        with patch('core.socrates_quality.jev_answer_labels', return_value=labels) as ask:
            self.assertEqual(label_socrates_turn_task(self.a.id), 'nothing')
            self.assertEqual(label_socrates_turn_task(self.a.id), 'skipped')
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(ask.call_args.args[0], 'Do a full dossier on AMEX Gold')
        self.a.refresh_from_db()
        self.assertEqual((self.a.jev_labels, self.a.negative), (labels, True))

    def test_no_answer_leaves_the_turn(self):
        from core.tasks_socrates import label_socrates_turn_task
        with patch('core.socrates_quality.jev_answer_labels', return_value=None):
            self.assertEqual(label_socrates_turn_task(self.a.id), 'no answer')
        self.a.refresh_from_db()
        self.assertIsNone(self.a.jev_labels)

    def test_a_save_queues_the_labels_after_the_commit(self):
        from core.views.socrates import persist_turns
        user = self.d.user
        with patch('core.tasks_socrates.label_socrates_turn_task.apply_async') as queue, \
                self.captureOnCommitCallbacks(execute=True):
            persist_turns(user, {'save': True}, None, 'What did Bluff raise?', 'Bluff raised C$5M.')
        turn = SocratesTurn.objects.filter(role='assistant', content='Bluff raised C$5M.').get()
        self.assertEqual(queue.call_args.kwargs['args'], [turn.id])
