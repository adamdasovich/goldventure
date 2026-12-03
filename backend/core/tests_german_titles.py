"""A German twin of a release is not stored, as a French one is not (core.news_language,
2026-12-02). The seven German headlines on file that day all read German; English
headlines, including ones with German place or company names, do not."""
from django.test import SimpleTestCase

from core.news_language import is_german_title, is_not_english_title

GERMAN = [
    'First Mining erhält die Genehmigung der Umweltverträglichkeitsprüfung auf Provinzebene für das Goldprojekt Springpole',
    'First Mining gibt Finanzergebnisse und operative Highlights des zweiten Quartals 2024 bekannt',
    'First Mining gibt Ernennung von neuem Chief Operating Officer bekannt',
    'Klondike Gold gibt Empfang von Geldern aus Gold-Royalty-Zahlungen und der Ausübung von Warrants bekannt',
]
ENGLISH = [
    'First Mining Receives Provincial Environmental Assessment Approval for the Springpole Gold Project',
    'Klondike Gold Announces Receipt of Funds from Gold Royalty Payments and Warrant Exercises',
    'Mit Mining Drills 12 Metres at Gold Mountain',
    'Kupfer Resources Mit Project Update',
    'Die Hard Gold Closes Private Placement',
]


class GermanTitleTests(SimpleTestCase):
    def test_german_headlines(self):
        for t in GERMAN:
            self.assertTrue(is_german_title(t), t)
            self.assertTrue(is_not_english_title(t), t)

    def test_english_headlines(self):
        for t in ENGLISH:
            self.assertFalse(is_german_title(t), t)
            self.assertFalse(is_not_english_title(t), t)

    def test_french_still_caught(self):
        self.assertTrue(is_not_english_title('Midland annonce une première clôture d’un placement privé, pour un montant 2,4M$'))
