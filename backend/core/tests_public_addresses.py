"""
Addresses an outside SEO audit expected (2026-12-11), and what an answer
page links to.

* /api/companies/resolve/<ref>/: the one visible company a slug or a ticker
  names, so frontend/proxy.ts can send /companies/atx, /companies/ATX and
  /companies/atex-resources to /companies/<id>-<slug>.
* /api/socrates/public-slug/<ref>/: a published answer's current slug from
  its slug or any address ending in its id, so an outdated answer address
  redirects instead of 404ing.
* The public answer's `about_company` and `related` (the page's profile link
  and its "Related answers"), and new slugs that end at a whole word.
"""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import reader_questions
from core import socrates_publishing as publishing
from core.models import Company, SocratesDialogue, SocratesTurn

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'tests-public-addresses'}}


def company(name, ticker, **fields):
    base = {'exchange': 'tsx', 'is_active': True, 'status': 'public'}
    base.update(fields)
    return Company.objects.create(name=name, ticker_symbol=ticker, **base)


@override_settings(CACHES=LOCMEM)
class CompanyResolveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.atex = company('ATEX Resources', 'ATX')
        cls.twin_a = company('Twin Gold', 'TWN', exchange='tsxv')
        cls.twin_b = company('Twin Silver', 'TWN', exchange='cse')
        cls.quiet = company('Quiet Gold', 'QGD', is_active=False)
        cls.waiting = company('Waiting Gold', 'WGD', approval_status='pending_approval')

    def setUp(self):
        self.client = APIClient()

    def get(self, ref):
        return self.client.get(f'/api/companies/resolve/{ref}/')

    def test_a_slug_or_a_ticker_in_any_case_names_the_company(self):
        expected = {'id': self.atex.id, 'slug': self.atex.slug}
        self.assertTrue(self.atex.slug)
        for ref in (self.atex.slug, 'ATX', 'atx', 'Atx'):
            resp = self.get(ref)
            self.assertEqual(resp.status_code, 200, ref)
            self.assertEqual(resp.json(), expected, ref)

    def test_a_ticker_two_companies_hold_names_neither(self):
        self.assertEqual(self.get('twn').status_code, 404)

    def test_hidden_companies_are_not_named(self):
        for ref in ('QGD', 'WGD', self.quiet.slug, self.waiting.slug):
            self.assertEqual(self.get(ref).status_code, 404, ref)

    def test_an_unknown_or_malformed_ref_is_a_404(self):
        for ref in ('nothing-here', 'null', '-atx', 'a' * 101):
            self.assertEqual(self.get(ref).status_code, 404, ref)

    def test_the_detail_route_still_answers(self):
        resp = self.client.get(f'/api/companies/{self.atex.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['id'], self.atex.id)


class SlugBaseTests(SimpleTestCase):
    def test_a_long_heading_ends_at_a_whole_word(self):
        heading = ('How do these terms compare with Garibaldi Resources Corp\'s previous raises? '
                   'The round: private placement of units')
        base = publishing.slug_base(heading)
        self.assertLessEqual(len(base), publishing.SLUG_BASE_MAX)
        self.assertTrue(base.endswith('-the-round-private'), base)

    def test_a_short_heading_is_whole(self):
        self.assertEqual(publishing.slug_base('Can you tell me about NevGold?'),
                         'can-you-tell-me-about-nevgold')

    def test_a_first_word_longer_than_the_limit_is_cut(self):
        self.assertEqual(publishing.slug_base('x' * 150), 'x' * 100)

    def test_a_cut_that_falls_on_a_hyphen_keeps_the_last_word(self):
        words = '-'.join(['abcd'] * 20)        # 99 characters
        self.assertEqual(publishing.slug_base(words + ' efgh'), words)


@override_settings(CACHES=LOCMEM)
class PublicAnswerAddressTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = get_user_model().objects.create_superuser(
            username='ed', email='ed@x.test', password='x' * 16)
        self.acme = company('Acme Gold Corp.', 'ACG')
        self.zeta = company('Zeta Copper Ltd.', 'ZCU')
        self.anon = APIClient()

    def publish(self, question, slug=None, **fields):
        d = SocratesDialogue.objects.create(user=self.owner, title=question, **fields)
        SocratesTurn.objects.create(dialogue=d, role='user', content=question)
        SocratesTurn.objects.create(dialogue=d, role='assistant', content='Hole AG-1 returned 10 m at 2 g/t gold.')
        d.is_public = True
        d.public_slug = slug or f'answer-{d.pk}'
        d.published_at = timezone.now()
        d.save()
        publishing.clear_public_cache()
        cache.delete('socrates:related_index')
        return d

    def slug_of(self, ref):
        return self.anon.get(f'/api/socrates/public-slug/{ref}/')

    def test_the_current_slug_from_itself_or_any_address_ending_in_its_id(self):
        d = self.publish('What did Acme Gold report?')
        d.public_slug = f'what-did-acme-gold-report-{d.pk}'
        d.save(update_fields=['public_slug'])
        for ref in (d.public_slug, f'what-did-acme-{d.pk}', f'old-words-{d.pk}', str(d.pk)):
            resp = self.slug_of(ref)
            self.assertEqual(resp.status_code, 200, ref)
            self.assertEqual(resp.json(), {'slug': d.public_slug}, ref)

    def test_an_answer_taken_down_or_unknown_is_a_404(self):
        d = self.publish('What did Acme Gold report?')
        d.is_public = False
        d.save(update_fields=['is_public'])
        for ref in (d.public_slug, f'x-{d.pk}', 'x-999999', 'not a slug', 'no-id-at-all'):
            self.assertEqual(self.slug_of(ref).status_code, 404, ref)

    def test_detail_names_the_company_the_answer_is_about(self):
        d = self.publish('What did Acme Gold just report from the drill bit?')
        body = self.anon.get(f'/api/socrates/public/{d.public_slug}/').json()
        self.assertIsNone(body['company'])
        self.assertEqual(body['about_company']['id'], self.acme.id)
        self.assertEqual(body['about_company']['slug'], self.acme.slug)

    def test_no_profile_link_for_two_companies_or_a_hidden_one(self):
        both = self.publish('Compare Acme Gold with Zeta Copper')
        self.assertIsNone(self.anon.get(f'/api/socrates/public/{both.public_slug}/').json()['about_company'])
        scoped = self.publish('How is it doing?', company=self.zeta)
        Company.objects.filter(id=self.zeta.id).update(is_active=False)
        self.assertIsNone(self.anon.get(f'/api/socrates/public/{scoped.public_slug}/').json()['about_company'])

    def test_related_lists_the_same_company_first_then_the_subject(self):
        me = self.publish('Acme Gold is raising money. On what terms, and were insiders buying?', slug='me')
        same = self.publish('What did Acme Gold just report from the drill bit?', slug='same')
        topic = self.publish('Zeta Copper is raising money. On what terms, and were insiders buying?', slug='topic')
        self.publish('Which uranium juniors have a feasibility study?', slug='other')
        body = self.anon.get(f'/api/socrates/public/{me.public_slug}/').json()
        self.assertEqual([r['slug'] for r in body['related']], [same.public_slug, topic.public_slug])
        self.assertTrue(all(set(r) == {'slug', 'title', 'asked_at'} for r in body['related']))

    def test_related_leaves_out_the_page_itself_and_stops_at_the_limit(self):
        me = self.publish('What did Acme Gold report this week?', slug='me')
        for i in range(4):
            self.publish(f'Acme Gold question number {i}?', slug=f'a{i}')
        rows = reader_questions.answers_related_to(me.public_slug, limit=3)
        self.assertEqual(len(rows), 3)
        self.assertNotIn(me.public_slug, [r['slug'] for r in rows])
        self.assertEqual(reader_questions.answers_related_to('not-published'), [])
