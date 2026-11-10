"""The directory's claim checks that need no database (core/service_claims.py)."""

from django.test import SimpleTestCase

from core.models.services import ServiceClaimRequest, ServiceProvider
from core.service_claims import FREE_MAIL, _hash


class ClaimDomainTests(SimpleTestCase):
    def claim(self, email, domain):
        return ServiceClaimRequest(work_email=email, provider=ServiceProvider(name='X', domain=domain))

    def test_domain_matches(self):
        self.assertTrue(self.claim('a@alsglobal.com', 'alsglobal.com').domain_matches)
        self.assertTrue(self.claim('a@ca.alsglobal.com', 'alsglobal.com').domain_matches)
        self.assertFalse(self.claim('a@notalsglobal.com', 'alsglobal.com').domain_matches)
        self.assertFalse(self.claim('a@alsglobal.com', '').domain_matches)
        self.assertEqual(self.claim('A@ALSGlobal.com', 'alsglobal.com').email_domain, 'alsglobal.com')
        self.assertTrue(self.claim('a@bmo.com', 'capitalmarkets.bmo.com').domain_matches)
        self.assertFalse(self.claim('a@mo.com', 'capitalmarkets.bmo.com').domain_matches)

    def test_token_hash_and_free_mail(self):
        self.assertEqual(len(_hash('x')), 64)
        self.assertNotEqual(_hash('x'), _hash('y'))
        self.assertIn('gmail.com', FREE_MAIL)
