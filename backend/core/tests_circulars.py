"""
Tests for the information-circular pipeline (2026-11-29).

Pure functions (SimpleTestCase): the link classifier and the meeting
calendar (mcp_servers/circular_hunter.py), the section classifier, content
audit and meeting-fact reader (core/circular_sections.py), the Chroma
payload (core/chroma_payload.py), the GPU worker's duplicate groups, and the
default document search leaving circulars out (mcp_servers/rag_utils.py).

Database (TestCase): one company's visit with the crawl stubbed, the queue
day's backlog, the news trigger, the meeting-day learner, and finalize.

    python manage.py test core.tests_circulars
"""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.chroma_payload import build_document_payload
from core.circular_sections import (
    audit_circular,
    classify_circular_chunks,
    read_meeting_facts,
    read_record_date,
    special_business_tags,
)
from mcp_servers import circular_hunter
from mcp_servers.circular_hunter import (
    CATALOGUE_THRESHOLD,
    QUEUE_THRESHOLD,
    classify_circular_candidate,
    expected_meeting,
    found_for_cycle,
    is_agm_results,
    is_meeting_trigger,
    learn_meeting_day,
    meeting_month_from_year_end,
    rank_circular_candidates,
    schedule_next_visit,
)

TODAY = date(2026, 11, 29)

# 20 x 82 characters: every test text clears the audit's 1,500-character floor.
FILLER = ('The Company is a mineral exploration company with properties in British Columbia. ' * 20)

NOTICE = (
    'NOTICE IS HEREBY GIVEN that the annual general and special meeting (the "Meeting") of the '
    'shareholders of Circ Gold Corp. (the "Company") will be held at Suite 1500, 625 Howe Street, '
    'Vancouver, British Columbia on Thursday, June 18, 2026 at 10:00 a.m. (Vancouver time) for the '
    'following purposes: (a) to receive the audited financial statements; (b) to elect directors; '
    '(c) to appoint the auditor; (d) to approve a share consolidation on the basis of one new share '
    'for ten old shares; (e) to approve the change of the Company\'s name to New Circ Gold Corp. '
    'The record date for the Meeting is May 8, 2026. This Management Information Circular is dated '
    'May 12, 2026. ' + FILLER
)

CHUNKS = [
    (0, 'NOTICE OF ANNUAL GENERAL AND SPECIAL MEETING OF SHAREHOLDERS', NOTICE),
    (1, 'GENERAL PROXY INFORMATION', 'Solicitation of proxies by management. ' + FILLER),
    (2, 'Solicitation of Proxies', 'This solicitation is made by management. ' + FILLER),
    (3, 'ELECTION OF DIRECTORS', 'The number of directors is set at five. ' + FILLER),
    (4, 'STATEMENT OF EXECUTIVE COMPENSATION', 'Named executive officers. ' + FILLER),
    (5, 'Base Salary', 'The CEO received a base salary. ' + FILLER),
    (6, 'SECURITIES AUTHORIZED FOR ISSUANCE UNDER EQUITY COMPENSATION PLANS',
     'The stock option plan is a rolling 10% plan. ' + FILLER),
    (7, 'AUDIT COMMITTEE', 'The audit committee has three members. ' + FILLER),
    (8, 'APPROVAL OF SHARE CONSOLIDATION', 'Shareholders will be asked to approve. ' + FILLER),
]


# ---------------------------------------------------------------------------
# Link classifier
# ---------------------------------------------------------------------------

class ClassifierTests(SimpleTestCase):

    def classify(self, text, url, context=''):
        return classify_circular_candidate(text, url, context, today=TODAY)

    def test_named_circular_with_year_in_the_file(self):
        v = self.classify('Management Information Circular',
                          'https://x.com/wp-content/uploads/2026/05/2026-AGM-Circular.pdf',
                          '2026 Annual General Meeting | Management Information Circular')
        self.assertTrue(v['is_circular'])
        self.assertGreaterEqual(v['score'], QUEUE_THRESHOLD)
        self.assertEqual(v['meeting_year'], 2026)
        self.assertEqual(v['kind'], 'annual')

    def test_meeting_date_from_the_link(self):
        v = self.classify('Notice of Meeting and Information Circular - Annual General Meeting held June 18, 2025',
                          'https://x.com/files/circular.pdf')
        self.assertTrue(v['is_circular'])
        self.assertEqual(v['meeting_date'], date(2025, 6, 18))
        self.assertEqual(v['meeting_year'], 2025)

    def test_circular_date_gives_the_year_only(self):
        v = self.classify('Information Circular dated May 12, 2025', 'https://x.com/files/ic.pdf')
        self.assertEqual(v['meeting_year'], 2025)
        self.assertIsNone(v['meeting_date'])

    def test_annual_and_special(self):
        v = self.classify('Information Circular - Annual General and Special Meeting 2026',
                          'https://x.com/a.pdf')
        self.assertEqual(v['kind'], 'annual_special')

    def test_special_meeting(self):
        v = self.classify('Management Information Circular - Special Meeting', 'https://x.com/sm.pdf')
        self.assertEqual(v['kind'], 'special')

    def test_the_papers_beside_the_circular_are_refused(self):
        for text, url in (('Form of Proxy', 'https://x.com/2026-proxy.pdf'),
                          ('Proxy', 'https://x.com/p.pdf'),
                          ('VIF', 'https://x.com/vif.pdf'),
                          ('Voting Instruction Form', 'https://x.com/v.pdf'),
                          ('Notice and Access Notification', 'https://x.com/naa.pdf'),
                          ('', 'https://x.com/files/vlc-2026-agm-notice_access.pdf'),
                          ('Report of Voting Results', 'https://x.com/results.pdf'),
                          ('Financial Statements Request Form', 'https://x.com/req.pdf')):
            v = self.classify(text, url, '2026 AGM | ' + text)
            self.assertFalse(v['is_circular'], text)
            self.assertTrue(v['is_negative'], text)

    def test_notice_of_meeting_alone_is_not_the_circular(self):
        v = self.classify('Notice of Meeting', 'https://x.com/notice-of-meeting-2026.pdf')
        self.assertFalse(v['is_circular'])

    def test_a_release_about_a_circular_is_refused(self):
        v = self.classify('News Release - Company Files Management Information Circular',
                          'https://x.com/nr.pdf')
        self.assertFalse(v['is_circular'])
        self.assertTrue(v['is_negative'])

    def test_generic_link_takes_its_row(self):
        v = self.classify('Download', 'https://x.com/files/12345.pdf',
                          '2025 AGM | Management Information Circular Download')
        self.assertTrue(v['is_circular'])
        self.assertEqual(v['meeting_year'], 2025)
        self.assertGreaterEqual(v['score'], QUEUE_THRESHOLD)

    def test_generic_link_in_a_proxy_row_is_the_proxy(self):
        # The heading names the circular; the row is the form of proxy.
        v = self.classify('Download', 'https://x.com/files/777.pdf',
                          'Information Circular and Proxy Materials | Form of Proxy Download')
        self.assertFalse(v['is_circular'])
        self.assertTrue(v['is_negative'])

    def test_generic_link_takes_the_file_name_for_the_papers_beside(self):
        # Argentina Lithium (2026-12-02): every AGM paper linked "PDF" under a heading naming the circular.
        context = '2026 Annual General & Special Meeting Information Circular | PDF'
        for url in ('https://argentinalithium.com/site/assets/files/6733/lit_2026_agsm_notice_of_meeting_final.pdf',
                    'https://argentinalithium.com/site/assets/files/6731/amyq_sedar_proxy_english.pdf'):
            v = self.classify('PDF', url, context)
            self.assertFalse(v['is_circular'], url)
            self.assertTrue(v['is_negative'], url)
        v = self.classify('PDF', 'https://argentinalithium.com/site/assets/files/6732/'
                                 'lit_2026_agsm_notice_and_info_circular_v4_final.pdf', context)
        self.assertTrue(v['is_circular'])
        v = self.classify('PDF', 'https://x.com/files/2026-management-proxy-circular.pdf', context)
        self.assertTrue(v['is_circular'])

    def test_abbreviated_file_name(self):
        v = self.classify('VIEW', 'https://x.com/docs/2025-MIC.pdf')
        self.assertTrue(v['is_circular'])
        self.assertGreaterEqual(v['score'], CATALOGUE_THRESHOLD)
        self.assertEqual(v['meeting_year'], 2025)

    def test_unrelated_pdf(self):
        v = self.classify('Corporate Presentation', 'https://x.com/deck.pdf')
        self.assertFalse(v['is_circular'])

    def test_french_twin_dropped_french_only_kept(self):
        raw = [
            {'url': 'https://x.com/docs/circular-2026.pdf', 'text': 'Management Information Circular 2026',
             'context': ''},
            {'url': 'https://x.com/fr/circulaire-2026.pdf',
             'text': "Circulaire d'information de la direction 2026", 'context': ''},
            {'url': 'https://x.com/fr/circulaire-2024.pdf',
             'text': "Circulaire d'information de la direction 2024", 'context': ''},
        ]
        with patch.object(circular_hunter, 'is_safe_candidate_url', return_value=True):
            ranked = rank_circular_candidates(raw, today=TODAY)
        urls = [c['url'] for c in ranked]
        self.assertIn('https://x.com/docs/circular-2026.pdf', urls)
        self.assertNotIn('https://x.com/fr/circulaire-2026.pdf', urls)
        self.assertIn('https://x.com/fr/circulaire-2024.pdf', urls)

    def test_same_pdf_twice_keeps_the_better_reading(self):
        raw = [
            {'url': 'https://x.com/f/1.pdf', 'text': 'Download', 'context': 'AGM 2026 | Circular Download'},
            {'url': 'https://x.com/f/1.pdf?v=3', 'text': 'Management Information Circular 2026', 'context': ''},
        ]
        with patch.object(circular_hunter, 'is_safe_candidate_url', return_value=True):
            ranked = rank_circular_candidates(raw, today=TODAY)
        self.assertEqual(len(ranked), 1)
        self.assertEqual(ranked[0]['text'], 'Management Information Circular 2026')


# ---------------------------------------------------------------------------
# Calendar
# ---------------------------------------------------------------------------

class CalendarTests(SimpleTestCase):

    def test_expected_meeting_rolls_after_the_give_up_window(self):
        self.assertEqual(expected_meeting(date(2026, 6, 30), 6, 18), date(2026, 6, 18))
        self.assertEqual(expected_meeting(date(2026, 7, 10), 6, 18), date(2027, 6, 18))
        self.assertEqual(expected_meeting(TODAY, 6, 18), date(2027, 6, 18))

    def test_expected_meeting_clamps_the_day(self):
        self.assertEqual(expected_meeting(date(2026, 1, 10), 2, 30), date(2026, 2, 28))

    def test_visits_around_the_meeting(self):
        e = date(2026, 6, 18)
        self.assertEqual(schedule_next_visit(date(2026, 4, 1), e, False), date(2026, 5, 4))
        self.assertEqual(schedule_next_visit(date(2026, 5, 4), e, False), date(2026, 5, 21))
        self.assertEqual(schedule_next_visit(date(2026, 5, 21), e, False), date(2026, 6, 4))
        self.assertEqual(schedule_next_visit(date(2026, 6, 4), e, False), date(2026, 6, 25))

    def test_spent_cycle_waits_for_the_routine_visit(self):
        # Past E+7 with nothing: next year's cycle, capped at 180 days.
        self.assertEqual(schedule_next_visit(date(2026, 6, 26), date(2026, 6, 18), False),
                         date(2026, 6, 26) + timedelta(days=180))

    def test_found_opens_the_next_cycle(self):
        self.assertEqual(schedule_next_visit(date(2026, 11, 20), date(2026, 6, 18), True),
                         date(2027, 6, 18) - timedelta(days=45))
        # ...capped at the routine visit.
        self.assertEqual(schedule_next_visit(date(2026, 5, 21), date(2026, 6, 18), True),
                         date(2026, 5, 21) + timedelta(days=180))

    def test_a_trigger_brings_the_visit_forward(self):
        self.assertEqual(schedule_next_visit(date(2026, 8, 2), date(2027, 6, 18), False,
                                             trigger_release_date=date(2026, 8, 1)),
                         date(2026, 8, 15))
        # Past the window it no longer counts.
        self.assertEqual(schedule_next_visit(date(2026, 9, 10), date(2027, 6, 18), False,
                                             trigger_release_date=date(2026, 8, 1)),
                         date(2026, 9, 10) + timedelta(days=180))

    def test_trigger_follow_up_is_after_today(self):
        self.assertEqual(schedule_next_visit(date(2026, 8, 1), date(2027, 6, 18), False,
                                             trigger_release_date=date(2026, 7, 31)),
                         date(2026, 8, 14))

    def test_meeting_month_from_year_end(self):
        self.assertEqual(meeting_month_from_year_end(12), 6)
        self.assertEqual(meeting_month_from_year_end(3), 9)
        self.assertEqual(meeting_month_from_year_end(9), 3)

    def test_learn_meeting_day_takes_the_most_recent(self):
        self.assertEqual(learn_meeting_day([date(2024, 6, 20), date(2025, 9, 10)], TODAY), (9, 10))
        self.assertEqual(learn_meeting_day([date(2020, 6, 20)], TODAY), (None, None))

    def test_found_for_cycle(self):
        e = date(2026, 6, 18)
        self.assertTrue(found_for_cycle(e, [date(2026, 6, 25)]))
        self.assertFalse(found_for_cycle(e, [date(2025, 6, 20)]))
        self.assertTrue(found_for_cycle(e, [], [2026]))


class NewsPatternTests(SimpleTestCase):

    def test_agm_results(self):
        for title in ('Circ Gold Announces Results of Annual General Meeting',
                      'Announces Voting Results from 2025 Annual General and Special Meeting',
                      'AGM Results', 'Annual General Meeting Results'):
            self.assertTrue(is_agm_results(title), title)
        for title in ('Announces Drill Results', 'Notice of Annual General Meeting'):
            self.assertFalse(is_agm_results(title), title)

    def test_agm_results_widened_2026_12_08(self):
        # Headlines on file the first pattern missed (meeting_regex_scan.py).
        for title in ('Western Uranium & Vanadium Announces Results of 2026 AGM',
                      'Snowline Gold Announces Results of 2026 AGSM',
                      'First Mining Announces Voting Results from 2026 AGM',
                      'Eloro Resources Announces Annual and General Meeting Voting Results',
                      'Canadian North Resources Inc. Announces Results of 2026 Annual General and Special '
                      'Shareholders Meeting',
                      'Riverside Resources Appoints Marco Strub as New Director and Announces Results Annual '
                      'General Shareholders Meeting',
                      'Equinox Gold Announces Results from Annual Shareholder Meeting',
                      'Big Ridge Gold Corp Announces Results of Voting at Annual Meeting of Shareholders',
                      'Voting Results from Solitario Resources Corp Annual Meeting Held June 17, 2026',
                      'Aurania Shareholders Approve all Resolutions at Annual Meeting',
                      'Tartisan Nickel Corp. Passes All Matters at Annual General Meeting of Shareholders',
                      'Triple One Elects 4 Directors at 2025 AGM',
                      'Power Metallic Announces AGSM Meeting Results & Update On NYSE Process',
                      'Sego Resources Reports on Annual General Meeting'):
            self.assertTrue(is_agm_results(title), title)
        # A special meeting's vote, or a meeting that may be one, must not
        # teach the annual meeting day; nor a list that names both.
        for title in ('Sirios Resources Inc. Announces Results of Shareholder Meeting',
                      'Equinox Gold Shareholders Approve Business Combination with Orla Mining',
                      'Carolina Rush Shareholders Approve OceanaGold Transaction; Upsizes Private Placement',
                      'OceanaGold Provides Notice of First Quarter 2026 Results, Conference Call, and 2026 Annual '
                      'Meeting of the Shareholders',
                      'Reports Q3 Results and Annual General Meeting Date',
                      'Northern Dynasty Reminds Shareholders of Upcoming Annual Meeting'):
            self.assertFalse(is_agm_results(title), title)

    def test_agm_results_narrowed_2026_12_09(self):
        # Headlines about the meeting that are not its result (the review of
        # the 2026-12-08 widening).
        for title in ('Reports on Annual General Meeting Date and Record Date',
                      'Voting Results from Special Meeting and Notice of Annual General Meeting',
                      'Announces Year-End Results Annual Meeting Date',
                      'Semi-Annual Meeting Results',
                      'Semi Annual Meeting Results',
                      'Reports on Annual General Meeting Materials',
                      'Announces Q3 Results Annual General Meeting Postponed'):
            self.assertFalse(is_agm_results(title), title)
        # Still read: a bare "Results <meeting>" that ends there, is held, or
        # is followed by a date.
        for title in ('Announces Results Annual General Meeting',
                      'Announces Results Annual General Meeting Held June 17, 2026',
                      'Announces Results Annual Meeting of Shareholders',
                      'Results Annual General Meeting, Appoints CFO',
                      'Announces Results of Annual General Meeting and Grant of Options'):
            self.assertTrue(is_agm_results(title), title)

    def test_triggers(self):
        for title in ('Announces Special Meeting of Shareholders to Approve Arrangement',
                      'Enters into Arrangement Agreement with Big Miner',
                      'Files Management Information Circular',
                      'Mails Meeting Materials for Annual General Meeting'):
            self.assertTrue(is_meeting_trigger(title), title)
        for title in ('Reports Q3 Results', 'Announces Results of Annual General Meeting'):
            self.assertFalse(is_meeting_trigger(title), title)


# ---------------------------------------------------------------------------
# Sections, audit, facts
# ---------------------------------------------------------------------------

class SectionTests(SimpleTestCase):

    def test_ranges(self):
        ranges = classify_circular_chunks(CHUNKS)
        self.assertEqual([(r['section_type'], r['first_chunk_index'], r['last_chunk_index']) for r in ranges], [
            ('front_matter', 0, 0), ('voting', 1, 2), ('director_nominees', 3, 3), ('exec_comp', 4, 5),
            ('equity_plans', 6, 6), ('audit_committee', 7, 7), ('special_business', 8, 8),
        ])

    def test_special_business_from_the_notice_only(self):
        ranges = classify_circular_chunks(CHUNKS)
        # The option plan is described in chunk 6, not put to the vote.
        self.assertEqual(special_business_tags(CHUNKS, ranges), ['consolidation', 'name_change'])

    def test_meeting_facts(self):
        facts = read_meeting_facts([c[2] for c in CHUNKS])
        self.assertEqual(facts['meeting_date'], date(2026, 6, 18))
        self.assertEqual(facts['record_date'], date(2026, 5, 8))
        self.assertEqual(facts['circular_date'], date(2026, 5, 12))
        self.assertEqual(facts['kind'], 'annual_special')

    def test_audit(self):
        self.assertEqual(audit_circular([c[2] for c in CHUNKS]), (True, ''))
        ok, reason = audit_circular(['FORM OF PROXY for the annual general meeting. ' + FILLER])
        self.assertFalse(ok)
        self.assertIn('does not call itself', reason)
        ok, _ = audit_circular(['short'])
        self.assertFalse(ok)
        ok, reason = audit_circular(['NEWS RELEASE Circ Gold files its management information circular '
                                     'for the annual general meeting. ' + FILLER])
        self.assertFalse(ok)
        self.assertIn('news release', reason)

    def test_audit_reads_characters_not_a_count_of_chunks(self):
        # Altius's 2026 circular (circular 55, 2026-12-02): an image marker, a heading and the notice of meeting in
        # short chunks, and the circular named in the eighth, 2,056 characters in.
        notice = ('NOTICE OF ANNUAL AND SPECIAL MEETING OF SHAREHOLDERS. The annual and special meeting of the '
                  'holders of common shares will be held on Wednesday, May 13, 2026.')
        texts = ['<!-- image -->', '## ALTIUS MINERALS CORPORATION', notice, 'short', 'short', 'short', 'short',
                 "The foregoing matters are set forth in the accompanying Corporation's management information "
                 "circular. " + FILLER]
        self.assertEqual(audit_circular(texts), (True, ''))
        # Past the first 20,000 characters it is still not read.
        late = [notice + ' ' + FILLER * 15, 'the management information circular. ' + FILLER]
        ok, reason = audit_circular(late)
        self.assertFalse(ok)
        self.assertIn('does not call itself', reason)

    def test_an_asx_notice_with_its_explanatory_statement_is_a_circular(self):
        # Mithril's 2025 AGM papers (circular 354, 2026-12-09): never "circular", read by the owner as one.
        # The cover is images and glyph runs; the notice heading comes after them.
        asx = ('## MITHRIL SILVER AND GOLD LIMITED ## NOTICE OF ANNUAL GENERAL MEETING Notice is given that the '
               'Annual General Meeting (AGM or Meeting) of shareholders of Mithril Silver and Gold Limited will be '
               'held on 5 November 2025 at 9.00am (AEDT). The Explanatory Statement to this Notice of Meeting '
               'provides additional information on matters to be considered at the Meeting. The Explanatory '
               'Statement and the Proxy Form are part of this Notice of Meeting. ' + FILLER)
        texts = ['MITHRIL\n<!-- image -->', '## ��� ���', 'glyphs', 'glyphs', 'glyphs',
                 'glyphs', asx]
        self.assertEqual(audit_circular(texts), (True, ''))
        self.assertEqual(read_meeting_facts(texts)['kind'], 'annual')
        # A Canadian notice of meeting alone (no explanatory statement) is still not one.
        alone = ('NOTICE OF ANNUAL GENERAL MEETING OF SHAREHOLDERS. Notice is hereby given that the annual general '
                 'meeting will be held on June 18, 2026. ' + FILLER)
        self.assertFalse(audit_circular([alone])[0])

    def test_an_escaped_ampersand_is_annual_and_special(self):
        # Magma Silver's circular 352: Docling wrote "Annual General &amp; Special Meeting".
        text = ('## NOTICE OF ANNUAL GENERAL &amp; SPECIAL MEETING OF SHAREHOLDERS NOTICE IS HEREBY GIVEN that the '
                'Annual General &amp; Special Meeting (the "Meeting") will be held on Thursday, June 25, 2026. ')
        self.assertEqual(read_meeting_facts([text + FILLER])['kind'], 'annual_special')


class RecordDateTests(SimpleTestCase):
    """The record date as the first 49 processed circulars state it (2026-12-02: 9 read, 46 after)."""

    def test_the_date_before_the_cue(self):
        self.assertEqual(read_record_date(['The directors of the Corporation have fixed November 9, 2026, as the '
                                           'record date (the "Record Date") for the determination of the persons '
                                           'entitled to receive notice of the Meeting.']), date(2026, 11, 9))
        self.assertEqual(read_record_date(['88,749,150 common shares are issued and outstanding as at May 15, 2026 '
                                           '(the "Record Date"). Persons who are registered shareholders at the '
                                           'close of business on the Record Date will be entitled to vote.']),
                         date(2026, 5, 15))

    def test_a_long_sentence(self):
        # Revival's: the date 180 characters after "record date".
        text = ('The record date for the determination of Shareholders entitled to receive notice of, and to vote '
                'at, the Meeting or any adjournments or postponements thereof is September 29, 2026 (the "Record '
                'Date").')
        self.assertEqual(read_record_date([text], date(2026, 11, 18)), date(2026, 9, 29))

    def test_ordinals_written_out(self):
        self.assertEqual(read_record_date(['The directors have determined that all shareholders of record as of '
                                           'the 20th day of May, 2026 will be entitled to vote.']), date(2026, 5, 20))
        self.assertEqual(read_record_date(['Only shareholders of record at the close of business on November 10 th '
                                           ', 2026 (the "Record Date"), will be entitled to vote.']),
                         date(2026, 11, 10))

    def test_the_meeting_day_is_not_the_record_date(self):
        # K2's text gives its meeting day; nothing else in it is a record date.
        texts = ['Only shareholders of record on the close of business on the July 29, 2026, will be entitled to '
                 'have their shares voted at the Meeting.']
        self.assertIsNone(read_record_date(texts, date(2026, 7, 29)))
        self.assertEqual(read_record_date(texts), date(2026, 7, 29))

    def test_close_of_business_needs_the_entitlement(self):
        self.assertEqual(read_record_date(['Persons who are registered shareholders at the close of business on '
                                           'May 20, 2025, will be entitled to receive notice of and vote at the '
                                           'Meeting.'], date(2025, 6, 26)), date(2025, 5, 20))
        self.assertIsNone(read_record_date(['Additional director nominations must be received no later than the '
                                            'close of business on June 3, 2025.']))

    def test_past_the_sixth_chunk(self):
        texts = ['short'] * 8 + [FILLER * 4, 'The board has fixed May 6, 2026 as the record date for the Meeting.']
        self.assertEqual(read_meeting_facts(texts)['record_date'], date(2026, 5, 6))

    def test_a_period_end_is_not_the_meeting(self):
        # Nobel's notice: the meeting stored as December 31, 2025.
        facts = read_meeting_facts(['The Meeting is being held for the following purposes: 1. To receive the '
                                    'audited financial statements for the financial year ended December 31, 2025.',
                                    FILLER, 'The directors have fixed August 28, 2026 as the record date.'])
        self.assertIsNone(facts['meeting_date'])
        self.assertEqual(facts['record_date'], date(2026, 8, 28))

    def test_meeting_past_the_sixth_chunk(self):
        # Scorpio's notice sits past the sixth chunk (2026-12-02).
        texts = ['short'] * 8 + [FILLER * 4, 'NOTICE IS HEREBY GIVEN that the annual general meeting of '
                                             'shareholders will be held on June 9, 2026 at 10:00 a.m.']
        self.assertEqual(read_meeting_facts(texts)['meeting_date'], date(2026, 6, 9))

    def test_meeting_to_take_place(self):
        # Solstice: "is currently scheduled to take place in person at ... on December 17, 2026".
        facts = read_meeting_facts(['The annual general and special meeting (the "Meeting") of the shareholders '
                                    'is currently scheduled to take place in person at 2nd Floor, 510 Burrard '
                                    'Street, Vancouver, British Columbia on December 17, 2026 at 09:00 a.m.'])
        self.assertEqual(facts['meeting_date'], date(2026, 12, 17))

    def test_meeting_in_the_opening_wins(self):
        texts = ['The Meeting will be held on June 18, 2026.'] + ['short'] * 8 + \
                [FILLER * 4, 'The next annual meeting will be held on June 17, 2027.']
        self.assertEqual(read_meeting_facts(texts)['meeting_date'], date(2026, 6, 18))


class PayloadTests(SimpleTestCase):

    def _chunk(self, doc, index=0):
        return SimpleNamespace(chunk_index=index, page_number=None, section_title='', text='text',
                               chroma_id=f'c{index}', document=doc)

    def test_circular_metadata(self):
        doc = SimpleNamespace(id=7, company=SimpleNamespace(name='Circ Gold'), company_id=3,
                              document_type='info_circular', document_date=date(2026, 6, 18),
                              title='Management Information Circular', project_id=None)
        circ = SimpleNamespace(circular_kind='annual', meeting_date=date(2026, 6, 18), meeting_year=2026)
        payload = build_document_payload([self._chunk(doc, 4)], None, {7: {4: 'exec_comp'}}, {7: circ})
        meta = payload['metadatas'][0]
        self.assertEqual(meta['doc_kind'], 'info_circular')
        self.assertEqual(meta['circular_kind'], 'annual')
        self.assertEqual(meta['meeting_year'], 2026)
        self.assertEqual(meta['meeting_date'], '2026-06-18')
        self.assertEqual(meta['section_type'], 'exec_comp')

    def test_plain_document_unchanged(self):
        doc = SimpleNamespace(id=8, company=SimpleNamespace(name='X'), company_id=1, document_type='ni43101',
                              document_date=None, title='Report', project_id=None)
        meta = build_document_payload([self._chunk(doc)])['metadatas'][0]
        self.assertNotIn('doc_kind', meta)


class WorkerDuplicateGroupTests(SimpleTestCase):

    OPENING = ('## NOTICE OF ANNUAL GENERAL MEETING OF SHAREHOLDERS ## Circ Gold Corp. NOTICE IS HEREBY '
               'GIVEN that the annual general meeting of the shareholders will be held on Thursday, June 18, '
               '2026 at 10:00 a.m. at Suite 1500, 625 Howe Street, Vancouver, British Columbia ...')

    def test_a_circular_is_compared_with_circulars_only(self):
        from core.tests_gpu_worker_duplicates import FakeCursor, chunks, worker
        cur = FakeCursor(rows=[{'id': 77, 'text': self.OPENING}])
        self.assertEqual(worker(cur).find_duplicate_document(cur, 10, 'info_circular',
                                                             chunks(n=40, opening=self.OPENING)), 77)
        self.assertEqual(cur.executed[-1][1][1], ['info_circular'])

    def test_a_technical_report_is_not_compared_with_circulars(self):
        from core.tests_gpu_worker_duplicates import FakeCursor, chunks, worker
        cur = FakeCursor(rows=[])
        worker(cur).find_duplicate_document(cur, 10, 'ni43101', chunks())
        self.assertNotIn('info_circular', cur.executed[-1][1][1])


class SearchExclusionTests(SimpleTestCase):

    def _manager(self, company=(42, 'Circ Gold Corp.')):
        from mcp_servers.rag_utils import RAGManager
        mgr = object.__new__(RAGManager)
        mgr.collection = MagicMock()
        mgr.collection.query.return_value = {'documents': [[]], 'metadatas': [[]], 'distances': [[]]}
        mgr._resolve_company_filter = MagicMock(return_value=company)
        mgr._hydrate_bm25_metadata = MagicMock()
        return mgr

    def test_circulars_left_out_of_both_legs_by_default(self):
        mgr = self._manager()
        with patch('mcp_servers.rag_utils.bm25_search_postgres', return_value=[]) as bm25, \
                patch('mcp_servers.rag_utils.rerank_results', return_value=[]):
            mgr.search_documents('base salary of the CEO', filter_company='Circ Gold')
        where = mgr.collection.query.call_args.kwargs['where']
        self.assertEqual(where, {'$and': [{'company_id': 42}, {'document_type': {'$ne': 'info_circular'}}]})
        self.assertEqual(bm25.call_args.kwargs['exclude_document_types'], ['info_circular'])

    def test_no_company_and_no_exclusion(self):
        mgr = self._manager(company=(None, None))
        with patch('mcp_servers.rag_utils.bm25_search_postgres', return_value=[]), \
                patch('mcp_servers.rag_utils.rerank_results', return_value=[]):
            mgr.search_documents('q')
            self.assertEqual(mgr.collection.query.call_args.kwargs['where'],
                             {'document_type': {'$ne': 'info_circular'}})
            mgr.search_documents('q', exclude_document_types=())
            self.assertIsNone(mgr.collection.query.call_args.kwargs['where'])


class ArchiveReasonTests(SimpleTestCase):

    def test_reasons(self):
        from core.models import InformationCircular
        from core.tasks_circulars import archive_reason, backfill_cutoff_for, pipeline_config
        cfg = dict(pipeline_config(), BACKFILL_YEARS=2)
        cutoff = backfill_cutoff_for(TODAY, cfg)
        self.assertEqual(cutoff, date(2024, 11, 1))

        def circ(**kw):
            base = dict(source_url='https://circgold.com/c.pdf', classification_score=80)
            base.update(kw)
            return InformationCircular(**base)

        self.assertIsNone(archive_reason(circ(meeting_date=date(2025, 6, 18), meeting_year=2025), cfg, cutoff))
        self.assertIn('backfill window', archive_reason(circ(meeting_date=date(2024, 6, 18)), cfg, cutoff))
        self.assertIn('backfill window', archive_reason(circ(meeting_year=2023), cfg, cutoff))
        # A year alone is read as a mid-year meeting: 2024 is before a
        # November 2024 cutoff, 2025 inside it.
        self.assertIn('backfill window', archive_reason(circ(meeting_year=2024), cfg, cutoff))
        self.assertIsNone(archive_reason(circ(meeting_year=2025), cfg, cutoff))
        self.assertIn('not readable', archive_reason(circ(), cfg, cutoff))
        self.assertIn('score', archive_reason(circ(meeting_year=2026, classification_score=50), cfg, cutoff))
        self.assertIn('edge', archive_reason(
            circ(meeting_year=2026, source_url='https://www.grsilvermining.com/c.pdf'), cfg, cutoff))


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def _company(name='Circ Gold Corp.', website='https://circgold.com'):
    from core.models import Company
    return Company.objects.create(name=name, is_active=True, website=website)


def _stats():
    return {k: 0 for k in ('crawled', 'candidates', 'new', 'archived', 'queued', 'adopted_jobs', 'gated',
                           'no_page', 'sedar_only', 'missed_cycles', 'unreachable', 'errors')}


class HuntVisitTests(TestCase):

    def test_catalogue_and_schedule(self):
        from core.models import CircularHuntState, CircularPipelineRun, InformationCircular
        from core.tasks_circulars import _hunt_company, backfill_cutoff_for, pipeline_config

        company = _company()
        cands = [
            {'url': 'https://circgold.com/wp-content/uploads/2026/05/circular-2026.pdf',
             'text': 'Notice of Meeting and Information Circular - Annual General Meeting held June 18, 2026',
             'context': 'AGM Materials | Notice of Meeting and Information Circular', 'source_page':
             'https://circgold.com/investors/agm/'},
            {'url': 'https://circgold.com/docs/circular-2023.pdf', 'text': '2023 Management Information Circular',
             'context': '', 'source_page': 'https://circgold.com/investors/agm/'},
            {'url': 'https://circgold.com/docs/proxy-2026.pdf', 'text': 'Form of Proxy', 'context': '',
             'source_page': 'https://circgold.com/investors/agm/'},
        ]

        async def fake_gather(website, known_url='', extra_urls=()):
            return circular_hunter.CrawlResult(candidates=cands, pages_fetched=2,
                                               circulars_url='https://circgold.com/investors/agm/',
                                               reached_site=True)

        cfg = pipeline_config()
        run = CircularPipelineRun.objects.create()
        now = timezone.now()
        with patch.object(circular_hunter, 'gather_circular_candidates', fake_gather), \
                patch.object(circular_hunter, 'is_safe_candidate_url', return_value=True):
            _hunt_company(company, run, cfg, _stats(), now, TODAY, backfill_cutoff_for(TODAY, cfg))

        rows = {c.meeting_year: c for c in InformationCircular.objects.filter(company=company)}
        self.assertEqual(sorted(rows), [2023, 2026])
        self.assertEqual(rows[2026].status, 'discovered')
        self.assertEqual(rows[2026].meeting_date, date(2026, 6, 18))
        self.assertEqual(rows[2023].status, 'archived')
        state = CircularHuntState.objects.get(company=company)
        self.assertEqual(state.hunt_status, 'active')
        self.assertEqual(state.circulars_url, 'https://circgold.com/investors/agm/')
        self.assertEqual((state.meeting_month, state.meeting_day, state.meeting_source), (6, 18, 'circular'))
        self.assertEqual(state.expected_meeting_date, date(2027, 6, 18))
        self.assertEqual(timezone.localtime(state.next_crawl_at).date(), date(2027, 5, 4))


class QueueBacklogTests(TestCase):

    def test_newest_first_and_per_company_cap(self):
        from core.models import CircularPipelineRun, DocumentProcessingJob, InformationCircular
        from core.tasks_circulars import pipeline_config, queue_backlog

        company = _company()
        for year in (2021, 2022, 2023, 2024, 2025, 2026):
            InformationCircular.objects.create(
                company=company, meeting_year=year, source_url=f'https://circgold.com/c{year}.pdf',
                canonical_url=f'https://circgold.com/c{year}.pdf', classification_score=80)
        cfg = dict(pipeline_config(), MAX_QUEUE_PER_COMPANY=4, MAX_QUEUE_PER_RUN=60)
        run = CircularPipelineRun.objects.create(queue_day=True)
        with patch.object(circular_hunter, 'check_circular_candidate', return_value=(True, 1.2, 'ok')):
            created = queue_backlog(run, cfg, _stats())
        self.assertEqual(created, 4)
        queued = sorted(InformationCircular.objects.filter(status='queued').values_list('meeting_year', flat=True))
        self.assertEqual(queued, [2023, 2024, 2025, 2026])
        self.assertEqual(set(DocumentProcessingJob.objects.values_list('document_type', flat=True)),
                         {'info_circular'})


class NewsTriggerAndLearnTests(TestCase):

    def test_trigger_once(self):
        from core.models import CircularHuntState, NewsRelease
        from core.tasks_circulars import apply_news_triggers, pipeline_config

        company = _company()
        NewsRelease.objects.create(company=company, title='Circ Gold Announces Special Meeting of Shareholders',
                                   release_type='corporate', release_date=TODAY - timedelta(days=1),
                                   url='https://circgold.com/news/1')
        now = timezone.now()
        self.assertEqual(apply_news_triggers(now, TODAY, pipeline_config()), 1)
        state = CircularHuntState.objects.get(company=company)
        self.assertEqual(state.trigger_release_date, TODAY - timedelta(days=1))
        self.assertEqual(apply_news_triggers(now, TODAY, pipeline_config()), 0)

    def test_learn_from_news_then_year_end(self):
        from core.models import FinancialHuntState, NewsRelease
        from core.tasks_circulars import learn_meeting

        company = _company()
        FinancialHuntState.objects.create(company=company, fiscal_year_end_month=3, fiscal_year_end_day=31)
        self.assertEqual(learn_meeting(company, TODAY), (9, 15, 'year_end', None))
        NewsRelease.objects.create(company=company, title='Circ Gold Announces Results of Annual General Meeting',
                                   release_type='corporate', release_date=date(2026, 6, 19),
                                   url='https://circgold.com/news/2')
        self.assertEqual(learn_meeting(company, TODAY), (6, 19, 'news', date(2026, 6, 19)))


class FakeCollection:
    def __init__(self):
        self.upserts = []

    def get(self, ids, include=None):
        return {'ids': []}

    def update(self, ids, metadatas):
        raise AssertionError('nothing is in the collection yet')

    def upsert(self, ids, documents, metadatas):
        self.upserts.append((ids, metadatas))


class FinalizeTests(TestCase):

    def _circular(self, company, doc=None, **kw):
        from core.models import InformationCircular
        base = dict(company=company, document=doc, source_url='https://circgold.com/c.pdf',
                    canonical_url='https://circgold.com/c.pdf', status='queued', classification_score=80,
                    meeting_year=2026)
        base.update(kw)
        return InformationCircular.objects.create(**base)

    def _document(self, company, chunks=CHUNKS):
        from core.models import Document, DocumentChunk
        doc = Document.objects.create(company=company, title='circular-2026', document_type='info_circular',
                                      file_url='https://circgold.com/c.pdf')
        for index, title, text in chunks:
            DocumentChunk.objects.create(document=doc, chunk_index=index, section_title=title, text=text,
                                         token_count=len(text.split()), chroma_id=f'circ-{doc.id}-{index}')
        return doc

    def test_finalize(self):
        from core.models import CircularHuntState
        from core.tasks_circulars import finalize_one, pipeline_config

        company = _company()
        CircularHuntState.objects.create(company=company)
        doc = self._document(company)
        circ = self._circular(company, doc)
        collection = FakeCollection()
        self.assertEqual(finalize_one(circ, collection, pipeline_config()), 'finalized')

        circ.refresh_from_db()
        self.assertEqual(circ.status, 'processed')
        self.assertEqual(circ.meeting_date, date(2026, 6, 18))
        self.assertTrue(circ.meeting_date_from_text)
        self.assertEqual(circ.circular_kind, 'annual_special')
        self.assertEqual(circ.record_date, date(2026, 5, 8))
        self.assertEqual(circ.special_business, ['consolidation', 'name_change'])
        self.assertEqual(circ.sections.count(), 7)
        doc.refresh_from_db()
        self.assertTrue(doc.title.startswith('Management Information Circular - 2026 annual and special meeting'))
        self.assertEqual(doc.document_date, date(2026, 6, 18))
        metas = [m for _, ms in collection.upserts for m in ms]
        self.assertEqual(len(metas), len(CHUNKS))
        self.assertEqual({m['doc_kind'] for m in metas}, {'info_circular'})
        self.assertEqual(metas[4]['section_type'], 'exec_comp')
        state = CircularHuntState.objects.get(company=company)
        self.assertEqual((state.meeting_month, state.meeting_day), (6, 18))

    def test_not_a_circular_is_held_not_deleted(self):
        from core.tasks_circulars import HELD_MESSAGE_PREFIX, finalize_one, pipeline_config

        company = _company()
        doc = self._document(company, chunks=[(0, 'FORM OF PROXY', 'Form of proxy for the annual general '
                                                                  'meeting. ' + FILLER)])
        circ = self._circular(company, doc)
        self.assertEqual(finalize_one(circ, None, pipeline_config()), 'held')
        circ.refresh_from_db()
        self.assertEqual(circ.status, 'rejected')
        self.assertTrue(circ.error_message.startswith(HELD_MESSAGE_PREFIX))
        self.assertEqual(circ.document_id, doc.id)

    def test_second_address_of_the_same_document_is_archived(self):
        from core.tasks_circulars import SAME_DOCUMENT_PREFIX, _link_document

        company = _company()
        doc = self._document(company)
        first = self._circular(company, doc)
        second = self._circular(company, None, source_url='https://www.circgold.com/c.pdf',
                                canonical_url='https://www.circgold.com/c.pdf')
        self.assertFalse(_link_document(second, doc.id))
        second.refresh_from_db()
        self.assertEqual(second.status, 'archived')
        self.assertEqual(second.error_message, f'{SAME_DOCUMENT_PREFIX}{first.id} at another address')


class RequeueRetryTests(TestCase):
    """A requeued job keeps its first created_at; its queued_at is set to the
    moment it went back to pending, which the GPU orchestrator's 48-hour rule
    reads, so it is not overdue at once and does not start a droplet on a day
    with no batch. The automatic retry budget is left alone (2026-12-09; the
    revive had counted as a retry since 2026-12-08)."""

    def old_job(self, **fields):
        from core.models import DocumentProcessingJob
        job = DocumentProcessingJob.objects.create(**fields)
        long_ago = timezone.now() - timedelta(days=90)
        DocumentProcessingJob.objects.filter(pk=job.pk).update(created_at=long_ago, queued_at=long_ago)
        return job

    def test_a_revived_circular_job_is_queued_now(self):
        from core.models import InformationCircular
        from core.tasks_circulars import requeue_circular

        company = _company()
        job = self.old_job(url='https://circgold.com/c.pdf', document_type='info_circular', status='completed')
        circ = InformationCircular.objects.create(
            company=company, processing_job=job, source_url=job.url, canonical_url=job.url, status='rejected',
            classification_score=80, meeting_year=2026)
        with patch('core.tasks_circulars._chroma_collection', return_value=None):
            out = requeue_circular(circ)
        job.refresh_from_db()
        self.assertEqual((out['job_status'], job.status, job.retry_count), ('pending', 'pending', 0))
        self.assertLess(timezone.now() - job.queued_at, timedelta(minutes=1))
        self.assertGreater(timezone.now() - job.created_at, timedelta(days=89))

    def test_a_revived_financial_job_is_queued_now(self):
        from core.models import FinancialDocument
        from core.tasks_financials import requeue_financial_document

        company = _company()
        url = 'https://circgold.com/fs-q1.pdf'
        job = self.old_job(url=url, document_type='financial_statement', status='failed', retry_count=1)
        fd = FinancialDocument.objects.create(company=company, source_url=url, canonical_url=url,
                                              doc_kind='interim_fs', status='failed', classification_score=85,
                                              processing_job=job)
        requeue_financial_document(fd)
        job.refresh_from_db()
        self.assertEqual((job.status, job.retry_count), ('pending', 1))
        self.assertLess(timezone.now() - job.queued_at, timedelta(minutes=1))

    def test_a_transient_retry_is_queued_now_and_counted(self):
        from core.models import DocumentProcessingJob
        from core.tasks import requeue_transient_document_failures

        job = self.old_job(url='https://circgold.com/slow.pdf', document_type='ni43101', status='failed',
                           error_message='Download failed: Read timed out')
        DocumentProcessingJob.objects.filter(pk=job.pk).update(completed_at=timezone.now() - timedelta(days=1))
        self.assertEqual(requeue_transient_document_failures(timezone.now()), 1)
        job.refresh_from_db()
        self.assertEqual((job.status, job.retry_count), ('pending', 1))
        self.assertLess(timezone.now() - job.queued_at, timedelta(minutes=1))

    def test_requeue_failed_jobs_queues_now(self):
        from io import StringIO

        from django.core.management import call_command

        job = self.old_job(url='https://circgold.com/fixed.pdf', document_type='ni43101', status='failed',
                           error_message='URL blocked: host not in allowlist')
        out = StringIO()
        call_command('requeue_failed_jobs', stdout=out)
        job.refresh_from_db()
        self.assertEqual((job.status, job.retry_count), ('pending', 0))
        self.assertLess(timezone.now() - job.queued_at, timedelta(minutes=1))
        self.assertIn('next batch', out.getvalue())
        self.assertNotIn('will create a GPU droplet', out.getvalue())
