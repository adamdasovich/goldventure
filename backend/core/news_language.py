"""Is a release headline French?

Quebec issuers publish each release twice, and a crawl of a bilingual site
returns both: on 2026-11-17 some 67 French headlines sat beside their English
twins (Renforth 26, Niobay 19, TomaGold 9), each one a second row, a second
summary and sometimes a second flag for the same release. The platform is
English (owner, 2026-11-17): the scrape save paths skip a French headline.

Deliberately strict. A headline counts as French only when it carries a word
that is French and nothing else, at least three French words in all, and not
one common English headline word; "La Ronge", "Val-d'Or", "Lac du Bonnet" and
a bilingual headline holding both versions all stay.

2026-11-24: a history crawl of Midland stored ten French headlines this let
through, and three older ones were on file. "Gold", "Silver" and "Copper"
no longer mark a headline English (they are in the partner's name: "Midland
et Probe Gold recommencent des travaux ..."), an elided article (l', d',
qu') counts as a French word ("annonce l'octroi d'options"), and the verbs
those headlines turn on were added. Replayed over the 24,803 distinct
headlines on file that day: 13 more read as French, each of them French,
and none went the other way.
"""
import re

# French, and not an English word or a usual part of a place or company name.
_STRONG = frozenset("""
annonce annoncent nomme nomination résultats résultat clôture cloture société
privé privée débute propriété aurifère aurifères nouvelle nouvelles nouveaux
obtient conclut rapporte recoupe financement actionnaires assemblée une pour
dans avec aux leur également réalise reçoit acquiert entente minière minières
découverte teneurs mètres dépôt changement jour sujet mise été ses ont vers
plusieurs intervalles auprès compte tenu deuxième première premier tranche
identifie identifient découvre découvrent recommence recommencent complète
complètent optionne octroi conseil travaux minéralisations accréditives
intersecte débutent commencent entreprend augmente élection administrateurs
stratégique intercepte interceptent mètre jusqu
""".split()) - {'tranche'}

# French words that also turn up in English headlines as names.
_WEAK = frozenset('le la les de du des et sur son sa un au en à par est ressources métaux projet'.split())

_ENGLISH = frozenset("""
the of and to at in for with on from its announces announce reports provides
completes closes appoints results drilling intersects intercepts receives
commences update updates private placement project property
files signs acquires agreement begins starts confirms expands
""".split()) - {'placement', 'project'}

_LETTERS = 'a-zàâçéèêëîïôûùüÿœ'
_WORD = re.compile(rf"[{_LETTERS}]+")
# l'octroi, d'options, qu'elle: the article or particle, not the word after it.
_ELISION = re.compile(rf"(?<![{_LETTERS}])(?:l|d|qu|s|n|j)[’'](?=[{_LETTERS}])")


def is_french_title(title: str) -> bool:
    lowered = (title or '').lower()
    words = _WORD.findall(lowered)
    if len(words) < 4:
        return False
    if any(w in _ENGLISH for w in words):
        return False
    strong = sum(1 for w in words if w in _STRONG)
    weak = sum(1 for w in words if w in _WEAK) + len(_ELISION.findall(lowered))
    return strong >= 1 and strong + weak >= 3


# German (2026-12-02, the owner: "do as much as you can"). First Mining posts
# German versions of some releases on its English listing ("First Mining gibt
# Finanzergebnisse ... bekannt", "First Mining erhält die Genehmigung der
# Umweltverträglichkeitsprüfung"), each stored as a release of its own. Same
# shape as the French rule: a word that is German and nothing else, three
# German words in all, and not one common English headline word.
_DE_STRONG = frozenset("""
gibt bekannt erhält erhalt genehmigung finanzergebnisse ergebnisse ergebnis bohrungen
bohrprogramm bohrergebnisse schließt schliesst ernennt meldet abschluss privatplatzierung
unternehmen aktionäre hauptversammlung über für mit beginnt entdeckt erweitert liefert
veröffentlicht berichtet quartal geschäftsjahr jahres umweltverträglichkeitsprüfung
explorationsprogramm mineralressourcenschätzung durchschnittlich gehalte meter
""".split()) - {'meter'}
_DE_WEAK = frozenset('der die das und von im zu zur zum auf aus bei des den dem ein eine einer'.split())
_DE_LETTERS = 'a-zäöüß'
_DE_WORD = re.compile(rf"[{_DE_LETTERS}]+")


def is_german_title(title: str) -> bool:
    lowered = (title or '').lower()
    words = _DE_WORD.findall(lowered)
    if len(words) < 4:
        return False
    if any(w in _ENGLISH for w in words):
        return False
    strong = sum(1 for w in words if w in _DE_STRONG)
    weak = sum(1 for w in words if w in _DE_WEAK)
    return strong >= 1 and strong + weak >= 3


def is_not_english_title(title: str) -> bool:
    """A French or German twin of a release: not stored (the platform is English)."""
    return is_french_title(title) or is_german_title(title)
