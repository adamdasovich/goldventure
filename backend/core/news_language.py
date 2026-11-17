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
""".split()) - {'tranche'}

# French words that also turn up in English headlines as names.
_WEAK = frozenset('le la les de du des et sur son sa un au en à par est ressources métaux projet'.split())

_ENGLISH = frozenset("""
the of and to at in for with on from its announces announce reports provides
completes closes appoints results drilling intersects intercepts receives
commences update updates private placement project property gold silver
copper files signs acquires agreement begins starts confirms expands
""".split()) - {'placement', 'project'}

_WORD = re.compile(r"[a-zàâçéèêëîïôûùüÿœ]+")


def is_french_title(title: str) -> bool:
    words = _WORD.findall((title or '').lower())
    if len(words) < 4:
        return False
    if any(w in _ENGLISH for w in words):
        return False
    strong = sum(1 for w in words if w in _STRONG)
    weak = sum(1 for w in words if w in _WEAK)
    return strong >= 1 and strong + weak >= 3
