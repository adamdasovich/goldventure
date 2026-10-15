"""
Who may write a company (2026-10-15): the company endpoint accepted writes
from any authenticated account until the share-count review noticed; now
reads are open and writes are staff-only. The share-count provenance
fields are read-only to every client, and an edit of the count in the
Django admin is stamped as a hand correction.
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Company

User = get_user_model()


class CompanyWritePermissionTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Q-Gold', ticker_symbol='QGR', exchange='tsxv',
                                              status='public', shares_outstanding=193_805_890,
                                              shares_outstanding_source='tmx',
                                              shares_outstanding_as_of=date(2026, 10, 14))
        self.investor = User.objects.create_user(username='inv', email='inv@example.com', password='x' * 12)
        self.staff = User.objects.create_user(username='staff', email='staff@example.com', password='x' * 12,
                                              is_staff=True)
        self.url = f'/api/companies/{self.company.id}/'

    def test_anyone_can_read(self):
        resp = APIClient().get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['shares_outstanding_source'], 'tmx')

    def test_a_registered_account_cannot_edit_or_delete(self):
        client = APIClient()
        client.force_authenticate(self.investor)
        self.assertEqual(client.patch(self.url, {'name': 'Owned'}, format='json').status_code, 403)
        self.assertEqual(client.delete(self.url).status_code, 403)
        self.company.refresh_from_db()
        self.assertEqual(self.company.name, 'Q-Gold')

    def test_a_registered_account_can_still_submit_a_company(self):
        # The "Submit a company" page: the row waits for a superuser's approval.
        client = APIClient()
        client.force_authenticate(self.investor)
        submission = {
            'name': 'Submitted Gold Corp', 'status': 'public', 'website_url': 'https://submittedgold.example.com/',
            'company_size': '1-10', 'industry': 'Mining', 'location': 'Vancouver, BC',
            'contact_email': 'ir@submittedgold.example.com',
            'brief_description': 'A gold explorer with two early-stage projects in the Golden Triangle '
                                 'of British Columbia, submitted through the public form for review.',
        }
        resp = client.post('/api/companies/', submission, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(Company.objects.get(name='Submitted Gold Corp').approval_status, 'pending_approval')
        self.assertEqual(APIClient().post('/api/companies/', {'name': 'Anon'}, format='json').status_code, 401)

    def test_staff_can_write_but_not_the_provenance(self):
        client = APIClient()
        client.force_authenticate(self.staff)
        resp = client.patch(self.url, {'shares_outstanding': 1, 'shares_outstanding_source': 'admin',
                                       'shares_outstanding_as_of': '2026-10-15'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.company.refresh_from_db()
        self.assertEqual(self.company.shares_outstanding, 1)
        self.assertEqual((self.company.shares_outstanding_source, self.company.shares_outstanding_as_of),
                         ('tmx', date(2026, 10, 14)))


class AdminEditStampsProvenanceTests(TestCase):
    def test_a_count_edited_in_the_admin_is_a_hand_correction(self):
        from unittest.mock import patch
        from core.admin import CompanyAdmin
        from django.contrib.admin.sites import AdminSite

        company = Company.objects.create(name='Strike Point Gold', ticker_symbol='SKP', exchange='tsxv',
                                         status='public', shares_outstanding=7_239_241,
                                         shares_outstanding_source='tmx', shares_outstanding_as_of=date(2026, 10, 14))

        class Form:
            changed_data = ['shares_outstanding']

        company.shares_outstanding = 102_239_241
        with patch('core.trading_calendar.today_et', return_value=date(2026, 10, 15)):
            CompanyAdmin(Company, AdminSite()).save_model(None, company, Form(), change=True)
        company.refresh_from_db()
        self.assertEqual((company.shares_outstanding, company.shares_outstanding_source,
                          company.shares_outstanding_as_of), (102_239_241, 'admin', date(2026, 10, 15)))

        # Another field edited: the provenance is untouched.
        class Other:
            changed_data = ['website']

        company.website = 'https://strikepointgold.com/'
        CompanyAdmin(Company, AdminSite()).save_model(None, company, Other(), change=True)
        company.refresh_from_db()
        self.assertEqual(company.shares_outstanding_source, 'admin')
