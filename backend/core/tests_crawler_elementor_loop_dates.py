"""An Elementor loop item whose date is a text widget of its own (2026-11-29, Blue Lagoon). No database.

Each row of Blue Lagoon's /news/ is a loop item with a text-editor widget
holding only "Sep 8, 2026", a heading widget with the headline and a "PDF"
button. The loop reader took dates from a second heading or a <time> only, so
every row came back undated, and a link elsewhere on the page that dated the
same PDF from its own words ("Blue Lagoon news release dated September 8,
2026") replaced the stored headline.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc


def loop_item(*widgets):
    return BeautifulSoup('<div data-elementor-type="loop-item" class="e-loop-item">' + ''.join(widgets) + '</div>',
                         'html.parser').select_one('.e-loop-item')


def text_widget(text):
    return ('<div class="elementor-element elementor-widget elementor-widget-text-editor">'
            f'<div class="elementor-widget-container">\t\t\t\t{text}\t\t\t\t</div></div>')


HEADING = ('<div class="elementor-widget elementor-widget-heading"><div class="elementor-widget-container">'
           '<h3 class="elementor-heading-title">Blue Lagoon To Start Drilling At It&#8217;s Dome Mountain Gold Project'
           '</h3></div></div>')
BUTTON = ('<div class="elementor-widget elementor-widget-button"><a class="elementor-button elementor-button-link" '
          'href="https://bluelagoonresources.com/wp-content/uploads/2026/09/BLLG-_Phase-One-drilling-2026-Sept-8-2026_Final.pdf">'
          '<span class="elementor-button-text">PDF</span></a></div>')


class ElementorWidgetDateTests(SimpleTestCase):
    def test_a_text_widget_that_is_only_the_date(self):
        self.assertEqual(wc._elementor_widget_date(loop_item(text_widget('Sep 8, 2026'), HEADING, BUTTON)), '2026-09-08')

    def test_a_widget_of_words_is_not_a_date(self):
        excerpt = text_widget('Drilling starts September 8, 2026 at the Dome Mountain mine with two rigs')
        self.assertIsNone(wc._elementor_widget_date(loop_item(excerpt, HEADING, BUTTON)))
        self.assertIsNone(wc._elementor_widget_date(loop_item(HEADING, BUTTON)))

    def test_two_widgets_with_other_dates_say_nothing(self):
        item = loop_item(text_widget('Sep 8, 2026'), text_widget('Oct 1, 2026'), HEADING)
        self.assertIsNone(wc._elementor_widget_date(item))
        same = loop_item(text_widget('Sep 8, 2026'), text_widget('September 8, 2026'), HEADING)
        self.assertEqual(wc._elementor_widget_date(same), '2026-09-08')
