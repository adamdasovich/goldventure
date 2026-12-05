"""The Adjective Assay (core/adjective_assay.py, views/adjective_assay.py;
the "Socrates Personality Layer" doc, section 5)."""
from datetime import date
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from core import adjective_assay as aa

FILLER = ("The program will continue through the winter season with two drill rigs on site and the crews "
          "housed at the camp. ") * 30

RELEASE = (
    "VANCOUVER, British Columbia, November 25, 2026 - Tier One Silver Inc. (TSXV: TSLV) (the \"Company\") "
    "reports results from its Curibaya project, including 12.1 m at 5.6% Cu and 21 g/t Ag from 70 m.\n\n"
    "These exceptional results confirm a world-class system. The Company is poised to grow.\n\n"
    + FILLER + "\n\n"
    "Hole From (m) To (m) Length (m) Cu (%) Ag (g/t)\n"
    "PFS-002 70.0 82.1 12.1 5.6 21\n"
    "PFS-001 30.0 48.2 18.2 1.1 3\n\n"
    "Samples were analysed by ALS Canada Ltd. in Vancouver. QA/QC included blanks, duplicates and standards.\n\n"
    "Qualified Person\n\nJane Doe, P.Geo., a Qualified Person as defined by NI 43-101, has reviewed and approved "
    "the technical information in this release, which she calls outstanding and exceptional.\n\n"
    "About Tier One Silver\n\n"
    "Tier One Silver is an exceptional, world-class explorer with an unprecedented portfolio.\n\n"
    "For further information, contact Jane Doe at info@example.com.\n\n"
    "Neither the TSX Venture Exchange nor its Regulation Services Provider accepts responsibility for the "
    "adequacy or accuracy of this release.\n\n"
    "Forward-Looking Statements\n\nThe Company will become a world-class producer and is poised to rival "
    "anyone; these statements are exceptional and undervalued."
)
NAMES = ['Tier One Silver Inc.', 'Tier One Silver', 'Curibaya']


def labels(result):
    return sorted(h.label for h in result.hits)


class CleanTests(SimpleTestCase):
    def test_boilerplate_is_left_out_and_the_qp_paragraph_kept_apart(self):
        c = aa.clean(RELEASE)
        self.assertNotIn('Forward-Looking', c.body)
        self.assertNotIn('will become', c.body)
        self.assertNotIn('unprecedented portfolio', c.body)   # the About text after its heading
        self.assertNotIn('info@example.com', c.body)
        self.assertNotIn('Regulation Services Provider', c.body)
        self.assertNotIn('has reviewed and approved', c.body)
        self.assertIn('has reviewed and approved', c.qp)
        self.assertIn('These exceptional results', c.body)
        # Past a third of the text the About heading ends the release.
        self.assertGreaterEqual(c.dropped.get('about', 0), 6)
        self.assertEqual(c.dropped.get('qp'), 2)   # the heading and its line


class AssayTests(SimpleTestCase):
    def test_hits_evidence_and_score(self):
        r = aa.assay(RELEASE, 'Tier One Silver Reports Exceptional Results', NAMES)
        # The name is never a hit, in the headline or the body; the About,
        # QP and forward-looking paragraphs score nothing.
        self.assertEqual(labels(r), ['exceptional', 'exceptional', 'poised to', 'world-class'])
        head = [h for h in r.hits if h.where == 'headline']
        self.assertEqual(len(head), 1)
        self.assertEqual(head[0].weight, 2.0)
        # Within 12 words of "21 g/t ... 70 m" in the paragraph before? No: the
        # body's hits sit in their own paragraph, 12+ words from a figure.
        self.assertTrue(r.qp)
        self.assertEqual(r.lab, 'ALS Canada')
        self.assertTrue(r.qaqc)
        self.assertEqual(r.table_rows, 2)
        # The lead's four (12.1 m, 5.6%, 21 g/t, 70 m); the table's bare
        # numbers are its two rows.
        self.assertEqual(r.figures, 4)
        self.assertAlmostEqual(r.score, 100 * r.promotion / (r.promotion + r.evidence))

    def test_a_hit_near_a_figure_counts_half(self):
        text = "The hole returned an exceptional 12.1 m at 5.6% Cu from surface. " + FILLER
        r = aa.assay(text)
        hit = [h for h in r.hits if h.label == 'exceptional'][0]
        self.assertTrue(hit.backed)
        self.assertEqual(hit.weight, 0.5)

    def test_outstanding_as_a_count_is_not_praise(self):
        text = ("There are 61,311,423 shares issued and outstanding, and 2,000,000 options outstanding. "
                "The outstanding balance of the loan is due. The results were outstanding. ") + FILLER
        r = aa.assay(text)
        self.assertEqual(labels(r), ['outstanding'])

    def test_a_project_name_is_not_a_hit(self):
        text = "Drilling at the Casino project and the Exceptional Lake property continues. " + FILLER
        r = aa.assay(text, names=['Casino', 'Exceptional Lake'])
        self.assertEqual(r.hits, [])
        # Neither promotion nor evidence: no score at all.
        self.assertIsNone(r.score)

    def test_the_release_s_own_short_name_is_masked(self):
        text = ('Tier One Silver Inc. ("Tier One" or the "Company") reports. Tier One is drilling. '
                'The project is world-class. ') + FILLER
        r = aa.assay(text, names=['Tier One Silver Inc.'], min_points=0)
        self.assertEqual(labels(r), ['world-class'])
        self.assertEqual(aa.defined_short_names(text, ['Tier One Silver Inc.']), ['Tier One'])
        # "the Company" is never a name to mask, nor a term not in the name.
        self.assertEqual(aa.defined_short_names('Acme Gold Corp. ("Tier One")', ['Acme Gold Corp.']), [])

    def test_the_mask_keeps_offsets(self):
        text = "Tier One Silver said: an exceptional result."
        masked = aa.mask_names(text, ['Tier One Silver'])
        self.assertEqual(len(masked), len(text))
        self.assertEqual(masked.index('exceptional'), text.index('exceptional'))

    def test_too_little_to_count_has_no_score(self):
        # A management release: one superlative in a biography, no figure.
        text = "Ms. Doe brings world-class experience to the board. " + FILLER
        r = aa.assay(text)
        self.assertEqual(labels(r), ['world-class'])
        self.assertIsNone(r.score)
        self.assertEqual(r.reason, 'thin')
        self.assertEqual(aa.assay(text, min_points=0).score, 100.0)

    def test_will_become_only_with_a_claim(self):
        text = ("Denison will become the operator. Mr. Sprott will become a new Control Person. "
                "We believe the district will become a leading lithium camp, and Athena will become another "
                "Canadian mining success story. ") + FILLER
        self.assertEqual(labels(aa.assay(text)), ['will become', 'will become'])

    def test_a_short_text_has_no_score(self):
        r = aa.assay("A short notice of 12 m at 1 g/t.")
        self.assertIsNone(r.score)
        self.assertEqual(r.reason, 'short')

    def test_banned_phrases_are_value_claims(self):
        text = ("The company believes its shares are undervalued, with a price target well above today's. "
                "Hole TM25-186X was drilled at a risk-free interest rate assumption of 3%. " + FILLER)
        found = aa.assay(text).hits
        self.assertIn('undervalued', [h.label for h in found])
        self.assertTrue(any(h.group == 'value' and h.text.lower() == 'price target' for h in found))
        # Left out after the replay: a hole number, the Black-Scholes rate.
        self.assertFalse(any(h.text.lower() in ('186x', 'risk-free') for h in found))


class BandTests(SimpleTestCase):
    def test_bands(self):
        cuts = (5.0, 12.0, 25.0)
        self.assertIsNone(aa.band_for(None, cuts))
        self.assertEqual(aa.band_for(0, cuts), 0)
        self.assertEqual(aa.band_for(5.0, cuts), 0)
        self.assertEqual(aa.band_for(5.1, cuts), 1)
        self.assertEqual(aa.band_for(12.0, cuts), 1)
        self.assertEqual(aa.band_for(20, cuts), 2)
        self.assertEqual(aa.band_for(80, cuts), 3)

    def test_band_info_without_bands_is_none(self):
        self.assertIsNone(aa.band_info(10, cuts=()))
        self.assertEqual(aa.band_info(30, cuts=(5, 12, 25)),
                         {'score': 30, 'band': 3, 'label': 'Ore grade', 'pos': 0.767})
        # A zero sits at the start of the first segment; another version's
        # score is not shown.
        self.assertEqual(aa.band_info(0, cuts=(5, 12, 25))['pos'], 0.0)
        # As on file: the 50th percentile is 0.
        self.assertEqual(aa.band_info(0, cuts=(0.0, 1.69, 12.5))['pos'], 0.0)
        self.assertIsNone(aa.band_info(10, cuts=(5, 12, 25), version=aa.VERSION + 1))


class StoredTests(TestCase):
    def setUp(self):
        cache.clear()
        from core.models import Company, NewsRelease
        self.company = Company.objects.create(name='Tier One Silver Inc.', ticker_symbol='TSLV', exchange='tsxv',
                                              is_active=True)
        self.release = NewsRelease.objects.create(
            company=self.company, title='Tier One Silver Reports Exceptional Results', release_date=date(2026, 11, 25),
            release_type='drill_results', url='https://example.com/r1', full_text=RELEASE, body_status='stored')

    def test_the_sweep_scores_a_release_once(self):
        with mock.patch.object(aa, '_scorable', return_value=True):
            counts = aa.score_rows()
        self.assertEqual(counts['scored'], 1)
        self.release.refresh_from_db()
        self.assertEqual(self.release.assay_version, aa.VERSION)
        self.assertIsNotNone(self.release.assay_score)
        with mock.patch.object(aa, '_scorable', return_value=True):
            self.assertEqual(aa.score_rows()['rows'], 0)

    def test_a_text_not_read_as_a_release_is_marked_and_not_scored(self):
        with mock.patch.object(aa, '_scorable', return_value=False):
            aa.score_rows()
        self.release.refresh_from_db()
        self.assertEqual(self.release.assay_version, aa.VERSION)
        self.assertIsNone(self.release.assay_score)

    def test_the_receipt_lists_each_hit_in_its_sentence(self):
        from rest_framework.test import APIClient
        with mock.patch.object(aa, 'cutoffs', return_value=(5.0, 12.0, 25.0)):
            got = APIClient().get(f'/api/news-releases/{self.release.id}/assay/')
        self.assertEqual(got.status_code, 200)
        data = got.json()
        self.assertTrue(data['scored'])
        self.assertEqual(data['band']['band'], aa.band_for(data['score'], (5.0, 12.0, 25.0)))
        self.assertTrue(data['hits'])
        for h in data['hits']:
            s, e = h['at']
            if h['label'] in ('exceptional', 'world-class', 'poised to'):
                self.assertEqual(h['sentence'][s:e].lower(), h['label'])
        self.assertTrue(data['qualified_person'])
        self.assertEqual(data['lab'], 'ALS Canada')

    def test_a_rejected_release_has_no_receipt(self):
        from rest_framework.test import APIClient
        self.release.body_status = 'rejected'
        self.release.save(update_fields=['body_status'])
        self.assertEqual(APIClient().get(f'/api/news-releases/{self.release.id}/assay/').status_code, 404)
