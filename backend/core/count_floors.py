"""
Counts typed into emails and other backend copy, as floors that stay true
while the database grows: the backend's copy of `frontend/lib/countFloors.ts`.

The SEO plan of 2026-12-09 had prose counts read from one place; the frontend
did it the same day, and its test reads `frontend/` only. The welcome emails
still said "500+ profiles" with 423 companies on file. Templates take the
figure from here (`EmailService.send_welcome_email` passes `floors`), and
`core/tests_count_floors.py` fails when these differ from the frontend's or a
template types a floor of its own.

Raise a floor in both files at once, and only when the live figure has passed
the next round number for good.
"""

FLOORS = {
    'companies': '400+',
    'news_releases': '25,000+',
    'documents': '5,000+',
    'glossary_terms': '100+',
}
