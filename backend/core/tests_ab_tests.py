"""
The A/B tests' backend (core/ab_tests.py, 2026-12-11): the dates agree with
frontend/lib/experiments.ts, registration copies the arm cookies onto the
account, the readout's counts and arithmetic, and the published-answer list's
`question`, which the homepage test (home1) matches its dropdown against.
"""

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core import ab_tests
from core import socrates_publishing as publishing
from core.models import SocratesDialogue, SocratesTurn

User = get_user_model()
EXPERIMENTS_TS = Path(settings.BASE_DIR).parent / 'frontend' / 'lib' / 'experiments.ts'


@skipUnless(EXPERIMENTS_TS.exists(), 'frontend/lib/experiments.ts is not beside the backend')
class FrontendParityTests(SimpleTestCase):
    """The tests are defined in TypeScript; the readout and the account copy
    use TESTS. A test added, moved or capped on one side only fails here."""

    def parse(self):
        text = EXPERIMENTS_TS.read_text(encoding='utf-8')
        block = text.split('export const EXPERIMENTS', 1)[1].split('\n};', 1)[0]
        found = {}
        for m in re.finditer(r'\n  (\w+): \{(.*?)\n  \},', block, re.S):
            body = m.group(2)
            start = re.search(r'start: "(\d{4}-\d{2}-\d{2})"', body).group(1)
            end = re.search(r'end: "(\d{4}-\d{2}-\d{2})"', body).group(1)
            found[m.group(1)] = (date.fromisoformat(start), date.fromisoformat(end))
        return found

    def test_same_tests_and_dates(self):
        front = self.parse()
        self.assertEqual(set(front), {'prof1', 'guide1', 'home1'})
        back = {t.id: (t.start, t.end) for t in ab_tests.TESTS.values()}
        self.assertEqual(front, back)

    def test_same_cookie_prefix(self):
        self.assertIn(f'COOKIE_PREFIX = "{ab_tests.COOKIE_PREFIX}"', EXPERIMENTS_TS.read_text(encoding='utf-8'))


class ArmsFromCookiesTests(SimpleTestCase):
    def test_known_tests_and_arms_only(self):
        self.assertEqual(
            ab_tests.arms_from_cookies({
                'jmi_ab_prof1': 'b', 'jmi_ab_guide1': 'a', 'jmi_ab_home1': 'c',
                'jmi_ab_other': 'a', 'prof1': 'b', '_ga': 'GA1.1.1.1',
            }),
            {'prof1': 'b', 'guide1': 'a'},
        )

    def test_nothing(self):
        self.assertEqual(ab_tests.arms_from_cookies({}), {})


@patch('core.welcome_service.deliver_welcome')
class RegistrationCopiesArmsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.api = APIClient()

    def register(self, email='jane@example.com'):
        return self.api.post('/api/auth/register/', {
            'email': email, 'password': 'a long enough phrase',
            'full_name': 'Jane Doe', 'user_type': 'investor',
        }, format='json')

    def test_the_cookies_go_onto_the_account(self, _welcome):
        self.api.cookies['jmi_ab_prof1'] = 'b'
        self.api.cookies['jmi_ab_home1'] = 'a'
        self.api.cookies['jmi_ab_guide1'] = 'maybe'
        r = self.register()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(User.objects.get(email='jane@example.com').ab_arms, {'prof1': 'b', 'home1': 'a'})

    def test_no_cookie_no_arms(self, _welcome):
        r = self.register()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(User.objects.get(email='jane@example.com').ab_arms, {})


class ArithmeticTests(SimpleTestCase):
    def test_equal_arms_read_about_half(self):
        p = ab_tests.p_b_beats_a(10, 100, 10, 100)
        self.assertAlmostEqual(p, 0.5, delta=0.02)

    def test_a_large_swing_reads_as_one(self):
        self.assertGreater(ab_tests.p_b_beats_a(5, 200, 25, 200), 0.99)
        self.assertLess(ab_tests.p_b_beats_a(25, 200, 5, 200), 0.01)

    def test_seeded(self):
        self.assertEqual(ab_tests.p_b_beats_a(3, 40, 6, 40), ab_tests.p_b_beats_a(3, 40, 6, 40))

    def test_a_count_above_its_base_is_the_base(self):
        # A sign-up whose exposure GA4 never received.
        self.assertEqual(ab_tests.p_b_beats_a(5, 3, 1, 3, draws=2000),
                         ab_tests.p_b_beats_a(3, 3, 1, 3, draws=2000))

    def test_verdict(self):
        self.assertTrue(ab_tests.verdict(0.93).startswith('B ahead'))
        self.assertTrue(ab_tests.verdict(0.05).startswith('A ahead'))
        self.assertEqual(ab_tests.verdict(0.5), 'no decision')
        self.assertEqual(ab_tests.verdict(None), 'no data')

    def test_readout_figures(self):
        test = ab_tests.TESTS['prof1']
        ga4 = {'events': {
            'ab_exposure_prof1_a': {'users': 200, 'events': 260},
            'ab_exposure_prof1_b': {'users': 190, 'events': 240},
            'ab_goal_prof1_a': {'users': 20, 'events': 22},
            'ab_goal_prof1_b': {'users': 40, 'events': 41},
            'ab_exposure_home1_b': {'users': 9, 'events': 9},
        }, 'thresholded': True}
        r = ab_tests.readout(test, date(2027, 1, 8), ga4, {'a': 2, 'b': 3, 'none': 4})
        self.assertEqual(r['status'], 'running')
        # Read to Jan 7: Dec 21-24, 29-31 and Jan 4-7 (the TSX is shut Dec
        # 25, Dec 28 for Boxing Day, and Jan 1).
        self.assertEqual(r['trading_days'], 11)
        self.assertTrue(r['readable'])
        self.assertEqual(r['arms']['b']['goal_users'], 40)
        self.assertEqual(r['arms']['a']['signups'], 2)
        self.assertEqual(r['signups_no_arm'], 4)
        self.assertGreater(r['p_goal'], 0.99)
        self.assertTrue(r['thresholded'])
        text = '\n'.join(ab_tests.lines(r))
        self.assertIn('B: exposed 190', text)
        self.assertIn('subject to thresholding', text)

    def test_a_test_without_a_goal_event_reads_sign_ups_only(self):
        ga4 = {'events': {'ab_exposure_home1_a': {'users': 50, 'events': 60},
                          'ab_exposure_home1_b': {'users': 50, 'events': 55}}}
        r = ab_tests.readout(ab_tests.TESTS['home1'], date(2027, 1, 8), ga4, {'a': 1, 'b': 6})
        self.assertIsNone(r['p_goal'])
        self.assertGreater(r['p_signup'], 0.9)
        text = '\n'.join(ab_tests.lines(r))
        self.assertIn("sign-ups are this test's measure", text)
        self.assertNotIn('P(B > A), goal rate', text)

    def test_before_the_start_nothing_is_read(self):
        r = ab_tests.readout(ab_tests.TESTS['guide1'], date(2026, 12, 15), {'events': {}}, {})
        self.assertEqual(r['status'], 'not started')
        self.assertIn('nothing to read yet', '\n'.join(ab_tests.lines(r)))
        self.assertEqual(r['trading_days'], 0)
        self.assertIsNone(r['p_goal'])
        self.assertFalse(r['readable'])

    def test_the_window_stops_before_the_cap(self):
        test = ab_tests.TESTS['home1']
        first, last = ab_tests.window(test, date(2027, 3, 1))
        self.assertEqual((first, last), (date(2026, 12, 21), date(2027, 1, 31)))
        self.assertEqual(ab_tests.readout(test, date(2027, 3, 1), {'events': {}}, {})['status'], 'ended (cap)')


class SignupCountTests(TestCase):
    def joined(self, username, day, arms=None, **fields):
        u = User.objects.create_user(username=username, email=f'{username}@x.test', password='x' * 16, **fields)
        when = timezone.make_aware(datetime.combine(day, time(12)), timezone.get_current_timezone())
        User.objects.filter(pk=u.pk).update(date_joined=when, ab_arms=arms or {})

    def test_readers_from_the_start_by_arm(self):
        self.joined('r1', date(2026, 12, 21), {'prof1': 'b'})
        self.joined('r2', date(2026, 12, 22), {'prof1': 'a', 'home1': 'b'})
        self.joined('r3', date(2026, 12, 23), {'home1': 'a'})
        self.joined('early', date(2026, 12, 20), {'prof1': 'b'})
        self.joined('staff', date(2026, 12, 22), {'prof1': 'b'}, is_staff=True)
        self.joined('gone', date(2026, 12, 22), {'prof1': 'b'}, is_active=False)
        counts = ab_tests.signups(ab_tests.TESTS['prof1'], date(2027, 1, 8))
        self.assertEqual(counts, {'a': 1, 'b': 1, 'none': 1})


class PublicQuestionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_superuser(username='ed', email='ed@x.test', password='x' * 16)
        self.anon = APIClient()

    def publish(self, question, **turn_fields):
        d = SocratesDialogue.objects.create(user=self.owner, title='A heading the editor typed')
        t = SocratesTurn.objects.create(dialogue=d, role='user', content=question, **turn_fields)
        SocratesTurn.objects.create(dialogue=d, role='assistant', content='An answer.')
        past = timezone.now() - timedelta(minutes=5)
        SocratesTurn.objects.filter(dialogue=d).update(created_at=past)
        SocratesTurn.objects.filter(pk=t.pk).update(created_at=past - timedelta(seconds=1))
        d.is_public = True
        d.public_slug = f'answer-{d.pk}'
        d.published_at = timezone.now()
        d.save()
        publishing.clear_public_cache()
        return d

    def question(self):
        return self.anon.get('/api/socrates/public/').json()['results'][0]['question']

    def test_the_first_question_as_asked(self):
        self.publish('Which companies had the most net insider buying in the last 90 days?')
        self.assertEqual(self.question(), 'Which companies had the most net insider buying in the last 90 days?')

    def test_the_editors_corrected_wording(self):
        self.publish('Wich companies?', public_question='Which companies?')
        self.assertEqual(self.question(), 'Which companies?')

    def test_a_private_thesis_is_not_listed(self):
        d = self.publish("I'm looking at Acme Gold because the CEO bought shares", mode='thesis')
        self.assertEqual(self.question(), '')
        d.thesis_reasons_public = True
        d.save(update_fields=['thesis_reasons_public'])
        publishing.clear_public_cache()
        self.assertEqual(self.question(), "I'm looking at Acme Gold because the CEO bought shares")
