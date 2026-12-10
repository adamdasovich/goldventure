"""
The US trading symbol read from a company's own releases
(core/us_listing.py, 2026-12-09).

What these hold in place, each a form met in the production trial of that
day (407 listed companies, 332 read): a symbol counts only from the line of
listings that holds the company's own home ticker; a partner's listings are
never taken; the forms releases write (pipes, brackets, the symbol first,
an exchange the list does not name); two releases before anything is
published; a consolidation's twenty-day "D" symbol never; an editor's symbol
kept.
"""

from datetime import date, timedelta

from django.test import SimpleTestCase, TestCase

from core import us_listing as ul

R = ul.Reading


class ReadingTests(SimpleTestCase):
    def read(self, text, ticker):
        return ul.readings(text, ticker)

    def test_brackets_one_after_another(self):
        text = "1911 Gold Corporation (TSXV: AUMB) (OTCQX: AUMBF) (FRA: 2KY) is pleased"
        self.assertEqual(self.read(text, "AUMB"), [R("otcqx", "AUMBF")])

    def test_a_frankfurt_symbol_between_them_does_not_cut_the_line(self):
        text = "(TSX-V: PGZ | FSE: 2EU | OTCQB: PGZFF)"
        self.assertEqual(self.read(text, "PGZ"), [R("otcqb", "PGZFF")])

    def test_the_home_ticker_with_its_suffix_on_file(self):
        self.assertEqual(self.read("(TSXV: AUMB; OTCQX: AUMBF)", "AUMB.V"), [R("otcqx", "AUMBF")])

    def test_one_symbol_on_two_exchanges(self):
        self.assertEqual(self.read("Silvercorp Metals Inc. (TSX | NYSE American: SVM)", "SVM"),
                         [R("nyse_american", "SVM")])
        self.assertEqual(self.read("Vista Gold Corp. (NYSE American and TSX: VGZ)", "VGZ"),
                         [R("nyse_american", "VGZ")])

    def test_the_symbol_written_first(self):
        self.assertEqual(self.read("Harvest Gold Corp. (HVG:TSX.V; HVGDF:OTCMKTS)", "HVG"),
                         [R("otc", "HVGDF")])
        self.assertEqual(self.read("Avino (ASM: TSX/NYSE American, GV6: FSE) is", "ASM"),
                         [R("nyse_american", "ASM")])
        # Mixed: the home listing symbol-first, the US one label-first.
        self.assertEqual(self.read("Aztec Minerals Corp. (AZT: TSX-V, OTCQB: AZZTF)", "AZT"),
                         [R("otcqb", "AZZTF")])

    def test_an_exchange_the_list_does_not_name(self):
        text = "Koryx Copper S.A. (TSXV:KRY) (NSX:KYX) (OTCQX:KRYXF)"
        self.assertEqual(self.read(text, "KRY"), [R("otcqx", "KRYXF")])

    def test_a_label_before_the_line_does_not_swallow_it(self):
        self.assertEqual(self.read("NEWS RELEASE: TSXV: OUR | OTCQB: OURFF", "OUR"),
                         [R("otcqb", "OURFF")])

    def test_another_issuers_listings_are_not_ours(self):
        text = "Ours Corp. (TSXV: OUR) and Partner Corp. (TSXV: PPP; OTCQB: PPPPF) signed"
        self.assertEqual(self.read(text, "OUR"), [])
        self.assertEqual(self.read(text, "PPP"), [R("otcqb", "PPPPF")])
        # A director's past employer, as in Karus's releases.
        text = "past CEO of Vizsla Copper Corp. (TSXV: VCU) and Western Copper (TSX: WRN) (NYSE American: WRN)"
        self.assertEqual(self.read(text, "KARU"), [])

    def test_words_that_are_not_listings(self):
        self.assertEqual(ul.tokens("listed on NYSE American LLC and OTC Markets Group Inc."), [])
        self.assertEqual(self.read("(TSXV: OUR) trades on the OTC: US market", "OUR"), [])

    def test_an_otc_symbol_has_four_or_five_letters(self):
        self.assertEqual(self.read("(TSXV: OUR) (OTCQB: OU)", "OUR"), [])
        self.assertEqual(self.read("(TSX: BNKR) (OTCQB: BHLL)", "BNKR"), [R("otcqb", "BHLL")])

    def test_two_us_symbols_in_one_line_say_nothing(self):
        self.assertEqual(self.read("(TSXV: OUR) (OTCQB: OURFF) (OTCQX: OTHRF)", "OUR"), [])

    def test_otcid_is_a_us_market(self):
        # 2026-12-10. OTC Markets' tier of 2025-07-01, in the forms releases
        # write it. Until then "OTCID" read as an exchange the list does not
        # name and the line stated no US listing: Apex Resources had no
        # symbol on file.
        self.assertEqual(self.read("Apex Resources Inc. (TSXV: APX, OTCID: SLMLF) is pleased", "APX"),
                         [R("otcid", "SLMLF")])
        self.assertEqual(self.read("Canstar Resources Inc. (TSXV: ROX; OTCID: CSRNF) (“Canstar”)", "ROX"),
                         [R("otcid", "CSRNF")])
        self.assertEqual(self.read("Norsemont Mining Inc. (CSE:NOM)(OTCID:NRRSF)(FWB:LXZ1)", "NOM"),
                         [R("otcid", "NRRSF")])
        self.assertEqual(self.read("(TSX-V: LME | OTCID: LMEFF | FSE: 5YD)", "LME"), [R("otcid", "LMEFF")])
        self.assertEqual(self.read("(TSXV: OUR) (OTCID Basic Market: OURFF)", "OUR"), [R("otcid", "OURFF")])
        self.assertEqual(ul.label("otcid"), "OTCID")
        self.assertIn("otcid", ul.OTC_MARKETS)
        # OTC Markets' own boilerplate names the tier with no symbol: nothing.
        text = "(TSXV: OUR) ... the OTCQX Best Market, OTCQB Venture Market, OTCID Basic Market and Pink Limited Market."
        self.assertEqual(self.read(text, "OUR"), [])
        # A symbol of the wrong shape is not taken under it either.
        self.assertEqual(self.read("(TSXV: OUR) (OTCID: OU)", "OUR"), [])


class DecideTests(SimpleTestCase):
    D = date(2026, 12, 1)

    def rows(self, *lines):
        return [(self.D - timedelta(days=30 * i), text) for i, text in enumerate(lines)]

    def test_two_releases_are_needed(self):
        one = ul.decide(self.rows("X (TSXV: OUR) (OTCQB: OURFF)", "X (TSXV: OUR)"), "OUR")
        self.assertFalse(one.found)
        self.assertIn("one release only", one.reason)
        two = ul.decide(self.rows("X (TSXV: OUR) (OTCQB: OURFF)", "X (TSXV: OUR) (OTCQB: OURFF)"), "OUR")
        self.assertEqual((two.symbol, two.market, two.releases, two.seen_on),
                         ("OURFF", "otcqb", 2, self.D))

    def test_the_newest_symbol_and_the_newest_tier(self):
        v = ul.decide(self.rows(
            "X (TSXV: NEW) (OTCQX: NEWCF)",
            "X (TSXV: NEW) (OTCQB: NEWCF)",
            "X (TSXV: NEW) (OTCQB: OLDCF)",
            "X (TSXV: NEW) (OTCQB: OLDCF)",
            "X (TSXV: NEW) (OTCQB: OLDCF)",
        ), "NEW")
        self.assertEqual((v.symbol, v.market, v.releases), ("NEWCF", "otcqx", 2))
        self.assertEqual(v.others, (("OLDCF", 3),))

    def test_one_release_counts_once_under_its_best_tier(self):
        v = ul.decide(self.rows(
            "X (TSXV: OUR) (OTCQB: OURFF) ... TSXV: OUR | OTC: OURFF",
            "X (TSXV: OUR) (OTC Pink: OURFF)",
        ), "OUR")
        self.assertEqual((v.symbol, v.market, v.releases), ("OURFF", "otcqb", 2))

    def test_a_plain_otc_does_not_undo_a_named_tier(self):
        # Rua Gold's form: the tier in most releases, the plain label in some.
        v = ul.decide(self.rows(
            "X (TSXV: OUR) (OTC: OURFF)",
            "X (TSXV: OUR) (OTCQB: OURFF)",
            "X (TSXV: OUR) (OTCQB: OURFF)",
        ), "OUR")
        self.assertEqual((v.symbol, v.market, v.releases, v.seen_on), ("OURFF", "otcqb", 3, self.D))
        # The newest named tier, not the best one: a move down is still read.
        v = ul.decide(self.rows(
            "X (TSXV: OUR) (OTC: OURFF)",
            "X (TSXV: OUR) (OTC Pink: OURFF)",
            "X (TSXV: OUR) (OTCQX: OURFF)",
        ), "OUR")
        self.assertEqual(v.market, "pink")
        # A named tier in the newest release is taken as it is.
        v = ul.decide(self.rows(
            "X (TSXV: OUR) (OTC Pink: OURFF)",
            "X (TSXV: OUR) (OTCQB: OURFF)",
        ), "OUR")
        self.assertEqual(v.market, "pink")
        # Plain throughout, or a tier named only long ago: plain.
        v = ul.decide(self.rows("X (TSXV: OUR) (OTC: OURFF)", "X (TSXV: OUR) (OTC: OURFF)"), "OUR")
        self.assertEqual(v.market, "otc")
        old = ["X (TSXV: OUR) (OTC: OURFF)"] * ul.TIER_STATEMENTS + ["X (TSXV: OUR) (OTCQB: OURFF)"]
        self.assertEqual(ul.decide(self.rows(*old), "OUR").market, "otc")

    def test_three_plain_statements_in_a_row_drop_the_tier(self):
        # 2026-12-09: the look-back is three statements. Prismo Metals wrote
        # OTCQB to July and the plain label in its three releases since, and
        # read OTCQB with a look-back of six; Yahoo names its symbol Pink.
        plain, qb, qx = ("X (TSXV: OUR) (OTC: OURFF)", "X (TSXV: OUR) (OTCQB: OURFF)",
                         "X (TSXV: OUR) (OTCQX: OURFF)")
        self.assertEqual(ul.TIER_STATEMENTS, 3)
        prismo = [plain, plain, plain, qb, qb, qb, qb, qb]
        self.assertEqual(ul.decide(self.rows(*prismo), "OUR").market, "otc")
        # McFarlane Lake's form: the tier is the third newest statement.
        mcfarlane = [plain, plain, qb, plain, plain, plain, qb, qb]
        self.assertEqual(ul.decide(self.rows(*mcfarlane), "OUR").market, "otcqb")
        # Two statements, the tier named in the older one: it stands.
        self.assertEqual(ul.decide(self.rows(plain, qx), "OUR").market, "otcqx")

    def test_a_statement_is_a_release_not_a_day(self):
        # San Lorenzo: two releases on one day and the one before, all with
        # the plain label, are three statements; the OTCQB before them is not
        # looked back to.
        plain, qb = "X (TSXV: OUR) (OTC: OURFF)", "X (TSXV: OUR) (OTCQB: OURFF)"
        day = self.D
        rows = [(day, plain), (day, plain + " again"), (day - timedelta(days=29), plain),
                (day - timedelta(days=38), qb), (day - timedelta(days=73), qb)]
        self.assertEqual(ul.decide(rows, "OUR").market, "otc")
        # Counted by day the same releases would read OTCQB: one fewer plain
        # statement and the tier is back in reach.
        self.assertEqual(ul.decide(rows[1:], "OUR").market, "otcqb")
        # Two releases of the newest day that disagree: the named tier is read.
        self.assertEqual(ul.decide([(day, plain), (day, qb), (day - timedelta(days=5), plain)], "OUR").market,
                         "otcqb")

    def test_otcid_as_a_companys_tier(self):
        otcid, qb, pink, plain = ("X (TSXV: OUR) (OTCID: OURFF)", "X (TSXV: OUR) (OTCQB: OURFF)",
                                  "X (TSXV: OUR) (OTC Pink: OURFF)", "X (TSXV: OUR) (OTC: OURFF)")
        # Apex: every release says OTCID.
        v = ul.decide(self.rows(otcid, otcid, otcid), "OUR")
        self.assertEqual((v.symbol, v.market, v.releases), ("OURFF", "otcid", 3))
        # Canstar: OTC Pink before, OTCID in every release since.
        self.assertEqual(ul.decide(self.rows(otcid, otcid, pink, pink), "OUR").market, "otcid")
        # Oreterra: OTCID in most, OTCQB in the newest: the newest stands.
        self.assertEqual(ul.decide(self.rows(qb, otcid, otcid, otcid), "OUR").market, "otcqb")
        # A plain "OTC" after it does not undo it (the look-back of three).
        self.assertEqual(ul.decide(self.rows(plain, otcid, otcid), "OUR").market, "otcid")
        # Strike Point: a heading that still says OTCQB over a dateline that
        # says OTCID. One release counts once, under the label US_MARKETS
        # names first, so it reads OTCQB until the heading follows.
        both = "TSX.V: OUR | OTCQB: OURFF ... Our Corp. (TSXV: OUR) (OTCID: OURFF) is pleased"
        self.assertEqual(ul.decide(self.rows(both, both, both), "OUR").market, "otcqb")
        self.assertLess(list(ul.US_MARKETS).index("otcqb"), list(ul.US_MARKETS).index("otcid"))
        self.assertLess(list(ul.US_MARKETS).index("otcid"), list(ul.US_MARKETS).index("pink"))

    def test_a_consolidations_temporary_symbol_is_never_taken(self):
        lines = ["X (TSXV: APGO) (OTCQB: APGOD)", "X (TSXV: APGO) (OTCQB: APGOD)",
                 "X (TSXV: APGO) (OTCQB: APGOF)", "X (TSXV: APGO) (OTCQB: APGOF)"]
        v = ul.decide(self.rows(*lines), "APGO")
        self.assertEqual((v.symbol, v.releases), ("APGOF", 2))
        only = ul.decide(self.rows(*lines[:2]), "APGO")
        self.assertFalse(only.found)
        self.assertIn("temporary", only.reason)

    def test_a_symbol_the_releases_stopped_stating_is_not_taken(self):
        old = self.D - timedelta(days=500)
        v = ul.decide([
            (self.D, "X (TSXV: OUR) announces"),
            (old, "X (TSXV: OUR) (OTCQB: OURFF)"),
            (old - timedelta(days=20), "X (TSXV: OUR) (OTCQB: OURFF)"),
        ], "OUR")
        self.assertFalse(v.found)
        self.assertIn("listing lines run to", v.reason)

    def test_no_listing_line_at_all(self):
        v = ul.decide(self.rows("A release with no listings.", "Another."), "OUR")
        self.assertEqual((v.found, v.reason, v.listing_releases), (False, "no listing line", 0))


class RefreshTests(TestCase):
    def setUp(self):
        from core.models import Company, NewsRelease
        self.today = date(2026, 12, 9)
        self.co = Company.objects.create(name="Our Gold", status="public", is_active=True,
                                         ticker_symbol="OUR", exchange="tsxv")
        for i in range(3):
            NewsRelease.objects.create(
                company=self.co, title=f"Our Gold drills {i}", url=f"https://our.test/{i}",
                release_date=self.today - timedelta(days=10 * (i + 1)),
                full_text="Vancouver - Our Gold Corp. (TSXV: OUR) (OTCQB: OURFF) is pleased to report.")

    def reload(self):
        self.co.refresh_from_db()
        return self.co

    def test_a_dry_run_writes_nothing_and_apply_writes_the_symbol(self):
        report = ul.refresh(apply=False, today=self.today)
        self.assertEqual((report["read"], report["found"], len(report["set"])), (1, 1, 1))
        self.assertEqual(self.reload().us_symbol, "")
        ul.refresh(apply=True, today=self.today)
        co = self.reload()
        self.assertEqual((co.us_symbol, co.us_market, co.us_symbol_source), ("OURFF", "otcqb", "release"))
        self.assertEqual(co.us_symbol_seen_on, self.today - timedelta(days=10))
        self.assertIsNotNone(co.us_symbol_checked_at)
        # A second run has nothing to set.
        again = ul.refresh(apply=True, today=self.today)
        self.assertEqual((len(again["set"]), len(again["changed"])), (0, 0))

    def test_an_editors_symbol_is_kept(self):
        from core.models import Company
        Company.objects.filter(pk=self.co.pk).update(us_symbol="HANDF", us_market="otcqx",
                                                     us_symbol_source="admin")
        report = ul.refresh(apply=True, today=self.today)
        self.assertEqual(report["kept_admin"], 1)
        self.assertEqual(self.reload().us_symbol, "HANDF")

    def test_a_symbol_is_cleared_only_when_the_listing_lines_went_on_without_it(self):
        from core.models import Company, NewsRelease
        Company.objects.filter(pk=self.co.pk).update(us_symbol="OURFF", us_market="otcqb",
                                                     us_symbol_source="release")
        # Releases without text say nothing: the symbol stays.
        NewsRelease.objects.filter(company=self.co).update(full_text="")
        ul.refresh(apply=True, today=self.today)
        self.assertEqual(self.reload().us_symbol, "OURFF")
        # The listing line goes on for over a year without it: cleared.
        NewsRelease.objects.filter(company=self.co).delete()
        for i, (days, text) in enumerate([
            (5, "Our Gold Corp. (TSXV: OUR) reports."),
            (450, "Our Gold Corp. (TSXV: OUR) (OTCQB: OURFF) reports."),
            (470, "Our Gold Corp. (TSXV: OUR) (OTCQB: OURFF) reports."),
        ]):
            NewsRelease.objects.create(company=self.co, title=f"t{i}", url=f"https://our.test/n{i}",
                                       release_date=self.today - timedelta(days=days), full_text=text)
        report = ul.refresh(apply=True, today=self.today)
        self.assertEqual(len(report["cleared"]), 1)
        self.assertEqual(self.reload().us_symbol, "")

    def test_a_us_home_exchange_is_left_alone(self):
        from core.models import Company
        Company.objects.filter(pk=self.co.pk).update(exchange="nyse_american")
        report = ul.refresh(apply=True, today=self.today)
        self.assertEqual(report["found"], 0)
        self.assertEqual(self.reload().us_symbol, "")


class TaskTests(SimpleTestCase):
    """The weekly wrapper (core/tasks_us_listing.py): it applies the read,
    returns counts, and drops the cached pages of the companies it moved for
    and of no other."""

    REPORT = {
        'read': 400, 'found': 330, 'kept_admin': 2,
        'set': [(7, 'New Co', '', '', 'NEWCF', 'otcqb', 3)],
        'changed': [(9, 'Tier Co', 'TIERF', 'otc', 'TIERF', 'otcqb', 12)],
        'cleared': [(11, 'Gone Co', 'GONEF', 'GONEF last stated 2025-01-01, listing lines run to 2026-12-01')],
        'one_release': [(13, 'One Co', 'ONECF stated in one release only')],
        'conflicts': [],
    }

    def run_task(self, report):
        from unittest.mock import patch
        from core import tasks_us_listing as tasks
        with patch('core.us_listing.refresh', return_value=report) as refresh, \
                patch('core.frontend_cache.revalidate_companies', return_value={}) as revalidate, \
                patch('core.frontend_cache.summary', return_value='ok'):
            out = tasks.refresh_us_symbols_task()
        return out, refresh, revalidate

    def test_it_applies_and_revalidates_only_what_moved(self):
        out, refresh, revalidate = self.run_task(self.REPORT)
        refresh.assert_called_once_with(apply=True)
        revalidate.assert_called_once_with([7, 9, 11])
        self.assertEqual(out, {'read': 400, 'found': 330, 'kept_admin': 2, 'set': 1, 'changed': 1,
                               'cleared': 1, 'one_release': 1, 'conflicts': 0})

    def test_a_quiet_week_revalidates_nothing(self):
        quiet = {**self.REPORT, 'set': [], 'changed': [], 'cleared': []}
        out, _refresh, revalidate = self.run_task(quiet)
        revalidate.assert_not_called()
        self.assertEqual((out['set'], out['changed'], out['cleared']), (0, 0, 0))

    def test_a_failed_revalidation_does_not_fail_the_task(self):
        from unittest.mock import patch
        from core import tasks_us_listing as tasks
        with patch('core.us_listing.refresh', return_value=self.REPORT), \
                patch('core.frontend_cache.revalidate_companies', side_effect=RuntimeError('down')):
            out = tasks.refresh_us_symbols_task()
        self.assertEqual(out['changed'], 1)
