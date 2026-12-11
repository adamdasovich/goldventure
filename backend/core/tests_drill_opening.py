"""Jev's headline-and-opening question for drill-typed releases
(core/drill_opening.py, 2026-12-11) and its place in the drill gate."""

from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase

from core import drill_opening
from core import drill_results as dr
from core.models import Company, NewsRelease


class _R:
    def __init__(self, jev="drill_results", p=0.2, opening=None):
        self.title, self.full_text = "Bluff Continues to Expand the Gold Zone", "Bluff drilled 5 g/t Au over 10 m."
        self.jev_release_type, self.jev_reports_result, self.jev_signals = jev, p, None
        self.jev_drill_opening = opening


class GateTests(SimpleTestCase):
    def test_the_opening_lets_a_drill_release_through(self):
        self.assertEqual(dr.results_gate(_R(), 0.5), "plan_or_notice")
        self.assertEqual(dr.results_gate(_R(opening=0.3), 0.5), "plan_or_notice")
        self.assertEqual(dr.results_gate(_R(opening=0.97), 0.5), "")
        # Only a drill-typed release; the headline's own pass stands as before.
        self.assertEqual(dr.results_gate(_R(jev="resource", opening=0.97), 0.5), "plan_or_notice")
        self.assertEqual(dr.results_gate(_R(p=0.9), 0.5), "")

    def test_the_opening_is_the_texts_start(self):
        self.assertEqual(drill_opening.opening("  " + "x" * 2000), "x" * drill_opening.OPENING_CHARS)
        self.assertEqual(drill_opening.opening(None), "")


def _answer(score):
    return SimpleNamespace(answers={"drill_results_now": SimpleNamespace(noul=score)})


class CatchUpTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Northern Bluff Resources", status="public", exchange="tsxv",
                                              ticker_symbol="NBR")

    def _release(self, title, **kw):
        defaults = dict(company=self.company, title=title, release_date=date(2026, 12, 1),
                        url=f"https://bluff.example/{title[:10]}", full_text="Bluff drilled 5 g/t Au over 10 m.",
                        jev_release_type="drill_results", jev_reports_result=0.2)
        defaults.update(kw)
        return NewsRelease.objects.create(**defaults)

    @mock.patch("core.drill_opening.questions", return_value={})
    @mock.patch("core.jev.breaker_open", return_value=False)
    @mock.patch("core.jev.is_enabled", return_value=True)
    def test_due_releases_are_asked_once_and_written(self, *_):
        due = self._release("Bluff Continues to Expand")
        self._release("Bluff Intersects 5 g/t Au", jev_reports_result=0.9)            # the headline passed
        self._release("Bluff Commences Drilling", jev_release_type="corporate")       # not drill-typed
        self._release("Bluff Expands the Zone", full_text="")                        # no text yet
        self._release("Bluff Extends the Zone", jev_drill_opening=0.1)               # asked already
        with mock.patch("core.jev.ask", return_value=_answer(0.93)) as ask:
            out = drill_opening.catch_up(limit=10)
        self.assertEqual(ask.call_count, 1)
        state = ask.call_args[0][0]
        self.assertEqual((state["headline"], state["opening"]), (due.title, due.full_text))
        self.assertEqual(out, {"due_seen": 1, "asked": 1, "answered": 1, "at_half_or_more": 1})
        due.refresh_from_db()
        self.assertEqual(due.jev_drill_opening, 0.93)
        with mock.patch("core.jev.ask") as ask:
            drill_opening.catch_up(limit=10)
        ask.assert_not_called()

    @mock.patch("core.drill_opening.questions", return_value={})
    @mock.patch("core.jev.breaker_open", return_value=False)
    @mock.patch("core.jev.is_enabled", return_value=True)
    def test_no_answer_leaves_the_row_to_ask_again(self, *_):
        due = self._release("Bluff Continues to Expand")
        with mock.patch("core.jev.ask", return_value=None):
            out = drill_opening.catch_up(limit=10, apply=True)
        self.assertEqual(out["answered"], 0)
        due.refresh_from_db()
        self.assertIsNone(due.jev_drill_opening)

    def test_jev_off_asks_nothing(self):
        self._release("Bluff Continues to Expand")
        with mock.patch("core.jev.is_enabled", return_value=False), mock.patch("core.jev.ask") as ask:
            self.assertEqual(drill_opening.catch_up(), {"skipped": "jev disabled"})
        ask.assert_not_called()
