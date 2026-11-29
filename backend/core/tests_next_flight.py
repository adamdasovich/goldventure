"""A Next.js page's flight payload: the news list and the release text it
carries (2026-11-24, Nicola Mining). No database.
"""

import json

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc
from mcp_servers import next_flight


def page(*rows):
    """A page whose flight payload is the rows given, pushed in two chunks."""
    text = '\n'.join(rows) + '\n'
    half = len(text) // 2
    pushes = ''.join(f'<script>self.__next_f.push([1,{json.dumps(part)}])</script>'
                     for part in (text[:half], text[half:]))
    return f'<html><body><nav>News &amp; Media</nav>{pushes}</body></html>'


def compact(value):
    """JSON as a flight payload writes it: no spaces."""
    return json.dumps(value, separators=(',', ':'))


def record(slug, title, kind, day):
    return {'id': slug, 'slug': slug, 'title': title, 'href': f'/news/{slug}', 'type': kind, 'types': [kind],
            'dateISO': f'{day}T00:00:00', 'dateLabel': 'x', 'thumbnailSrc': 'https://media.test/a{b}.jpg'}


RELEASE = record('junior-drills-12-g-t-gold-over-6-metres', 'Junior Drills 12 g/t Gold over 6 Metres',
                 'news-release', '2026-11-03')
OLDER = record('junior-closes-private-placement', 'Junior Closes $4 Million Private Placement',
               'news-release', '2024-02-15')
VIDEO = record('ceo-on-the-quarter', 'CEO Interview: The Quarter in Review', 'video', '2026-10-20')
ARTICLE = record('fall-showcase-2026', 'Junior to Present at the Fall Mining Showcase 2026', 'article', '2026-10-19')
LIST_ROW = '1a:["$","$L9",null,{"items":' + compact([RELEASE, VIDEO, OLDER, ARTICLE]) + ',"year":2026}]'
BODY = ('<p>VANCOUVER, BC, November 3, 2026 – Junior Mines Inc. (TSXV: JNR) (the "Company") is pleased to announce '
        'drill results from its flagship project.</p><p><b>Qualified Person</b><br />The technical disclosure in '
        'this news release has been reviewed by Jane Doe, P.Geo.</p><p>About Junior Mines – a junior explorer.</p>')


def text_row(row_id, block):
    return f'{row_id}:T{len(block.encode("utf-8")):x},{block}'


class FlightPayloadTests(SimpleTestCase):
    def test_a_page_without_a_payload(self):
        for html in ('', None, '<html><body><p>News</p></body></html>', b'<html></html>'):
            self.assertEqual(next_flight.flight_text(html), '')
            self.assertEqual(next_flight.news_records(html), [])
            self.assertEqual(next_flight.article_html(html), '')

    def test_the_payload_is_joined_across_its_chunks(self):
        text = next_flight.flight_text(page(LIST_ROW))
        self.assertIn('"slug":"junior-closes-private-placement"', text)

    def test_records_carry_headline_address_date_and_type(self):
        records = next_flight.news_records(page('0:{"P":null}', LIST_ROW))
        self.assertEqual([r['href'] for r in records],
                         ['/news/junior-drills-12-g-t-gold-over-6-metres', '/news/ceo-on-the-quarter',
                          '/news/junior-closes-private-placement', '/news/fall-showcase-2026'])
        first = records[0]
        self.assertEqual((first['title'], first['date'], first['type'], first['is_release']),
                         ('Junior Drills 12 g/t Gold over 6 Metres', '2026-11-03', 'news-release', True))
        self.assertEqual([r['is_release'] for r in records], [True, False, True, False])

    def test_a_record_listed_twice_is_one(self):
        records = next_flight.news_records(page(LIST_ROW, LIST_ROW.replace('1a:', '1b:')))
        self.assertEqual(len(records), 4)

    def test_a_record_without_a_date_or_a_headline_is_left_out(self):
        undated = dict(RELEASE, dateISO='soon')
        untitled = dict(OLDER, title='')
        row = '1a:' + compact({'items': [undated, untitled, VIDEO]})
        self.assertEqual([r['href'] for r in next_flight.news_records(page(row))], ['/news/ceo-on-the-quarter'])

    def test_the_article_block_is_the_release_text(self):
        html = page('0:{"P":null}', text_row('3e', '{"@type":"NewsArticle","description":"VANCOUVER"}'),
                    text_row('3f', BODY), LIST_ROW)
        self.assertEqual(next_flight.article_html(html), BODY)

    def test_a_block_with_an_accent_is_cut_on_its_bytes(self):
        body = BODY.replace('Junior Mines Inc.', 'Mines Héva Inc.')
        html = page(text_row('3f', body), '40:["$","div",null,{}]')
        self.assertEqual(next_flight.article_html(html), body)

    def test_no_article_in_a_listing(self):
        self.assertEqual(next_flight.article_html(page(LIST_ROW)), '')


class CrawlerFlightItemsTests(SimpleTestCase):
    def setUp(self):
        wc._non_release_urls.set(set())

    def test_releases_become_items_and_the_rest_are_named(self):
        items = wc._next_flight_items(page(LIST_ROW), 'https://junior.test/news')
        self.assertEqual([(i['url'], i['date']) for i in items],
                         [('https://junior.test/news/junior-drills-12-g-t-gold-over-6-metres', '2026-11-03'),
                          ('https://junior.test/news/junior-closes-private-placement', '2024-02-15')])
        self.assertTrue(wc._is_named_non_release('https://junior.test/news/ceo-on-the-quarter'))
        self.assertTrue(wc._is_named_non_release('https://junior.test/news/fall-showcase-2026/'))
        self.assertFalse(wc._is_named_non_release('https://junior.test/news/junior-closes-private-placement'))

    def test_a_named_video_is_refused_whatever_strategy_reads_it(self):
        from datetime import datetime, timedelta

        wc._seen_slugs.set({})
        wc._dated_seen.set([0, 0])
        wc._next_flight_items(page(LIST_ROW), 'https://junior.test/news')
        collected = {}
        cutoff = datetime.now() - timedelta(days=4000)
        video = {'title': 'CEO Interview: The Quarter in Review', 'date': '2026-10-20',
                 'url': 'https://junior.test/news/ceo-on-the-quarter', 'document_type': 'news_release'}
        release = {'title': 'Junior Drills 12 g/t Gold over 6 Metres', 'date': '2026-11-03',
                   'url': 'https://junior.test/news/junior-drills-12-g-t-gold-over-6-metres',
                   'document_type': 'news_release'}
        self.assertFalse(wc._add_news_item(collected, video, cutoff, 'LINK'))
        self.assertTrue(wc._add_news_item(collected, release, cutoff, 'LINK'))

    def test_a_page_without_a_payload_names_nothing(self):
        self.assertEqual(wc._next_flight_items('<html><a href="/news/x">x</a></html>', 'https://junior.test/news'), [])
        self.assertFalse(wc._is_named_non_release('https://junior.test/news/x'))


class ReleaseBodyFromThePayloadTests(SimpleTestCase):
    def test_the_payload_text_reads_like_a_release_and_the_markup_does_not(self):
        from core import news_bodies
        from core.financing_extraction import html_to_text

        long_body = BODY + ''.join(
            f'<p>Hole JN-26-{n:02d} intersected {n + 3}.2 g/t gold over {n + 1}.5 metres from {40 + n} metres '
            f'downhole, extending the mineralized zone to the east.</p>' for n in range(12))
        html = page(text_row('3f', long_body), LIST_ROW)
        self.assertFalse(news_bodies.reads_like_release(html_to_text(html)))
        article = html_to_text(next_flight.article_html(html))
        self.assertIn('Qualified Person', article)
        self.assertNotIn('<p>', article)


def announcement(day, title, path, category='ASX announcement'):
    """A row of Nex Metals' AnnouncementTable (2026-11-29): no slug, the address under `url`."""
    return {'id': f'{day}-01', 'date': day, 'title': title, 'category': category, 'url': path}


DRILLING = announcement('2026-09-02', 'NME-WTAC JV Expands East Scotia Gold Project',
                        '/documents/asx/2026-09-02-nme-wtac-jv-expands-east-scotia-gold-project.pdf')
GOVERNANCE = announcement('2026-09-30', 'Appendix 4G', '/documents/asx/2026-09-30-appendix-4g.pdf')
ANNUAL = announcement('2026-09-30', 'Annual Report to Shareholders', '/documents/asx/2026-09-30-annual-report.pdf')
TABLE_ROW = '14:["$","$Lf",null,{"announcements":' + compact([GOVERNANCE, ANNUAL, DRILLING]) + '}]'


class AnnouncementTableTests(SimpleTestCase):
    def test_url_keyed_records_are_read_and_asx_forms_named(self):
        records = next_flight.news_records(page(TABLE_ROW))
        self.assertEqual([(r['href'], r['date'], r['is_release']) for r in records], [
            ('/documents/asx/2026-09-30-appendix-4g.pdf', '2026-09-30', False),
            ('/documents/asx/2026-09-30-annual-report.pdf', '2026-09-30', True),
            ('/documents/asx/2026-09-02-nme-wtac-jv-expands-east-scotia-gold-project.pdf', '2026-09-02', True)])
        self.assertEqual(records[0]['type'], 'asx announcement')

    def test_a_form_outside_an_asx_list_is_not_judged(self):
        row = '14:' + compact({'announcements': [dict(GOVERNANCE, category='Corporate')]})
        self.assertEqual([r['is_release'] for r in next_flight.news_records(page(row))], [True])

    def test_an_image_a_menu_link_or_a_slug_record_is_not_a_url_record(self):
        image = dict(DRILLING, url='/images/east-scotia.jpg')
        menu = {'title': 'Investors', 'url': '/investors'}                       # no date
        relative = dict(DRILLING, url='documents/asx/x.pdf')                      # not an address
        row = '14:' + compact({'announcements': [image, menu, relative]})
        self.assertEqual(next_flight.news_records(page(row)), [])
        # A Nicola record that also carries a `url` is read once, at its href.
        both = dict(RELEASE, url='https://cdn.test/share/junior-drills')
        records = next_flight.news_records(page('1a:' + compact({'items': [both]})))
        self.assertEqual([r['href'] for r in records], ['/news/junior-drills-12-g-t-gold-over-6-metres'])

    def test_the_crawler_names_the_form_and_keeps_the_rest(self):
        wc._non_release_urls.set(set())
        items = wc._next_flight_items(page(TABLE_ROW), 'https://www.nexmetals.com/news')
        self.assertEqual([i['url'] for i in items], [
            'https://www.nexmetals.com/documents/asx/2026-09-30-annual-report.pdf',
            'https://www.nexmetals.com/documents/asx/2026-09-02-nme-wtac-jv-expands-east-scotia-gold-project.pdf'])
        self.assertTrue(wc._is_named_non_release('https://www.nexmetals.com/documents/asx/2026-09-30-appendix-4g.pdf'))
