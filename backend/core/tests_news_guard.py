"""core/news_guard.py: what a company's own website may put on file as its
release. The cases are the BULGOLD posts of 2026-11 (a compromised site) and
the real headlines a looser rule would have held."""

from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import news_guard as ng

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'news-guard'}}

BULGOLD_SITE = 'https://www.bulgold.com/'
# The twelve stored as BULGOLD releases, removed 2026-11-27.
SPAM = [
    ('LuckyBear приложение: обзор платёжных методов и вывод средств в России',
     'https://www.bulgold.com/luckybear-prilozhenie-obzor-platyozhnyh-metodov-i-vyvod-sredstv-v-rossii/'),
    ('Rezon официальный сайт – как быстро пройти верификацию аккаунта',
     'https://www.bulgold.com/rezon-oficialnyy-sayt-kak-bystro-proyti-verifikaciyu-akkaunta/'),
    ('Whales: Giants of the Ocean',
     'https://www.bulgold.com/test-post-c0de922b-f1ad-4792-8497-f3c558af1c0b-bc2844befa757e2b/'),
    ('Bicycles and the mechanics of movement', 'https://www.bulgold.com/bicycles-and-the-mechanics-of-movement/'),
    ('Guia BetBra Online: segurança completa e como proteger sua conta',
     'https://www.bulgold.com/guia-betbra-online-seguranca-completa-e-como-proteger-sua-conta/'),
    ('Afunbet métodos de depósito: guia completo, taxas, limites e passo a passo',
     'https://www.bulgold.com/afunbet-metodos-de-deposito-guia-completo-taxas-limites-e-passo-a-passo/'),
    ('O Mmabet é confiável para jogadores brasileiros: visão geral e opções',
     'https://www.bulgold.com/o-mmabet-e-confiavel-para-jogadores-brasileiros-visao-geral-e-opcoes/'),
    ('Donaldbet atendimento ao cliente: tudo o que você precisa saber',
     'https://www.bulgold.com/donaldbet-atendimento-ao-cliente-tudo-o-que-voce-precisa-saber/'),
    ('Hiperbet cassino avaliação: o que você precisa saber',
     'https://www.bulgold.com/hiperbet-cassino-avaliacao-o-que-voce-precisa-saber/'),
    ('F999 Bangladesh account verification guide',
     'https://www.bulgold.com/f999-bangladesh-account-verification-guide/'),
    ('Những sai lầm phổ biến khiến người chơi xổ số dễ thua lỗ cần tránh',
     'https://www.bulgold.com/nhung-sai-lam-pho-bien-khien-nguoi-choi-xo-so-de-thua-lo-can-tranh/'),
    ('Austin Vitality Pokies Online from the Strategy Enjoy 100 percent free Position',
     'https://www.bulgold.com/austin-vitality-pokies-online-from-the-strategy-enjoy-100-percent-free-position/'),
]


def bulgold_profile(releases=58):
    return ng.build_profile(
        'BULGOLD Inc.', ['St Charles Resources Inc.'], 'ZLTO', [BULGOLD_SITE, '', 'https://www.bulgold.com/en/investors'],
        [f'https://www.bulgold.com/news/bulgold-inc-release-{i}/' for i in range(releases)])


class PlaceTests(SimpleTestCase):
    def test_the_first_segment_is_the_place(self):
        self.assertEqual(ng.place('https://www.bulgold.com/news/bulgold-inc-to-present/'), 'news')
        self.assertEqual(ng.place('https://x.com/wp-content/uploads/2026/01/statements.pdf'), 'wp-content')
        self.assertEqual(ng.place('https://x.com/_resources/news/nr_20220502.pdf'), '_resources')

    def test_one_segment_or_none_is_the_root(self):
        self.assertEqual(ng.place('https://www.bulgold.com/whales-giants-of-the-ocean/'), '(root)')
        self.assertEqual(ng.place('https://www.bulgold.com/'), '(root)')
        self.assertEqual(ng.place(''), '(root)')

    def test_a_dated_permalink_is_one_place_whatever_the_year(self):
        # Each new year would otherwise be a place nothing on file is in:
        # the first replay held Surface Metals' and Galway's every January.
        self.assertEqual(ng.place('https://surfacemetals.com/2022/12/14/acme-lithium-issued-work-permit'), '(dated)')
        self.assertEqual(ng.place('https://galwaymetalsinc.com/2026/01/ceo-purchases'), '(dated)')

    def test_a_section_named_for_its_year_is_the_section(self):
        self.assertEqual(ng.place('https://atexresources.com/news-2025/atex-drills'), 'news')
        self.assertEqual(ng.place('https://atexresources.com/news-2026/atex-drills'), 'news')

    def test_www_is_not_another_host(self):
        self.assertEqual(ng.host_of('https://www.bulgold.com/news/x'), ng.host_of('https://bulgold.com/y'))


class ScriptTests(SimpleTestCase):
    def test_cyrillic_korean_and_arabic_headlines_are_not_latin(self):
        self.assertTrue(ng.mostly_non_latin(SPAM[0][0]))
        self.assertTrue(ng.mostly_non_latin('The Elec: 나인테크, 네오배터리와 맥신 기반 실리콘 음극 공동개발'))
        self.assertTrue(ng.mostly_non_latin('لعبة تشيكن رود 1xbet: طرق الدفع المتاحة في المغرب'))

    def test_accents_and_vietnamese_are_latin(self):
        self.assertFalse(ng.mostly_non_latin('Hiperbet cassino avaliação: o que você precisa saber'))
        self.assertFalse(ng.mostly_non_latin('Những sai lầm phổ biến khiến người chơi xổ số dễ thua lỗ cần tránh'))
        self.assertFalse(ng.mostly_non_latin('Société Aurifère annonce les résultats de forage à Val-d’Or'))

    def test_a_mostly_english_headline_with_a_foreign_name_passes(self):
        self.assertFalse(ng.mostly_non_latin('NEO Battery Signs Agreement with 나인테크 for Silicon Anodes'))

    def test_too_few_letters_to_say(self):
        self.assertFalse(ng.mostly_non_latin('Q3 2026'))
        self.assertFalse(ng.mostly_non_latin(''))


class NamingTests(SimpleTestCase):
    def named(self, title, name, former=(), ticker=''):
        keys = set()
        for n in (name, *former):
            keys |= ng.name_keys(n)
        return ng.names_company(title, keys, ticker)

    def test_the_company_by_its_first_word(self):
        self.assertTrue(self.named('BULGOLD Inc. To Present Its Lutila Gold Exploration Strategy', 'BULGOLD Inc.'))
        self.assertTrue(self.named('Goliath Drills 13.45 g/t AuEq Over 4.85 Meters', 'Goliath Resources Limited'))

    def test_a_name_that_opens_with_a_common_word_needs_two(self):
        self.assertTrue(self.named('First Mining Announces 2026 Second Quarter Financial Results',
                                   'First Mining Gold Corp.'))
        self.assertFalse(self.named('First Drill Results from the Northern Zone', 'First Mining Gold Corp.'))
        self.assertTrue(self.named('P2 Gold Intersects 0.78 g/t Gold', 'P2 Gold'))
        self.assertTrue(self.named('Q2 Metals Announces Closing of C$70 Million Private Placement', 'Q2 Metals Corp.'))

    def test_a_name_run_together(self):
        self.assertTrue(self.named('StrikePoint Gold Commences Drilling at Northumberland', 'Strike Point Gold'))

    def test_a_former_name(self):
        self.assertTrue(self.named('C2C Metals Corp. Appoints Dr. Doug Underhill as Chief Geologist',
                                   'Urano Energy Corp.', former=['C2C Metals Corp.']))
        self.assertTrue(self.named('St Charles Resources Inc. Completes Qualifying Transaction',
                                   'BULGOLD Inc.', former=['St Charles Resources Inc.']))

    def test_a_ticker_of_three_letters_as_a_word(self):
        self.assertTrue(self.named('Canadian Investment Regulatory Organization Trading Halt - GQC',
                                   'GoldQuest Mining Corp.', ticker='GQC'))
        self.assertFalse(self.named('Staff of the exchange halt trading', 'First Mining Gold Corp.', ticker='FF'))

    def test_none_of_the_spam_names_bulgold(self):
        for title, _url in SPAM:
            self.assertFalse(self.named(title, 'BULGOLD Inc.', former=['St Charles Resources Inc.'], ticker='ZLTO'),
                             title)

    def test_a_name_inside_another_word_does_not_count(self):
        self.assertFalse(self.named('Goliathan effort at the mill', 'Goliath Resources Limited'))


class ReasonTests(SimpleTestCase):
    def test_all_twelve_bulgold_posts_are_held(self):
        prof = bulgold_profile()
        reasons = [ng.reason_for(url, title, prof) for title, url in SPAM]
        self.assertEqual(reasons[:2], [ng.SCRIPT, ng.SCRIPT])
        self.assertEqual(set(reasons[2:]), {ng.OUT_OF_CHARACTER})

    def test_its_own_releases_pass_named_or_not(self):
        prof = bulgold_profile()
        self.assertIsNone(ng.reason_for('https://www.bulgold.com/news/bulgold-inc-drills-lutila/',
                                        'BULGOLD Inc. Drills 10 m of 5 g/t Gold at Lutila', prof))
        # Where its releases live, a headline that leaves the company out is ordinary.
        self.assertIsNone(ng.reason_for('https://www.bulgold.com/news/results-of-annual-meeting/',
                                        'Results of the Annual General Meeting', prof))

    def test_a_new_part_of_the_site_passes_when_the_headline_names_the_company(self):
        prof = bulgold_profile()
        self.assertIsNone(ng.reason_for('https://www.bulgold.com/press/bulgold-closes-placement/',
                                        'BULGOLD Closes Private Placement', prof))
        self.assertIsNone(ng.reason_for('https://www.bulgold.com/bulgold-inc-annual-meeting-results/',
                                        'BULGOLD Inc. Announces Annual Meeting Results', prof))

    def test_another_host_is_not_judged_by_place(self):
        prof = bulgold_profile()
        self.assertIsNone(ng.reason_for('https://www.newsfilecorp.com/release/123456/gold-junior-drills',
                                        'Gold Junior Drills 10 Metres', prof))

    def test_too_little_history_and_nothing_is_out_of_character(self):
        prof = bulgold_profile(releases=ng.MIN_HISTORY - 1)
        self.assertFalse(prof.established)
        self.assertIsNone(ng.reason_for(SPAM[2][1], SPAM[2][0], prof))
        # The script rule needs no history.
        self.assertEqual(ng.reason_for(SPAM[0][1], SPAM[0][0], prof), ng.SCRIPT)

    def test_a_site_with_every_release_at_its_root_is_protected_by_script_only(self):
        # The stated limit: 91 of 378 companies on 2026-11-27.
        prof = ng.build_profile('Rooted Gold Corp.', [], 'RGC', ['https://rooted.example/'],
                                [f'https://rooted.example/rooted-gold-release-{i}/' for i in range(30)])
        self.assertIsNone(ng.reason_for('https://rooted.example/whales-giants-of-the-ocean/',
                                        'Whales: Giants of the Ocean', prof))
        self.assertEqual(ng.reason_for('https://rooted.example/rezon-oficialnyy-sayt/', SPAM[1][0], prof), ng.SCRIPT)

    def test_mining_names_that_sound_like_gambling_pass(self):
        # A vocabulary rule held 101 real headlines in the replay.
        prof = ng.build_profile('Sitka Gold Corp.', [], 'SIG', ['https://sitkagoldcorp.com/'],
                                [f'https://sitkagoldcorp.com/news/release-{i}/' for i in range(40)])
        for title in ('Sitka Confirms High-Grade Gold Zone at Blackjack with 141.5 Metres of 1.93 g/t Gold',
                      'Drilling Extends the Casino Deposit and the Surebet Zone',
                      'Record Underground Development at Bethania in Q3 2026'):
            self.assertIsNone(ng.reason_for('https://sitkagoldcorp.com/news/a-new-release/', title, prof), title)

    def test_a_place_vouched_for_by_a_named_sibling_is_not_out_of_character(self):
        prof = bulgold_profile()
        url = 'https://www.bulgold.com/press/results-of-annual-meeting/'
        self.assertEqual(ng.reason_for(url, 'Results of the Annual General Meeting', prof), ng.OUT_OF_CHARACTER)
        self.assertIsNone(ng.reason_for(url, 'Results of the Annual General Meeting', prof, vouched={'press'}))
        # The script rule is not a matter of place.
        self.assertEqual(ng.reason_for(SPAM[0][1], SPAM[0][0], prof, vouched={'(root)'}), ng.SCRIPT)

    def test_the_second_domain_of_a_company_is_its_own(self):
        prof = ng.build_profile('Discovery Silver Corp.', [], 'DSV',
                                ['https://discoverysilver.com/', 'https://dsvmining.com/news/', ''],
                                [f'https://dsvmining.com/news/discovery-release-{i}/' for i in range(20)])
        self.assertEqual(ng.reason_for('https://dsvmining.com/best-online-slots/', 'Best Online Slots Guide', prof),
                         ng.OUT_OF_CHARACTER)


@override_settings(CACHES=LOCMEM)
class GuardTests(TestCase):
    def setUp(self):
        from core.models import Company, NewsRelease
        cache.clear()
        self.company = Company.objects.create(name='BULGOLD Inc.', website=BULGOLD_SITE, ticker_symbol='ZLTO',
                                              is_active=True)
        today = timezone.localdate()
        for i in range(12):
            NewsRelease.objects.create(
                company=self.company, title=f'BULGOLD Inc. Announces Result {i}', release_type='other',
                release_date=today - timedelta(days=30 + i), url=f'https://www.bulgold.com/news/bulgold-result-{i}/')
        self.real = {'title': 'BULGOLD Inc. Drills 21 g/t Gold at Kopernica', 'date': today.isoformat(),
                     'url': 'https://www.bulgold.com/news/bulgold-inc-drills-21-gt-gold/'}
        self.spam = [{'title': t, 'url': u, 'date': today.isoformat()} for t, u in SPAM[:4]]

    def test_the_releases_pass_and_the_posts_are_kept_aside(self):
        from core.models import HeldNewsItem
        with mock.patch('core.notifications.mail_recipients_once', return_value=True) as mail:
            kept = ng.guard(self.company, [self.real, *self.spam])
        self.assertEqual(kept, [self.real])
        rows = HeldNewsItem.objects.filter(company=self.company)
        self.assertEqual(rows.count(), 4)
        self.assertEqual(set(rows.values_list('status', flat=True)), {'held'})
        self.assertEqual(sorted(rows.values_list('reason', flat=True)),
                         ['out_of_character', 'out_of_character', 'script', 'script'])
        self.assertEqual(rows.get(url=SPAM[2][1]).release_date, timezone.localdate())
        mail.assert_called_once()
        subject, text = mail.call_args.args[2], mail.call_args.args[3]
        self.assertIn("4 item(s) from BULGOLD Inc.'s website held", subject)
        self.assertIn('Whales: Giants of the Ocean', text)
        self.assertIn(f'company__id__exact={self.company.id}', text)

    def test_the_same_post_next_morning_is_one_row_and_no_second_mail(self):
        from core.models import HeldNewsItem
        with mock.patch('core.notifications.mail_recipients_once', return_value=True) as mail:
            ng.guard(self.company, self.spam)
            ng.guard(self.company, self.spam)
        self.assertEqual(HeldNewsItem.objects.count(), 4)
        self.assertEqual(set(HeldNewsItem.objects.values_list('times_seen', flat=True)), {2})
        self.assertEqual(mail.call_count, 1)

    def test_an_allowed_item_passes_and_a_dismissed_one_stays_out(self):
        from core.models import HeldNewsItem
        with mock.patch('core.notifications.mail_recipients_once', return_value=True):
            ng.guard(self.company, self.spam)
            HeldNewsItem.objects.filter(url=SPAM[3][1]).update(status='allowed')
            HeldNewsItem.objects.filter(url=SPAM[2][1]).update(status='dismissed')
            kept = ng.guard(self.company, self.spam)
        self.assertEqual([i['url'] for i in kept], [SPAM[3][1]])
        self.assertEqual(HeldNewsItem.objects.get(url=SPAM[2][1]).status, 'dismissed')

    def test_screen_judges_and_writes_nothing(self):
        from core.models import HeldNewsItem
        kept, held = ng.screen(self.company, [self.real, *self.spam])
        self.assertEqual(kept, [self.real])
        self.assertEqual(len(held), 4)
        self.assertEqual(HeldNewsItem.objects.count(), 0)

    def test_what_the_store_would_skip_anyway_is_not_held(self):
        # A crawl returns dozens of undated links, and a bilingual site's
        # French twins: the store takes neither, so neither is worth a look.
        from core.models import HeldNewsItem
        undated = {'title': 'Whales: Giants of the Ocean', 'url': SPAM[2][1], 'date': None}
        blank = {'title': 'Bicycles and the mechanics of movement', 'url': SPAM[3][1]}
        french = {'title': "La société annonce les résultats de l'assemblée annuelle des actionnaires",
                  'url': 'https://www.bulgold.com/fr/nouvelles/resultats-assemblee/',
                  'date': timezone.localdate().isoformat()}
        with mock.patch('core.notifications.mail_recipients_once', return_value=True) as mail:
            kept = ng.guard(self.company, [undated, blank, french])
        self.assertEqual(kept, [undated, blank, french])
        self.assertEqual(HeldNewsItem.objects.count(), 0)
        mail.assert_not_called()

    def test_a_history_scrape_that_reads_a_new_section_is_not_held(self):
        # Peloton, 2026-11-24: 23 releases as PDFs under /wordpress/, 16
        # headed without the company's name; the 7 that name it vouch for
        # the place. The posts at the root have no such sibling.
        from core.models import HeldNewsItem
        day = (timezone.localdate() - timedelta(days=400)).isoformat()
        named = {'title': 'BULGOLD Inc. Closes Private Placement', 'date': day,
                 'url': 'https://www.bulgold.com/wordpress/wp-content/uploads/2025/10/placement.pdf'}
        unnamed = [{'title': t, 'date': day, 'url': f'https://www.bulgold.com/wordpress/wp-content/uploads/2025/{i}.pdf'}
                   for i, t in enumerate(['Notice of Private Placement', 'Financing and Drilling',
                                          'Drilling Permits Approved for the Lutila Project'])]
        with mock.patch('core.notifications.mail_recipients_once', return_value=True):
            kept = ng.guard(self.company, [named, *unnamed, *self.spam])
        self.assertEqual(kept, [named, *unnamed])
        self.assertEqual(HeldNewsItem.objects.count(), 4)

    def test_a_place_only_rejected_rows_hold_is_not_known(self):
        # Bold Ventures, 2026-12-04: its September newsletter, rejected by an
        # editor, made /newsletter/ a known place and November's was stored.
        # A place a release also holds stays known.
        from core.models import HeldNewsItem, NewsRelease
        from core.news_summaries import EDITOR_REJECTED_MARK
        old = timezone.localdate() - timedelta(days=60)
        NewsRelease.objects.create(
            company=self.company, title="Investor's Brief - September 2026", release_type='other',
            release_date=old, url='https://www.bulgold.com/newsletter/investors-brief-september-2026/',
            body_status='rejected', summary_model=EDITOR_REJECTED_MARK)
        NewsRelease.objects.create(
            company=self.company, title='Webinar replay', release_type='other', release_date=old,
            url='https://www.bulgold.com/news/webinar-replay/', body_status='rejected', summary_model='not_a_release')
        day = timezone.localdate().isoformat()
        brief = {'title': "Investor's Brief - November 2026", 'date': day,
                 'url': 'https://www.bulgold.com/newsletter/investors-brief-november-2026/'}
        unnamed = {'title': 'Drilling Resumes at Kopernica', 'date': day,
                   'url': 'https://www.bulgold.com/news/drilling-resumes-at-kopernica/'}
        self.assertNotIn('newsletter', ng.profile_for(self.company).places)
        self.assertEqual(ng.profile_for(self.company).own_count, 12)
        with mock.patch('core.notifications.mail_recipients_once', return_value=True):
            kept = ng.guard(self.company, [brief, unnamed])
        self.assertEqual(kept, [unnamed])
        self.assertEqual(list(HeldNewsItem.objects.values_list('url', flat=True)), [brief['url']])

    def test_an_undated_named_link_vouches_for_nothing(self):
        menu = {'title': 'BULGOLD Inc. | Home', 'url': 'https://www.bulgold.com/home/', 'date': None}
        with mock.patch('core.notifications.mail_recipients_once', return_value=True):
            kept = ng.guard(self.company, [menu, *self.spam])
        self.assertEqual(kept, [menu])

    def test_another_address_of_a_release_on_file_is_not_held(self):
        # The store would take it for the row it has (same headline within
        # three days): nothing new would be stored.
        from core.models import HeldNewsItem, NewsRelease
        today = timezone.localdate()
        NewsRelease.objects.create(company=self.company, title='Results of the Annual General Meeting',
                                   release_type='other', release_date=today,
                                   url='https://www.bulgold.com/news/results-of-the-annual-general-meeting/')
        twin = {'title': 'Results of the Annual General Meeting', 'date': today.isoformat(),
                'url': 'https://www.bulgold.com/wp-content/uploads/2026/11/agm-results.pdf'}
        with mock.patch('core.notifications.mail_recipients_once', return_value=True):
            kept = ng.guard(self.company, [twin])
        self.assertEqual(kept, [twin])
        self.assertEqual(HeldNewsItem.objects.count(), 0)

    def test_allow_stores_the_release_at_once(self):
        # A held item older than the daily crawl's three months would never
        # come back to be stored.
        from core.models import HeldNewsItem, NewsRelease
        old = (timezone.localdate() - timedelta(days=500)).isoformat()
        item = {'title': 'Results of the Annual General Meeting', 'date': old,
                'url': 'https://www.bulgold.com/agm-results-2025/'}
        with mock.patch('core.notifications.mail_recipients_once', return_value=True), \
                mock.patch('core.tasks_news_bodies.enqueue_body_fetch') as fetch, \
                mock.patch('mcp_servers.news_release_storage.classify_created_release'):
            self.assertEqual(ng.guard(self.company, [item]), [])
            self.assertEqual(ng.store_allowed(HeldNewsItem.objects.select_related('company')),
                             {'created': 0, 'on_file': 0, 'errors': []})      # still held: nothing stored
            HeldNewsItem.objects.update(status='allowed')
            done = ng.store_allowed(HeldNewsItem.objects.select_related('company'))
            again = ng.store_allowed(HeldNewsItem.objects.select_related('company'))
        self.assertEqual(done, {'created': 1, 'on_file': 0, 'errors': []})
        self.assertEqual(again, {'created': 0, 'on_file': 1, 'errors': []})
        release = NewsRelease.objects.get(url=item['url'])
        self.assertEqual((release.company, release.title, release.release_date.isoformat()),
                         (self.company, item['title'], old))
        fetch.assert_called_once_with(release.id)

    def test_a_guard_that_fails_lets_the_crawl_through(self):
        with mock.patch('core.news_guard.screen', side_effect=RuntimeError('db down')):
            self.assertEqual(ng.guard(self.company, [self.real, *self.spam]), [self.real, *self.spam])

    def test_a_mail_that_fails_does_not_lose_the_releases(self):
        from core.models import HeldNewsItem
        with mock.patch('core.notifications.mail_recipients_once', side_effect=RuntimeError('smtp')):
            kept = ng.guard(self.company, [self.real, *self.spam])
        self.assertEqual(kept, [self.real])
        self.assertEqual(HeldNewsItem.objects.count(), 4)

    def test_the_manual_store_holds_them_too(self):
        from core.models import HeldNewsItem, NewsRelease
        from mcp_servers.news_release_storage import store_news_releases
        with mock.patch('core.notifications.mail_recipients_once', return_value=True), \
                mock.patch('core.tasks_news_bodies.enqueue_body_fetch'), \
                mock.patch('mcp_servers.news_release_storage.classify_created_release'):
            stats = store_news_releases('BULGOLD Inc.', [self.real, *self.spam])
        self.assertEqual(stats['created'], 1)
        self.assertEqual(stats['skipped'], 4)
        self.assertFalse(NewsRelease.objects.filter(url__in=[u for _t, u in SPAM]).exists())
        self.assertEqual(HeldNewsItem.objects.count(), 4)

    def test_the_health_check_does_not_call_held_posts_missing_releases(self):
        from core import news_crawl_health as health
        items = [self.real, *self.spam]
        with mock.patch.object(health, 'crawl', return_value=(items, 'https://www.bulgold.com/news/')):
            result = health.check_company(self.company, save=False)
        # The one real release of today is not on file; the four posts are not counted.
        self.assertEqual(result['missing'], 1)
        self.assertEqual(result['items'], 1)


class AdminActionTests(TestCase):
    def test_allow_and_dismiss_record_who_and_when(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        from core.models import Company, HeldNewsItem
        user = get_user_model().objects.create_superuser(username='owner', email='o@example.com',
                                                         password='a-long-password-1')
        company = Company.objects.create(name='BULGOLD Inc.', website=BULGOLD_SITE, is_active=True)
        from core.models import NewsRelease
        rows = [HeldNewsItem.objects.create(company=company, url=u, title=t, reason='out_of_character',
                                            release_date=date(2026, 11, 22))
                for t, u in SPAM[2:4]]
        admin_obj = site._registry[HeldNewsItem]
        request = RequestFactory().post('/admin/core/heldnewsitem/')
        request.user = user
        with mock.patch.object(admin_obj, 'message_user') as said, \
                mock.patch('core.tasks_news_bodies.enqueue_body_fetch'), \
                mock.patch('mcp_servers.news_release_storage.classify_created_release'):
            # As the changelist hands it over from the mail's link: filtered
            # to held rows, so the queryset is empty once they are allowed.
            admin_obj.allow(request, HeldNewsItem.objects.filter(status='held', pk=rows[0].pk))
            admin_obj.dismiss(request, HeldNewsItem.objects.filter(pk=rows[1].pk))
        rows[0].refresh_from_db()
        rows[1].refresh_from_db()
        self.assertEqual((rows[0].status, rows[1].status), ('allowed', 'dismissed'))
        self.assertEqual(rows[0].reviewed_by, user)
        self.assertIsNotNone(rows[1].reviewed_at)
        self.assertFalse(admin_obj.has_add_permission(request))
        self.assertIn('1 stored as releases now', said.call_args_list[0].args[1])
        self.assertEqual(list(NewsRelease.objects.values_list('url', flat=True)), [SPAM[2][1]])


class ScrapeTaskGuardTests(TestCase):
    """The two scrape tasks put every crawl through the guard before they
    store a release: the daily one (verified on production on 2026-11-27 in a
    rolled-back transaction) and the 48-month one (never run with it until
    these tests). The crawl, Jev, the body fetch and the flaggers are mocked;
    the store is real."""

    setUp = GuardTests.setUp

    def _run(self, task):
        from core.models import HeldNewsItem, NewsRelease
        items = [self.real, *self.spam]

        async def crawl(*args, **kwargs):
            return [dict(i) for i in items], None

        with mock.patch('core.tasks.crawl_news_releases', new=crawl), \
                mock.patch('core.notifications.mail_recipients_once', return_value=True), \
                mock.patch('core.tasks_news_bodies.enqueue_body_fetch'), \
                mock.patch('core.release_type_decisions.classify_created_release', return_value=None), \
                mock.patch('core.tasks._maybe_flag_report'), \
                mock.patch('core.tasks._maybe_flag_financing'):
            result = task.apply(args=[self.company.id]).result
        stored = set(NewsRelease.objects.filter(company=self.company).values_list('url', flat=True))
        self.assertIn(self.real['url'], stored)
        self.assertFalse(stored & {s['url'] for s in self.spam})
        self.assertEqual(HeldNewsItem.objects.filter(company=self.company).count(), 4)
        return result

    def test_the_daily_scrape_holds_the_posts(self):
        from core.tasks import scrape_single_company_news_task
        result = self._run(scrape_single_company_news_task)
        self.assertEqual(result.get('created'), 1)

    def test_the_history_scrape_holds_the_posts(self):
        from core.tasks import scrape_company_news_task
        result = self._run(scrape_company_news_task)
        self.assertEqual(result.get('status'), 'success')
