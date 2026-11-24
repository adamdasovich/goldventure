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
stratégique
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
