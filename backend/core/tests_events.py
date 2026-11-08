"""
Who may see a draft speaker event (2026-11-08): list and retrieve on
/api/events/ are open to anyone and 'draft' is the model's default status,
so any visitor could read any company's draft by id. Now a draft is
visible only to staff, its creator and accounts of its company.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Company, SpeakerEvent

User = get_user_model()


class DraftEventVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Draft Gold', ticker_symbol='DGC', exchange='tsxv',
                                             status='public')
        other = Company.objects.create(name='Other Gold', ticker_symbol='OGC', exchange='tsxv',
                                       status='public')
        cls.creator = User.objects.create_user(username='creator', email='creator@x.test',
                                               password='x' * 12, company=cls.company)
        cls.colleague = User.objects.create_user(username='colleague', email='colleague@x.test',
                                                 password='x' * 12, company=cls.company)
        cls.outsider = User.objects.create_user(username='outsider', email='outsider@x.test',
                                                password='x' * 12, company=other)
        cls.investor = User.objects.create_user(username='investor', email='investor@x.test',
                                                password='x' * 12)
        cls.staff = User.objects.create_user(username='staff', email='staff@x.test', password='x' * 12,
                                             is_staff=True)
        start = timezone.now() + timedelta(days=7)
        common = dict(company=cls.company, created_by=cls.creator, description='d', topic='t',
                      scheduled_start=start, scheduled_end=start + timedelta(hours=1), duration_minutes=60)
        cls.draft = SpeakerEvent.objects.create(title='Unannounced webinar', status='draft', **common)
        cls.scheduled = SpeakerEvent.objects.create(title='Announced webinar', status='scheduled', **common)

    def _client(self, user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    def _listed_ids(self, user=None, **params):
        resp = self._client(user).get('/api/events/', params)
        self.assertEqual(resp.status_code, 200)
        return {row['id'] for row in resp.data['results']}

    def test_hidden_from_visitors_and_other_accounts(self):
        for user in (None, self.investor, self.outsider):
            with self.subTest(user=getattr(user, 'username', 'anonymous')):
                self.assertEqual(self._client(user).get(f'/api/events/{self.draft.id}/').status_code, 404)
                self.assertEqual(self._listed_ids(user), {self.scheduled.id})
                self.assertEqual(self._listed_ids(user, status='draft'), set())
                self.assertEqual(self._client(user).get(f'/api/events/{self.scheduled.id}/').status_code, 200)

    def test_visible_to_creator_company_and_staff(self):
        for user in (self.creator, self.colleague, self.staff):
            with self.subTest(user=user.username):
                self.assertEqual(self._client(user).get(f'/api/events/{self.draft.id}/').status_code, 200)
                self.assertEqual(self._listed_ids(user), {self.draft.id, self.scheduled.id})

    def test_another_account_cannot_reach_a_draft_through_an_action(self):
        resp = self._client(self.outsider).post(f'/api/events/{self.draft.id}/start/')
        self.assertEqual(resp.status_code, 404)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, 'draft')
