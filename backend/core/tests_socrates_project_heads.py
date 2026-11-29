"""find_projects by a project's leading word (2026-11-28). No database.

"Storm's mineral reserve" named Aston Bay's Storm Copper project and found
nothing: the matcher wanted the whole name. The leading word now counts
when written capitalised, when it starts exactly one active project's name
and is not an ordinary word.
"""
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from core import socrates_context

TABLE = [
    (1, 10, 'Storm Copper Project'),
    (2, 20, 'Eagle Gold Mine'),
    (3, 30, 'Kraaipan Gold Project'),
    (4, 31, 'Kraaipan Project'),
    (5, 40, 'Rogue Project'),
    (6, 50, 'Golden Summit'),
    (7, 60, 'Freegold Mountain'),
    (8, 70, 'Diamba Sud Gold Project'),
    (9, 80, 'Newmont Lake'),
]


class ProjectHeadTests(SimpleTestCase):
    def setUp(self):
        cache.delete('socrates-ctx-project-heads')
        patcher = mock.patch.object(socrates_context, '_project_table', return_value=TABLE)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(cache.delete, 'socrates-ctx-project-heads')

    def find(self, text):
        return socrates_context.find_projects(text, [])

    def test_the_leading_word_capitalised(self):
        self.assertEqual(self.find("What is Storm's mineral reserve?"), [(1, 10)])
        self.assertEqual(self.find("Is the Rogue PEA still current?"), [(5, 40)])

    def test_not_lower_case(self):
        self.assertEqual(self.find("a storm delayed the drill program"), [])

    def test_not_a_stop_word_or_a_shared_word(self):
        self.assertEqual(self.find("How is Eagle doing?"), [])
        self.assertEqual(self.find("Golden results this week"), [])
        self.assertEqual(self.find("Who holds Kraaipan?"), [])

    def test_the_whole_name_still_matches_first(self):
        self.assertEqual(self.find("the kraaipan gold project and Storm"), [(3, 30), (1, 10)])

    def test_part_of_another_proper_name(self):
        self.assertEqual(self.find("What did Freegold Ventures report?"), [])
        self.assertEqual(self.find("How is Silver Storm doing?"), [])
        self.assertEqual(self.find("Is Freegold Mountain drilling?"), [(7, 60)])

    def test_a_possessive_before_it_and_its_own_second_word(self):
        self.assertEqual(self.find("What does Fortuna's Diamba Sud study assume?"), [(8, 70)])
        self.assertEqual(self.find("What did the Storm Copper PFS say?"), [(1, 10)])

    def test_majors_and_camps_are_not_projects(self):
        self.assertEqual(self.find("Which juniors might Newmont buy?"), [])
