"""The site's own links (core/link_check.py, 2026-12-09). No network: every
test gives `run` a stand-in fetcher."""

import io
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from core import link_check

HOST = 'juniorminingintelligence.com'
BASE = f'https://{HOST}'


def site(pages, statuses=None, redirects=None):
    """A fetcher over a dict of page bodies; any other path answers from
    `statuses` (default 200) or redirects to `redirects[path]`."""
    statuses, redirects = statuses or {}, redirects or {}
    calls = []

    def fetch(path, want_body):
        calls.append((path, want_body))
        if path in redirects:
            return 308, redirects[path]
        if path in statuses:
            return statuses[path], ''
        if path in pages:
            return 200, pages[path] if want_body else ''
        return 200, ''
    fetch.calls = calls
    return fetch


class PathTests(SimpleTestCase):
    def test_clean_path(self):
        ok = {
            '/guides/gold-grade': '/guides/gold-grade',
            '/guides/gold-grade/': '/guides/gold-grade',
            '/glossary?letter=a#top': '/glossary',
            f'https://{HOST}/methods': '/methods',
            f'https://www.{HOST}/methods?x=1': '/methods',
            f'//{HOST}/about': '/about',
            '/': '/',
            f'https://{HOST}': '/',
            '/api/indexes/jmi/csv/': '/api/indexes/jmi/csv/',
            '/ask-socrates?q=What&amp;via=x': '/ask-socrates',
        }
        for href, want in ok.items():
            self.assertEqual(link_check.clean_path(href, HOST), want, href)
        for href in ('', '#how', 'mailto:info@example.com', 'tel:+1', 'javascript:void(0)',
                     'https://www.sedarplus.ca/x', 'https://jmi.rocks/a', 'guides/relative'):
            self.assertIsNone(link_check.clean_path(href, HOST), href)

    def test_page_links_reads_both_quote_styles_once_each(self):
        html = ('<a class="x" href="/guides/a">A</a> <a href=\'/guides/b\'>B</a> <a href="/guides/a#s">again</a>'
                '<a data-x="1" href="https://example.com/out">out</a><link href="/not-an-anchor.css">'
                '<A HREF="/glossary/category/geology">cat</A>')
        self.assertEqual(link_check.page_links(html, HOST), ['/guides/a', '/guides/b', '/glossary/category/geology'])

    def test_families(self):
        fam = link_check.family_of
        self.assertEqual(fam('/companies/38-new-found-gold'), 'company page')
        self.assertEqual(fam('/companies/38-new-found-gold/financing'), 'company page')
        self.assertEqual(fam('/companies/38-new-found-gold/news'), 'company news archive')
        self.assertEqual(fam('/companies/38-new-found-gold/projects/12-queensway'), 'company project')
        self.assertEqual(fam('/insiders/people/DSPECK002'), 'insider')
        self.assertEqual(fam('/glossary/qualified-person'), 'glossary term')
        self.assertEqual(fam('/services/12-als'), 'service firm')
        self.assertEqual(fam('/reports/weekly/2026-12-04'), 'weekly report')
        self.assertEqual(fam('/reports/financings/2026-12-04'), 'weekly roundup')
        # hubs, hand-written pages and the monthly report are pages of their own
        for path in ('/companies', '/companies/commodity/gold', '/companies/commodity/gold/tsxv', '/insiders',
                     '/insiders/people', '/glossary', '/glossary/category/geology', '/services',
                     '/services/assay-laboratories', '/reports/financings', '/reports/financings/2026-11',
                     '/guides/gold-grade', '/ask-socrates/q/some-answer', '/methods', '/'):
            self.assertIsNone(fam(path), path)

    def test_pick_pages_samples_each_family(self):
        paths = (['/', '/guides/a', '/methods']
                 + [f'/companies/{i}-co' for i in range(1, 8)]
                 + [f'/companies/{i}-co/news' for i in range(1, 4)]
                 + ['/glossary/term-one', '/glossary/category/geology'])
        got = link_check.pick_pages(paths)
        self.assertEqual(got, ['/', '/guides/a', '/methods', '/glossary/category/geology',
                               '/companies/1-co', '/companies/7-co',
                               '/companies/1-co/news', '/companies/3-co/news',
                               '/glossary/term-one'])

    def test_a_long_list_is_sampled_and_written_links_are_all_asked(self):
        companies = [f'/companies/{i}-co' for i in range(1, 31)]            # 30: a list
        terms = [f'/glossary/t{i}' for i in range(1, 9)]                    # 8: links a guide cites
        links = companies + ['/guides/a'] + terms + ['/_next/static/x.js', '/api/auth/logout/',
                                                     '/api/indexes/jmi/csv/']
        ask, skipped = link_check.links_to_ask(links)
        self.assertEqual(ask, companies[:3] + ['/guides/a'] + terms + ['/api/indexes/jmi/csv/'])
        self.assertEqual(skipped, 27)
        # at the threshold itself nothing is left out
        ask, skipped = link_check.links_to_ask(companies[:link_check.LIST_FROM])
        self.assertEqual((len(ask), skipped), (link_check.LIST_FROM, 0))

    def test_sitemap_paths(self):
        xml = (f'<urlset><url><loc>{BASE}</loc></url><url><loc> {BASE}/guides/a </loc></url>'
               f'<url><loc>{BASE}/guides/a</loc></url><url><loc>https://elsewhere.test/x</loc></url></urlset>')
        self.assertEqual(link_check.sitemap_paths(xml, HOST), ['/', '/guides/a'])


class RunTests(SimpleTestCase):
    def test_a_broken_link_is_named_with_its_page(self):
        pages = {
            '/guides/a': '<a href="/glossary/qualified-person-qp">QP</a><a href="/guides/b">b</a>',
            '/guides/b': '<a href="/glossary/qualified-person-qp">QP</a><a href="/guides/a">a</a>',
        }
        fetch = site(pages, statuses={'/glossary/qualified-person-qp': 404})
        report = link_check.run(BASE, pages=['/guides/a', '/guides/b'], fetch=fetch, pause=0)
        self.assertFalse(report.ok)
        self.assertEqual(report.broken, [('/glossary/qualified-person-qp', 404, '', '/guides/a')])
        self.assertEqual(report.pages_read, 2)
        # each address is asked for once: the two pages, and the one link that is neither
        self.assertEqual(sorted(p for p, _ in fetch.calls),
                         ['/glossary/qualified-person-qp', '/guides/a', '/guides/b'])
        self.assertEqual(report.links_asked, 1)
        self.assertIn('BROKEN 404 /glossary/qualified-person-qp  (linked on /guides/a)', report.lines()[1])

    def test_a_redirect_is_listed_and_is_not_a_fault(self):
        fetch = site({'/guides/a': '<a href="/companies/171-old-name">old</a>'},
                     redirects={'/companies/171-old-name': '/companies/171-new-name'})
        report = link_check.run(BASE, pages=['/guides/a'], fetch=fetch, pause=0)
        self.assertTrue(report.ok)
        self.assertEqual(report.redirects, [('/companies/171-old-name', 308, '/companies/171-new-name', '/guides/a')])
        self.assertEqual(len(report.lines(redirects=False)), 1)
        self.assertEqual(len(report.lines()), 2)

    def test_a_page_that_does_not_open_is_a_fault(self):
        fetch = site({}, statuses={'/guides/gone': 500})
        report = link_check.run(BASE, pages=['/guides/gone'], fetch=fetch, pause=0)
        self.assertFalse(report.ok)
        self.assertEqual(report.pages_failed, [('/guides/gone', 500, '')])
        self.assertIn('PAGE 500 /guides/gone', report.lines()[1])

    def test_no_answer_is_broken_with_its_reason(self):
        def fetch(path, want_body):
            if path == '/guides/a':
                return 200, '<a href="/down">x</a>'
            return 0, 'URLError: refused'
        report = link_check.run(BASE, pages=['/guides/a'], fetch=fetch, pause=0)
        self.assertEqual(report.broken, [('/down', 0, 'URLError: refused', '/guides/a')])
        self.assertIn('BROKEN no answer /down', report.lines()[1])

    def test_the_sitemap_chooses_the_pages(self):
        xml = (f'<urlset><url><loc>{BASE}/guides/a</loc></url>'
               + ''.join(f'<url><loc>{BASE}/companies/{i}-co</loc></url>' for i in range(1, 6)) + '</urlset>')
        pages = {'/sitemap.xml': xml, '/guides/a': '<a href="/methods">m</a>',
                 '/companies/1-co': '<a href="/guides/a">g</a>', '/companies/5-co': ''}
        fetch = site(pages)
        report = link_check.run(BASE, fetch=fetch, pause=0)
        self.assertTrue(report.ok)
        self.assertEqual(report.pages_read, 3)
        opened = [p for p, body in fetch.calls if body]
        self.assertEqual(opened, ['/sitemap.xml', '/guides/a', '/companies/1-co', '/companies/5-co'])

    def test_a_sitemap_that_does_not_answer_ends_the_run(self):
        report = link_check.run(BASE, fetch=site({}, statuses={'/sitemap.xml': 502}), pause=0)
        self.assertFalse(report.ok)
        self.assertEqual(report.pages_failed, [('/sitemap.xml', 502, '')])

    def test_an_anchor_wants_an_id_in_the_target_as_served(self):
        # 2026-12-09: /glossary#mineral-resource on a guide (the glossary's ids
        # are its letters) and an old report's nav link to a section it lacks.
        pages = {
            '/guides/a': ('<h2 id="how">How</h2><a href="#how">ok</a><a href="#gone">gone</a>'
                          '<a href="/glossary#mineral-resource">term</a><a href="/glossary#letter-M">M</a>'
                          '<a href="?tab=x#how">same page</a><a href="/guides/b#:~:text=quoted">text</a>'
                          '<a href="#">top</a><a href="/guides/b#caf%C3%A9">accent</a>'),
            '/glossary': '<section id="letter-M"></section>',
            '/guides/b': "<a name='café'></a>",
        }
        fetch = site(pages)
        report = link_check.run(BASE, pages=['/guides/a', '/glossary'], fetch=fetch, pause=0)
        self.assertFalse(report.ok)
        self.assertEqual(report.missing_anchors, [('/guides/a', 'gone', '/guides/a'),
                                                  ('/glossary', 'mineral-resource', '/guides/a')])
        # how, gone, mineral-resource, letter-M and café: five anchors, the last on a page opened for it
        self.assertEqual(report.anchors_read, 5)
        self.assertEqual([p for p, body in fetch.calls if body], ['/guides/a', '/glossary', '/guides/b'])
        text = '\n'.join(report.lines())
        self.assertIn('ANCHOR /glossary#mineral-resource  (linked on /guides/a)', text)
        self.assertIn('5 anchors read, 2 missing', text)

    def test_an_anchor_on_a_page_that_does_not_answer_is_the_links_fault_only(self):
        fetch = site({'/guides/a': '<a href="/guides/gone#part">x</a><a href="/old#part">y</a>'},
                     statuses={'/guides/gone': 404}, redirects={'/old': '/new'})
        report = link_check.run(BASE, pages=['/guides/a'], fetch=fetch, pause=0)
        self.assertEqual(report.broken, [('/guides/gone', 404, '', '/guides/a')])
        self.assertEqual((report.missing_anchors, report.anchors_read), ([], 0))

    def test_pages_opened_for_an_anchor_have_a_limit(self):
        links = ''.join(f'<a href="/guides/p{i}#s">x</a>' for i in range(link_check.FRAGMENT_PAGES + 3))
        fetch = site({'/guides/a': links})
        report = link_check.run(BASE, pages=['/guides/a'], fetch=fetch, pause=0)
        self.assertEqual(report.anchors_unread, 3)
        self.assertEqual(len(report.missing_anchors), link_check.FRAGMENT_PAGES)
        self.assertIn('3 anchors not read', '\n'.join(report.lines()))

    def test_a_link_to_this_machines_own_address_is_a_fault_and_is_never_asked_for(self):
        # 2026-12-09: 31 "PDF" links on /reports/weekly read http://localhost:8000/...
        pages = {'/reports/weekly': ('<a href="http://localhost:8000/api/reports/weekly/2026-12-04/pdf/">PDF</a>'
                                     '<a href="http://localhost:8000/api/reports/weekly/2026-12-04/pdf/">PDF</a>'
                                     '<a href="http://127.0.0.1:3000/x">x</a><a href="https://10.118.0.3/y">y</a>'
                                     '<a href="https://www.sedarplus.ca/z">out</a><a href="/methods">in</a>')}
        fetch = site(pages)
        report = link_check.run(BASE, pages=['/reports/weekly'], fetch=fetch, pause=0)
        self.assertFalse(report.ok)
        self.assertEqual([href for href, _ in report.local],
                         ['http://localhost:8000/api/reports/weekly/2026-12-04/pdf/',
                          'http://127.0.0.1:3000/x', 'https://10.118.0.3/y'])
        self.assertEqual(sorted(p for p, _ in fetch.calls), ['/methods', '/reports/weekly'])
        self.assertIn('LOCAL http://localhost:8000/api/reports/weekly/2026-12-04/pdf/  (linked on /reports/weekly)',
                      '\n'.join(report.lines()))
        for href in ('https://localhostess.example/x', 'https://172.32.0.1/x', '/localhost', 'mailto:a@localhost',
                     'https://1911gold.com/news'):
            self.assertFalse(link_check.local_address(href), href)
        for href in ('http://LOCALHOST/x', '//localhost:8000/y', 'http://[::1]:8000/z', 'https://172.16.4.4/',
                     'http://192.168.1.10/', 'http://api.internal/x'):
            self.assertTrue(link_check.local_address(href), href)

    def test_time_limit_stops_the_read(self):
        fetch = site({'/guides/a': '<a href="/x">x</a>', '/guides/b': ''})
        report = link_check.run(BASE, pages=['/guides/a', '/guides/b'], fetch=fetch, pause=0, max_seconds=-1)
        self.assertTrue(report.stopped_early)
        self.assertEqual(report.pages_read, 0)
        self.assertIn('Stopped at the time limit', report.lines()[1])


@override_settings(SITE_URL=BASE)
class CommandAndTaskTests(SimpleTestCase):
    def test_the_command_exits_1_on_a_broken_link(self):
        broken = link_check.Report(base=BASE, pages_read=1, links_asked=1,
                                   broken=[('/glossary/x', 404, '', '/guides/a')])
        out = io.StringIO()
        with patch.object(link_check, 'run', return_value=broken) as run:
            with self.assertRaises(CommandError):
                call_command('check_page_links', 'guides/a', stdout=out)
        self.assertEqual(run.call_args.args, (BASE,))
        self.assertEqual(run.call_args.kwargs['pages'], ['/guides/a'])
        self.assertIn('BROKEN 404 /glossary/x', out.getvalue())

    def test_the_command_is_quiet_when_clean(self):
        out = io.StringIO()
        with patch.object(link_check, 'run', return_value=link_check.Report(base=BASE, pages_read=2)) as run:
            call_command('check_page_links', '--base', 'http://localhost:3100/', stdout=out)
        self.assertEqual(run.call_args.args, ('http://localhost:3100',))
        self.assertIsNone(run.call_args.kwargs['pages'])
        self.assertIn('0 broken', out.getvalue())

    def test_the_task_mails_only_when_something_is_broken(self):
        from core import tasks_link_check
        from core.email_service import EmailService
        clean = link_check.Report(base=BASE, pages_read=3, links_asked=9)
        broken = link_check.Report(base=BASE, pages_read=3, links_asked=9,
                                   broken=[('/glossary/x', 404, '', '/guides/a')])
        with patch.object(EmailService, 'send_admin_notice', return_value=True) as notice:
            with patch.object(link_check, 'run', return_value=clean):
                out = tasks_link_check.check_page_links_task()
            self.assertEqual((out['broken'], out['mailed']), (0, False))
            notice.assert_not_called()
            with patch.object(link_check, 'run', return_value=broken):
                out = tasks_link_check.check_page_links_task()
            self.assertEqual((out['broken'], out['mailed']), (1, True))
            subject, text = notice.call_args.args
            self.assertIn('1 broken link(s)', subject)
            self.assertNotIn('anchor', subject)
            self.assertIn('BROKEN 404 /glossary/x  (linked on /guides/a)', text)
            # an anchor or a local address alone is mailed too, and named in the subject
            other = link_check.Report(base=BASE, pages_read=3, links_asked=9,
                                      missing_anchors=[('/glossary', 'mineral-resource', '/guides/a')],
                                      local=[('http://localhost:8000/x', '/reports/weekly')])
            with patch.object(link_check, 'run', return_value=other):
                out = tasks_link_check.check_page_links_task()
            self.assertEqual((out['broken'], out['missing_anchors'], out['local'], out['mailed']), (0, 1, 1, True))
            subject, text = notice.call_args.args
            self.assertIn('0 broken link(s)', subject)
            self.assertIn('1 missing anchor(s), 1 link(s) to a local address', subject)
            self.assertIn('ANCHOR /glossary#mineral-resource  (linked on /guides/a)', text)
            self.assertIn('LOCAL http://localhost:8000/x  (linked on /reports/weekly)', text)

    def test_the_task_can_be_switched_off(self):
        from core import tasks_link_check
        with patch.dict('os.environ', {'LINK_CHECK_WEEKLY': '0'}), patch.object(link_check, 'run') as run:
            self.assertEqual(tasks_link_check.check_page_links_task(), {'skipped': 'switched off'})
        run.assert_not_called()
