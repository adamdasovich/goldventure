"""
A release page that is the site's template with nothing in it: the headline,
its date and the company's "About" paragraph (news_bodies.template_stub, in
_weak_refusal). Adyton's rebuilt site keeps such a page for each release
before April 2025; 23 of them were stored as the releases' text on
2026-11-26. No database, no network.
"""

from types import SimpleNamespace

from django.test import SimpleTestCase

from core.news_bodies import _weak_refusal, reads_like_release, template_stub

COMPANY = 'Adyton Resources'
TITLE = 'Adyton Mobilizes Drone Survey Team To Feni Island'
ABOUT = (
    "ABOUT ADYTON RESOURCES CORPORATION Adyton Resources Corporation is focused on the development of gold and "
    "copper resources in world class mineral jurisdictions. It currently has a portfolio of highly prospective "
    "mineral exploration projects in Papua New Guinea on which it is exploring to expand its identified gold "
    "Inferred and Indicated Mineral Resources and expand on its recent significant copper drill intercepts on the "
    "100% owned Feni Island project. The Company's mineral exploration projects are located on the Pacific Ring of "
    "Fire on easy to access island locations which hosts several globally significant copper and gold deposits "
    "including the Lihir gold mine and Panguna copper/gold mine on Bougainville Island, both neighboring projects "
    "to the Company's Feni Island project.")
# The text the body fetch stored for release 11162.
STUB = f"ANNOUNCEMENT {TITLE} October 30, 2024 Stay Informed {ABOUT}"
BODY = (
    "Brisbane, Australia - Adyton Resources Corporation is pleased to announce that a drone survey team has "
    "mobilized to Feni Island to fly high-resolution magnetics over the Kabang and Matakan targets ahead of the "
    "next drill campaign. The survey will cover 42 square kilometres and is expected to take three weeks. ")


def release(title=TITLE, company=COMPANY):
    return SimpleNamespace(title=title, company_id=1, company=SimpleNamespace(name=company))


class TemplateStubTests(SimpleTestCase):
    def test_adytons_stub_is_refused(self):
        self.assertFalse(reads_like_release(STUB))
        self.assertTrue(template_stub(TITLE, COMPANY, STUB))
        self.assertIn('About paragraph', _weak_refusal(release(), STUB))

    def test_a_headline_stored_in_capitals_is_the_same_headline(self):
        self.assertTrue(template_stub(TITLE.upper(), COMPANY, STUB))

    def test_the_release_before_its_about_paragraph_is_kept(self):
        text = f"ANNOUNCEMENT {TITLE} October 30, 2024 {BODY}{ABOUT}"
        self.assertFalse(template_stub(TITLE, COMPANY, text))
        self.assertEqual(_weak_refusal(release(), text), '')

    def test_a_short_notice_is_kept(self):
        notice = ("Adyton Resources Corporation has granted 1,200,000 stock options to directors and officers at an "
                  "exercise price of $0.25 for five years.")
        text = f"{TITLE} October 30, 2024 {notice} {ABOUT}"
        self.assertFalse(template_stub(TITLE, COMPANY, text))

    def test_an_about_link_before_the_headline_is_a_menu(self):
        text = f"Home About Adyton Projects News Contact {TITLE} October 30, 2024 {BODY}"
        self.assertFalse(template_stub(TITLE, COMPANY, text))

    def test_without_the_headline_or_the_paragraph_it_is_not_this_test(self):
        self.assertFalse(template_stub('Adyton Reports Gold Intercepts at Gameta', COMPANY, STUB))
        self.assertFalse(template_stub(TITLE, COMPANY, f"{TITLE} October 30, 2024 Stay Informed {'x ' * 300}"))

    def test_a_stub_with_its_subscribe_form_left_in(self):
        text = (f"{TITLE} October 30, 2024 Stay Informed Subscribe for News Updates First Name Last Name "
                f"Email Address {ABOUT}")
        self.assertTrue(template_stub(TITLE, COMPANY, text))

    def test_about_the_company_counts_too(self):
        text = f"{TITLE} October 30, 2024 Stay Informed About the Company {ABOUT[40:]}"
        self.assertTrue(template_stub(TITLE, COMPANY, text))
