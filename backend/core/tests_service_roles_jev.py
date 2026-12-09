"""Jev's reading of a service mention (2026-12-08): a new mention is asked
once at save time, and jev_service_roles settles the existing queue.
core.jev is never reached: jev_role_probability is mocked."""
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings

from core.models import Company, NewsRelease
from core.models.services import ServiceMention, ServiceProvider
from core.service_mentions import Found, jev_role_status, mention_window, save_found

JEV = {'ENABLED': True, 'SERVICE_ROLE_CONFIRM': 0.92, 'SERVICE_ROLE_REJECT': 0.1}
TEXT = ('Drill core was logged and split on site. Half-core samples were shipped to the laboratory. '
        'AGAT Laboratories prepared and analysed the samples in Val d\'Or, Quebec.')


@override_settings(TYPESAFE_API_KEY='k', JEV=JEV)
class SaveFoundTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Northern Bluff Resources Inc.', is_active=True, status='public')
        self.lab = ServiceProvider.objects.create(name='AGAT Laboratories')
        self.release = NewsRelease.objects.create(company=self.company, title='Bluff Drills 12 m of 4 g/t',
                                                  url='https://x.com/r1', release_date=date(2026, 11, 2),
                                                  full_text=TEXT)

    def _save(self, confidence, p, trusted=False):
        found = [Found(self.lab.id, 'AGAT Laboratories', 'assay_lab', 'AGAT Laboratories prepared the samples',
                       confidence)]
        with patch('core.service_mentions.jev_role_probability', return_value=p) as ask:
            save_found(found, company_id=self.company.id, mentioned_on=self.release.release_date,
                       news_release_id=self.release.id, trusted_ids={self.lab.id} if trusted else set(),
                       text=TEXT)
        return ask, ServiceMention.objects.get(news_release=self.release, provider=self.lab)

    def test_a_neighbour_mention_jev_is_sure_of_is_settled(self):
        _ask, m = self._save(0.6, 0.95)
        self.assertEqual((m.status, m.jev_role_p), ('confirmed', 0.95))
        m.delete()
        _ask, m = self._save(0.6, 0.04)
        self.assertEqual(m.status, 'rejected')
        m.delete()
        _ask, m = self._save(0.6, 0.5)
        self.assertEqual(m.status, 'pending')

    def test_a_trusted_firm_doubted_by_jev_waits_for_a_person(self):
        _ask, m = self._save(0.8, 0.03, trusted=True)
        self.assertEqual(m.status, 'pending')
        m.delete()
        _ask, m = self._save(0.8, 0.8, trusted=True)
        self.assertEqual(m.status, 'confirmed')

    def test_an_untrusted_sentence_mention_is_not_asked_and_a_known_row_never(self):
        ask, m = self._save(0.8, 0.5)
        self.assertEqual(ask.call_count, 0)
        self.assertEqual(m.status, 'pending')
        ask, _m = self._save(0.6, 0.95)
        self.assertEqual(ask.call_count, 0)     # the row exists already

    def test_the_question_names_the_former_names(self):
        """Visionary's Leamington MRE says P&E prepared it "for Callinex
        Mines": asked about Visionary alone Jev read 0.09, about "Visionary
        ... (formerly Callinex Mines Inc.)" 0.96 (2026-12-08 replay)."""
        Company.objects.filter(id=self.company.id).update(former_names='Bluffco Gold Corp.')
        ask, _m = self._save(0.6, 0.95)
        self.assertEqual(ask.call_args[0][0], 'Northern Bluff Resources Inc. (formerly Bluffco Gold Corp.)')

    def test_window_and_rule(self):
        self.assertIn('Half-core samples', mention_window(TEXT, 'AGAT Laboratories prepared'))
        self.assertEqual(mention_window('', 'only the evidence'), 'only the evidence')
        self.assertEqual(jev_role_status(0.95, 0.8, trusted=False), '')


@override_settings(TYPESAFE_API_KEY='k', JEV=JEV)
class CommandTests(TestCase):
    def setUp(self):
        company = Company.objects.create(name='Northern Bluff Resources Inc.', is_active=True, status='public')
        lab = ServiceProvider.objects.create(name='AGAT Laboratories')
        rel = NewsRelease.objects.create(company=company, title='t', url='https://x.com/r2',
                                         release_date=date(2026, 11, 2), full_text=TEXT)
        mk = lambda role, conf, status: ServiceMention.objects.create(  # noqa: E731
            provider=lab, company=company, news_release=rel, role=role, evidence='AGAT Laboratories',
            mentioned_on=rel.release_date, confidence=conf, status=status)
        self.sure = mk('assay_lab', 0.6, 'pending')
        self.no = mk('driller', 0.6, 'pending')
        self.public = mk('consultant', 0.8, 'confirmed')

    def test_dry_run_then_apply(self):
        answers = {'assay_lab': 0.97, 'driller': 0.02, 'consultant': 0.03}
        out = StringIO()
        with patch('core.management.commands.jev_service_roles.jev_role_probability',
                   side_effect=lambda c, f, role, t: answers[role]) as ask, \
                patch('core.management.commands.jev_service_roles.default_backup_dir',
                      return_value=Path(mkdtemp())):
            call_command('jev_service_roles', stdout=out)
            self.assertEqual(ask.call_count, 0)
            call_command('jev_service_roles', apply=True, threads=1, stdout=out)
            call_command('jev_service_roles', confirmed=True, apply=True, threads=1, stdout=out)
        for m in (self.sure, self.no, self.public):
            m.refresh_from_db()
        self.assertEqual((self.sure.status, self.no.status, self.public.status), ('confirmed', 'rejected', 'confirmed'))
        self.assertEqual(self.public.jev_role_p, 0.03)
        self.assertIn(f'#{self.public.id}', out.getvalue())
