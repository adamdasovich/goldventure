"""
Industry-news sources read from their RSS / Atom feed
(mcp_servers/news_scraper.py: SOURCE_FEEDS, PROXIED_SOURCE_HOSTS,
fetch_feed, parse_feed, _published_at).

Mining.com's CloudFront refuses the droplet's address with HTTP 403 on every
page, its feed included; its last stored article was from 2026-03-21. Since
2026-11-29 its feed is read through the egress proxy, and a NewsSource whose
url is a feed is read the same way.
"""
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, TestCase, override_settings

from core.models import NewsArticle, NewsScrapeJob, NewsSource
from mcp_servers import news_scraper as ns

TORONTO = ZoneInfo('America/Toronto')

# Two items as mining.com's feed carried them on 2026-11-29, cut down, plus
# a sponsored one.
RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"
    xmlns:content="http://purl.org/rss/1.0/modules/content/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:media="http://search.yahoo.com/mrss/">
<channel>
  <title>MINING.COM</title>
  <link>https://www.mining.com/</link>
  <item>
    <title>Op-Ed: US midterms won&#8217;t change mining policy</title>
    <link>https://www.mining.com/op-ed-us-midterms-wont-change-mining-policy/</link>
    <dc:creator><![CDATA[Jonathan Drimmer]]></dc:creator>
    <pubDate>Thu, 26 Nov 2026 23:51:53 +0000</pubDate>
    <category><![CDATA[Critical Minerals]]></category>
    <category><![CDATA[Regulatory Issues]]></category>
    <guid isPermaLink="false">https://www.mining.com/?p=1219301</guid>
    <description><![CDATA[<p>Committees will intensify scrutiny, writes Jonathan Drimmer.</p>
      <p>The post <a href="https://www.mining.com/x/">Op-Ed: US midterms</a> appeared first on <a href="https://www.mining.com">MINING.COM</a>.</p>]]></description>
    <content:encoded><![CDATA[<p>Long body.</p>]]></content:encoded>
  </item>
  <item>
    <title>Copper price jumps most since January</title>
    <link>https://www.mining.com/copper-price-jumps/</link>
    <pubDate>Sat, 28 Nov 2026 02:30:00 +0000</pubDate>
    <category><![CDATA[Markets]]></category>
    <media:content url="https://www.mining.com/wp-content/uploads/copper.jpg" medium="image"/>
    <description><![CDATA[Traders bought back copper &amp; more.]]></description>
  </item>
  <item>
    <title>Sponsored: Why flow-through shares matter</title>
    <link>https://www.mining.com/sponsored-flow-through/</link>
    <pubDate>Fri, 27 Nov 2026 15:00:00 +0000</pubDate>
  </item>
  <item>
    <title>Opinion: dropped like the card scraper drops it</title>
    <link>https://www.mining.com/opinion-dropped/</link>
    <pubDate>Fri, 27 Nov 2026 15:00:00 +0000</pubDate>
  </item>
  <item>
    <title>No link, not an article</title>
  </item>
</channel>
</rss>
""".encode()

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Some Miner</title>
  <entry>
    <title type="html">Gold &amp;amp; silver rally</title>
    <link rel="alternate" href="/2026/11/gold-silver-rally"/>
    <link rel="enclosure" href="https://news.example.com/a.mp3"/>
    <published>2026-11-27T01:00:00Z</published>
    <updated>2026-11-27T09:00:00Z</updated>
    <category term="Gold"/>
    <summary>Bullion rose for a third day.</summary>
  </entry>
</feed>
"""


class ParseFeedTests(SimpleTestCase):
    def test_rss_items(self):
        items = ns.parse_feed(RSS, 'Mining.com', base_url='https://www.mining.com/feed/')
        self.assertEqual([i['title'] for i in items][:2], [
            'Op-Ed: US midterms won’t change mining policy',
            'Copper price jumps most since January',
        ])
        self.assertEqual(len(items), 4)   # the item without a link is not one
        first, second = items[0], items[1]
        self.assertEqual(first['url'], 'https://www.mining.com/op-ed-us-midterms-wont-change-mining-policy/')
        self.assertEqual(first['source_name'], 'Mining.com')
        self.assertEqual(first['tags'], ['Critical Minerals', 'Regulatory Issues'])
        # Tags out, WordPress's "appeared first on" trailer gone.
        self.assertEqual(first['summary'], 'Committees will intensify scrutiny, writes Jonathan Drimmer.')
        self.assertEqual(first['published_at'], '2026-11-26T23:51:53+00:00')
        self.assertEqual(first['image_url'], '')
        self.assertEqual(second['summary'], 'Traders bought back copper & more.')
        self.assertEqual(second['image_url'], 'https://www.mining.com/wp-content/uploads/copper.jpg')

    def test_atom_entries(self):
        (item,) = ns.parse_feed(ATOM, 'Some Miner', base_url='https://news.example.com/feed.xml')
        self.assertEqual(item['title'], 'Gold & silver rally')
        self.assertEqual(item['url'], 'https://news.example.com/2026/11/gold-silver-rally')
        self.assertEqual(item['published_at'], '2026-11-27T01:00:00+00:00')   # published, not updated
        self.assertEqual(item['tags'], ['Gold'])
        self.assertEqual(item['summary'], 'Bullion rose for a third day.')

    def test_refuses_what_is_not_a_feed(self):
        with self.assertRaises(ValueError):
            ns.parse_feed(b'<!doctype html><html><title>Just a moment...</title></html>', 'X')
        bomb = (b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]>'
                b'<rss><channel><item><title>&a;</title></item></channel></rss>')
        with self.assertRaises(ValueError):
            ns.parse_feed(bomb, 'X')


class FeedRoutingTests(SimpleTestCase):
    def test_feed_url_for(self):
        self.assertEqual(ns.feed_url_for('https://mining.com/'), 'https://www.mining.com/feed/')
        self.assertEqual(ns.feed_url_for('https://www.mining.com/'), 'https://www.mining.com/feed/')
        self.assertEqual(ns.feed_url_for('https://www.northernminer.com/'), '')
        self.assertEqual(ns.feed_url_for('https://goldmining.com/'), '')
        for url in ('https://resourceworld.com/feed/', 'https://www.miningnewsnorth.com/rss',
                    'https://www.northernontariobusiness.com/rss/industry-news/mining',
                    'https://investingnews.com/feeds/feed.rss', 'https://news.example.com/atom.xml'):
            self.assertEqual(ns.feed_url_for(url), url)
        self.assertEqual(ns.feed_url_for('https://news.example.com/news/rss-explained/'), '')

    @override_settings(SCRAPER_EGRESS_PROXY_URL='http://u:p@gw.example.net:10000',
                       SCRAPER_EGRESS_PROXY_PORT_SPREAD=0)
    def test_only_proxied_hosts_get_the_proxy(self):
        with self.assertLogs('mcp_servers.news_scraper', 'INFO') as logs:
            self.assertEqual(ns.source_proxy_url('https://www.mining.com/feed/'),
                             'http://u:p@gw.example.net:10000')
        self.assertNotIn('u:p', ' '.join(logs.output))
        self.assertEqual(ns.source_proxy_url('https://resourceworld.com/feed/'), '')
        self.assertEqual(ns.source_proxy_url('https://mining.com.evil.example/feed/'), '')

    @override_settings(SCRAPER_EGRESS_PROXY_URL='')
    def test_no_proxy_bought_means_the_direct_route(self):
        self.assertEqual(ns.source_proxy_url('https://www.mining.com/feed/'), '')


class PublishedAtTests(SimpleTestCase):
    def test_the_toronto_day_at_midnight(self):
        def day(value):
            when = ns._published_at(value)
            return when.astimezone(TORONTO).replace(tzinfo=None)

        self.assertEqual(day('2026-11-26'), datetime(2026, 11, 26))
        self.assertEqual(day('2026-11-26T23:51:53+00:00'), datetime(2026, 11, 26))
        # 01:00 UTC on the 27th is 8 PM on the 26th in Toronto.
        self.assertEqual(day('2026-11-27T01:00:00+00:00'), datetime(2026, 11, 26))
        self.assertIsNone(ns._published_at(None))
        self.assertIsNone(ns._published_at('not a date'))


class _Response:
    def __init__(self, status, body=b'', location=None):
        self.status_code = status
        self.headers = {'Location': location} if location else {}
        self.is_redirect = location is not None
        self._body = body

    def iter_content(self, size):
        yield self._body

    def close(self):
        pass


class ScrapeFeedTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.object(ns, 'is_safe_url', return_value=(True, ''))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch('core.security_utils.is_safe_url', return_value=(True, ''))
        patcher.start()
        self.addCleanup(patcher.stop)

    def scrape(self, *responses, url='https://mining.com/'):
        with mock.patch('requests.get', side_effect=list(responses)) as get, \
                mock.patch.object(ns, 'source_proxy_url', return_value=''):
            out = async_to_sync(ns.scrape_all_sources)(
                [{'name': 'Mining.com', 'url': url, 'is_active': True}])
        return out, get

    def test_reads_the_feed_without_a_browser(self):
        with mock.patch.object(ns, 'AsyncWebCrawler', side_effect=AssertionError('no browser')):
            out, get = self.scrape(_Response(200, RSS))
        self.assertEqual(get.call_args[0][0], 'https://www.mining.com/feed/')
        self.assertIn('Chrome', get.call_args[1]['headers']['User-Agent'])
        self.assertEqual(out['errors'], [])
        # The "Opinion:" item goes as the card scraper's list says.
        self.assertEqual([a['url'].rsplit('/', 2)[-2] for a in out['articles']],
                         ['op-ed-us-midterms-wont-change-mining-policy', 'copper-price-jumps',
                          'sponsored-flow-through'])

    def test_follows_a_redirect(self):
        out, get = self.scrape(_Response(301, location='https://www.mining.com/feed/?x=1'),
                               _Response(200, RSS))
        self.assertEqual(get.call_args_list[1][0][0], 'https://www.mining.com/feed/?x=1')
        self.assertEqual(len(out['articles']), 3)

    def test_a_refusal_or_an_empty_feed_fails_the_source(self):
        out, _ = self.scrape(_Response(403, b'<html>Request blocked</html>'))
        self.assertEqual(out['articles'], [])
        self.assertTrue(out['errors'][0].startswith('Failed to scrape Mining.com: HTTP 403'),
                        out['errors'])
        out, _ = self.scrape(_Response(200, b'<?xml version="1.0"?><rss><channel></channel></rss>'))
        self.assertIn('lists no items', out['errors'][0])
        out, _ = self.scrape(_Response(200, b'<html>Just a moment...</html>'))
        self.assertIn('not a readable feed', out['errors'][0])


    def test_a_sites_own_page_in_its_feed_is_not_a_story(self):
        # North of 60's feed brought its Events Calendar in as a story (2026-11-25)
        feed = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Nisga'a, Tahltan take strong stand for KSM</title>
<link>https://www.miningnewsnorth.com/story/2026/11/27/news/nisgaa-tahltan-take-strong-stand-for-ksm/9966.html</link>
<pubDate>Mon, 23 Nov 2026 11:03:00 -0900</pubDate></item>
<item><title>Events Calendar</title><link>https://www.miningnewsnorth.com/page/events-calendar/7904.html</link>
<pubDate>Wed, 25 Nov 2026 08:00:00 -0900</pubDate></item>
</channel></rss>"""
        with mock.patch('requests.get', side_effect=[_Response(200, feed)]),                 mock.patch.object(ns, 'source_proxy_url', return_value=''):
            out = async_to_sync(ns.scrape_all_sources)(
                [{'name': 'North of 60 Mining News', 'url': 'https://www.miningnewsnorth.com/rss', 'is_active': True}])
        self.assertEqual([a['title'] for a in out['articles']], ["Nisga'a, Tahltan take strong stand for KSM"])

    def test_not_a_story(self):
        self.assertTrue(ns.not_a_story('https://www.miningnewsnorth.com/page/events-calendar/7904.html'))
        self.assertFalse(ns.not_a_story('https://www.miningnewsnorth.com/story/2026/11/27/news/x/9966.html'))
        self.assertFalse(ns.not_a_story('https://www.mining.com/web/copper-price-jumps/'))   # no rule for the host


class HeadlineKeyTests(SimpleTestCase):
    def test_spellings_of_one_headline_match(self):
        self.assertEqual(ns.headline_key('Entrée, Mongolia target March 31 for Oyu Tolgoi deal'),
                         ns.headline_key('Entree, Mongolia Target March 31 For Oyu Tolgoi Deal'))
        self.assertEqual(ns.headline_key('Op-Ed: US midterms won’t change mining policy'),
                         ns.headline_key("Op-Ed: US midterms won't change mining policy "))
        self.assertNotEqual(ns.headline_key('Ero Copper halts Brazil mine after water overflows'),
                            ns.headline_key('Ero Copper suspends Brazilian mine after heavy rainfall'))
        self.assertEqual(ns.headline_key('Gold rallies'), '')

    def test_words(self):
        self.assertEqual(ns.headline_words('Turkey’s Çöpler gold mine restarts after 2024 fatal landslide'),
                         {'turkey', 'copler', 'gold', 'mine', 'restart', '2024', 'fatal', 'landslide'})
        self.assertIn('brazil', ns.headline_words('Ero Copper suspends Brazilian mine'))
        self.assertIn('11b', ns.headline_words('SolGold weighs higher $1.1B Jiangxi bid'))


DAY = datetime(2026, 11, 27, tzinfo=TORONTO)
# Headlines for the word weights: the common words of the trade press.
CORPUS = [f'{w} price {v} as {x} miners {y}' for w in ('Gold', 'Copper', 'Silver', 'Lithium')
          for v in ('rises', 'falls', 'jumps') for x in ('Chile', 'Canada', 'China')
          for y in ('gain', 'slip')] + [
    'Chile clears Marimaca to start copper works',
    'Codelco commercial chief said to join Trafigura',
]


class HeadlineIndexTests(SimpleTestCase):
    def index(self, *entries):
        index = ns.HeadlineIndex(CORPUS)
        for title, day, source_id in entries:
            index.add(title, day, source_id, source_name=f'source {source_id}')
        return index

    def test_exact_any_source_within_the_window(self):
        index = self.index(('Barrick gives mine managers more say on targets', DAY, 1))
        title = 'Barrick Gives Mine Managers More Say On Targets'
        self.assertEqual(index.find(title, DAY - timedelta(days=4), 1, judge=False)[0], 'exact')
        self.assertEqual(index.find(title, DAY - timedelta(days=5), 2, judge=False), (None, None))

    def test_reworded_by_weight(self):
        index = self.index(('Chile clears Marimaca to start copper works', DAY, 1))
        how, entry = index.find('Chile clears Marimaca to start early copper mine works', DAY, 2, judge=False)
        self.assertEqual((how, entry['source']), ('reworded', 'source 1'))
        # The same words from the same source are not a reworded copy.
        self.assertEqual(index.find('Chile clears Marimaca to start early copper mine works', DAY, 1,
                                    judge=False), (None, None))
        self.assertEqual(index.find('Gold price rises as Canada miners gain', DAY, 2, judge=False),
                         (None, None))

    def test_tiers(self):
        index = self.index(('Codelco commercial chief said to join Trafigura', DAY, 1))
        new = 'Trafigura poaches Codelco commercial executive in fresh shakeup'
        judge = mock.Mock(return_value=True)
        for score, expected, asked in [((0.7, 20.0), 'reworded', False), ((0.5, 20.0), 'judged', True),
                                       ((0.5, 5.0), None, False), ((0.3, 20.0), None, False)]:
            judge.reset_mock()
            with mock.patch.object(index, 'score', return_value=score):
                self.assertEqual(index.find(new, DAY, 2, judge=judge)[0], expected, score)
            self.assertEqual(judge.called, asked, score)
        judge.return_value = None   # no answer is not the same story
        with mock.patch.object(index, 'score', return_value=(0.5, 20.0)):
            self.assertEqual(index.find(new, DAY, 2, judge=judge), (None, None))
            first, second = judge.call_args[0]
            self.assertEqual((first['title'], first['day'], second['title'], second['day']),
                             ('Codelco commercial chief said to join Trafigura', '2026-11-27', new, '2026-11-27'))

    def test_the_calls_a_run_may_make(self):
        index = self.index(('Codelco commercial chief said to join Trafigura', DAY, 1))
        judge = mock.Mock(return_value=False)
        with mock.patch.object(index, 'score', return_value=(0.5, 20.0)), \
                mock.patch.object(ns, 'MAX_JUDGE_CALLS', 3):
            for _ in range(5):
                index.find('Trafigura poaches Codelco executive', DAY, 2, judge=judge)
        self.assertEqual(judge.call_count, 3)


class JudgeTests(SimpleTestCase):
    def fake_client(self, stop_reason='end_turn', text='{"same_event": true}', error=None):
        client = mock.Mock()
        if error:
            client.messages.create.side_effect = error
        else:
            client.messages.create.return_value = mock.Mock(
                stop_reason=stop_reason,
                content=[mock.Mock(type='thinking'), mock.Mock(type='text', text=text)])
        return client

    def items(self):
        return ({'title': 'Saudi Arabia mining forum faces delay amid attacks', 'source': 'The Northern Miner',
                 'day': '2026-11-27'},
                {'title': 'Saudi Arabia’s flagship mining forum at risk as regional conflict rages',
                 'summary': 'Financial Times reported that the Future Minerals Forum may delay.',
                 'source': 'Mining.com', 'day': '2026-11-27'})

    def test_answers(self):
        client = self.fake_client()
        self.assertIs(ns.judge_same_event(*self.items(), client=client), True)
        kwargs = client.messages.create.call_args[1]
        self.assertEqual(kwargs['model'], 'claude-haiku-5-5')
        self.assertEqual(kwargs['extra_body']['output_config']['format']['schema'], ns.JUDGE_SCHEMA)
        self.assertIn('Summary: Financial Times', kwargs['messages'][0]['content'])
        self.assertIs(ns.judge_same_event(*self.items(), client=self.fake_client(text='{"same_event": false}')),
                      False)

    def test_no_clear_answer_is_none(self):
        import anthropic
        import httpx
        self.assertIsNone(ns.judge_same_event(*self.items(), client=self.fake_client(stop_reason='refusal')))
        self.assertIsNone(ns.judge_same_event(*self.items(), client=self.fake_client(text='yes')))
        error = anthropic.APIConnectionError(request=httpx.Request('POST', 'https://api.anthropic.com'))
        with self.assertLogs('mcp_servers.news_scraper', 'WARNING'):
            self.assertIsNone(ns.judge_same_event(*self.items(), client=self.fake_client(error=error)))


class FeedJobTests(TestCase):
    def store(self, items):
        job = NewsScrapeJob.objects.create(status='pending', is_scheduled=True)
        results = {'articles': items, 'sources_processed': 1, 'articles_found': len(items), 'errors': []}
        with mock.patch.object(ns, 'scrape_all_sources', mock.AsyncMock(return_value=results)), \
                mock.patch.object(ns, 'judge_same_event', self.judge), \
                mock.patch('django.db.close_old_connections'):
            return async_to_sync(ns.run_scrape_job)(job_id=job.id)

    def setUp(self):
        self.judge = mock.Mock(return_value=False)

    def test_a_reworded_copy_from_another_source_is_stored_hidden(self):
        tnm = NewsSource.objects.create(name='The Northern Miner', url='https://www.northernminer.com/')
        NewsSource.objects.create(name='Mining.com', url='https://mining.com/')
        for i, title in enumerate(CORPUS):
            NewsArticle.objects.create(title=title, url=f'https://www.northernminer.com/c/{i}', source=tnm,
                                       published_at=datetime(2026, 11, 26, tzinfo=TORONTO))
        item = {'source_name': 'Mining.com', 'title': 'Chile clears Marimaca to start early copper mine works',
                'url': 'https://www.mining.com/marimaca/', 'published_at': '2026-11-26T17:30:40+00:00',
                'summary': '', 'image_url': '', 'tags': []}
        with mock.patch.object(ns, 'DUPLICATE_LOOKBACK', timedelta(days=36500)), \
                mock.patch.object(ns, 'WEIGHT_CORPUS', timedelta(days=36500)):
            out = self.store([item])
        self.assertEqual(out['duplicates_hidden'], 1)
        self.assertFalse(NewsArticle.objects.get(url='https://www.mining.com/marimaca/').is_visible)

    def test_a_headline_already_shown_is_stored_hidden(self):
        tnm = NewsSource.objects.create(name='The Northern Miner', url='https://www.northernminer.com/')
        mcom = NewsSource.objects.create(name='Mining.com', url='https://mining.com/')
        NewsArticle.objects.create(
            title='Copper Price Jumps Most Since January', url='https://www.northernminer.com/a/1',
            source=tnm, published_at=datetime(2026, 11, 27, tzinfo=TORONTO))
        NewsArticle.objects.create(   # hidden rows do not count
            title='Op-Ed: US midterms won’t change mining policy', url='https://www.northernminer.com/a/2',
            source=tnm, published_at=datetime(2026, 11, 26, tzinfo=TORONTO), is_visible=False)
        items = ns.parse_feed(RSS, 'Mining.com', base_url='https://www.mining.com/feed/')[:2]
        # The same story twice in one run: the second copy is hidden too.
        items.append(dict(items[0], url='https://www.mining.com/op-ed-copy/'))
        with mock.patch.object(ns, 'DUPLICATE_LOOKBACK', timedelta(days=36500)):
            out = self.store(items)
        self.assertEqual((out['articles_new'], out['duplicates_hidden']), (3, 2))
        visible = {a.url: a.is_visible for a in NewsArticle.objects.filter(source=mcom)}
        self.assertEqual(visible, {
            'https://www.mining.com/op-ed-us-midterms-wont-change-mining-policy/': True,
            'https://www.mining.com/copper-price-jumps/': False,
            'https://www.mining.com/op-ed-copy/': False,
        })

    def test_feed_articles_are_stored_with_their_day_and_tags(self):
        mcom = NewsSource.objects.create(name='Mining.com', url='https://mining.com/')
        out = self.store(ns.parse_feed(RSS, 'Mining.com', base_url='https://www.mining.com/feed/')[:3])
        self.assertEqual((out['articles_new'], out['duplicates_hidden']), (3, 0))
        rows = {a.url.rsplit('/', 2)[-2]: a for a in NewsArticle.objects.filter(source=mcom)}
        op_ed = rows['op-ed-us-midterms-wont-change-mining-policy']
        self.assertEqual(op_ed.tags, ['Critical Minerals', 'Regulatory Issues'])
        self.assertEqual(op_ed.published_at.astimezone(TORONTO).replace(tzinfo=None),
                         datetime(2026, 11, 26))
        self.assertTrue(op_ed.is_visible)
        self.assertFalse(rows['sponsored-flow-through'].is_visible)
        mcom.refresh_from_db()
        self.assertEqual((mcom.last_scrape_status, mcom.articles_found_last_scrape), ('success', 3))
