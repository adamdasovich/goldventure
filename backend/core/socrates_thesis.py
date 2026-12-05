"""
Cross-Examine My Thesis (2026-12-05; the "Socrates Personality Layer" doc,
claude.ai/artifact/1NQ9tW7oi5SEHNcRKsHrHb, section 7, "after the first five"
4 of 7). The reader states why they are looking at a company and Socrates
answers with what the filings add to those reasons: the existing
Cross-examine pointed at the reader's reasons instead of his last answer.
"The Confession Booth" is a nickname for copy only, never the button.

What lives here:

1. Detection. A message that reads as a thesis ("I'm thinking of buying X
   because...", "I'm looking at X because...", the profile button's
   prefill, "my thesis on X is...") about exactly one company is answered
   in mode ``thesis``: the user turn is stored with it, the turn context
   carries ``claude_integration.socrates.THESIS_DIRECTIVE``, and like a
   cross-examination it gets no closing line and no counter-question
   (socrates_wit leaves any non-empty mode alone). The Agora lists mode ''
   only, so a thesis is never listed there.

2. The three screen flags (the doc's "Moderation"): an allegation about a
   person, a personal amount (an account such as "my RRSP", a position
   size, money the reader put in), and a named third party (someone the
   reader names who is not on the platform's record: "my broker Dave
   Smith", "Rick Rule said", an @handle). Read off the reader's questions
   in every dialogue, not only theses, by ``privacy_flags``. Any of them
   keeps a dialogue off the public page: the editor's queue shows the flag
   and its Publish is refused (socrates_publishing.refusal).

3. The answer-time guards (the doc's "Guardrails"): a reason that alleges
   wrongdoing is not repeated or answered, and the reader's own money is
   never repeated. The directive says so for every thesis, and
   ``turn_notes`` adds a line naming which of the two the message holds.

4. The public page (the doc's "Private and public"): a thesis dialogue's
   heading is "A thesis on {company}, cross-examined", and the reader's
   reasons (the text of every thesis turn) are shown only when the owner
   switched ``SocratesDialogue.thesis_reasons_public`` on ("Show my reasons
   if published").

Everything is regular expressions over the stored text: no model call.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence

THESIS_MODE = 'thesis'

# The profile button's prefill (frontend/lib/socrates.ts THESIS_PREFILL):
# "I'm looking at {company} because ".
_OPENING = (
    r"\b(?:i['’]?m|i\s+am|im|i['’]?ve\s+been|i\s+have\s+been|we['’]?re|we\s+are)\s+"
    r"(?:(?:really|seriously|now)\s+)?"
    r"(?:thinking\s+(?:of|about)\s+(?:buying|investing\s+in|adding|getting\s+into|picking\s+up|taking\s+a\s+position\s+in)"
    r"|looking\s+(?:at|into)"
    r"|considering(?:\s+(?:buying|investing\s+in|adding))?"
    r"|bullish\s+on"
    r"|interested\s+in(?:\s+buying)?"
    r"|keen\s+on"
    r"|eyeing"
    r"|(?:planning|going|about)\s+(?:to|on)\s+(?:buy|buying|invest\s+in|investing\s+in|add|adding)"
    r"|buying|accumulating|adding)\b"
    r"|\bi\s+(?:want|plan|intend|would\s+like)\s+to\s+(?:buy|invest\s+in|add)\b"
    r"|\bi\s+(?:like|bought|own|hold|added)\b"
)
_OPENING_RE = re.compile(_OPENING, re.I)
# The reasons: "because ...", or the word thesis itself ("my thesis on X
# is ...", "my investment thesis: ..."). At least three words after it.
_BECAUSE_RE = re.compile(r"\b(?:because|since|as\s+i\s+think|for\s+(?:these|three|two|a\s+few)\s+reasons)\b", re.I)
_THESIS_WORD_RE = re.compile(r"\bmy\s+(?:investment\s+|bull(?:ish)?\s+)?(?:thesis|case|reasons?)\b", re.I)
MIN_REASON_WORDS = 3


def reads_as_thesis(message: str) -> bool:
    """The message states the reader's own reasons for looking at a
    company: an opening ("I'm thinking of buying", "I'm looking at") with
    "because" after it and at least three words of reasons, or "my thesis"
    with three words after it."""
    text = message or ''
    m = _THESIS_WORD_RE.search(text)
    if m and len(re.findall(r"[A-Za-z0-9$%.]+", text[m.end():])) >= MIN_REASON_WORDS:
        return True
    opening = _OPENING_RE.search(text)
    if not opening:
        return False
    because = _BECAUSE_RE.search(text, opening.end())
    if not because:
        return False
    return len(re.findall(r"[A-Za-z0-9$%.]+", text[because.end():])) >= MIN_REASON_WORDS


def thesis_company(message: str, scoped=None):
    """The one company a thesis is about (the scope and the companies the
    message names must come to one), or None."""
    from core.socrates_wit import the_one_company
    return the_one_company(message, scoped)


def mode_for(message: str, mode: str, company=None) -> str:
    """The mode a question is answered in. A request's own mode wins (the
    Cross-examine button, the Saturday re-ask); a plain question that reads
    as a thesis about one company becomes ``thesis``. Never raises."""
    if mode:
        return mode
    try:
        if reads_as_thesis(message) and thesis_company(message, company) is not None:
            return THESIS_MODE
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception('[SOCRATES THESIS] mode_for failed')
    return mode


# --------------------------------------------------------------------------
# The three flags
# --------------------------------------------------------------------------

# Wrongdoing. Not "insider trading" (the platform's own subject: "is there
# insider trading activity" is a plain question), not "manipulation" alone,
# not "corruption" (a jurisdiction's, in a thesis about country risk).
_WRONGDOING = (
    r"crook(?:s|ed)?|fraud(?:s|ster|sters|ulent)?|defraud\w*|scam(?:s|mer|mers|ming|my)?"
    r"|con\s+(?:man|men|artist|artists)|criminals?|thie(?:f|ves)|steal(?:s|ing)?|stole|stolen"
    r"|liars?|lied\s+(?:to|about)|lying\s+(?:to|about)|embezzl\w*|ponzi|launder\w*|brib(?:e|es|ed|ery|ing)"
    r"|swindl\w*|grifters?|cheat(?:s|ed|ing)?|ripp(?:ed|ing)\s+(?:us\s+|investors\s+|shareholders\s+)?off"
    r"|rip[- ]?off|shady|dodgy|sleaz\w*|crooks|pump(?:ing|ed)?\s*(?:and|&|n|-n-)\s*dump\w*"
    r"|cook(?:s|ed|ing)?\s+the\s+books|fleec\w*|bilk\w*|robb(?:ed|ing)\s+(?:us|investors|shareholders)"
    r"|dishonest|corrupt\s+(?:ceo|cfo|management|insiders?|director|chairman|founder|promoter)"
)
_WRONGDOING_RE = re.compile(r"\b(?:" + _WRONGDOING + r")\b", re.I)
# Who: a role, a pronoun for a person, or a person's name next to the word.
_PERSON_REF_RE = re.compile(
    r"\b(?:ceo|cfo|coo|cto|chair(?:man|woman|person)?|president|vice[- ]president|vp|directors?|founders?"
    r"|management|managers?|insiders?|promoters?|executives?|officers?|board|boss|owners?|he|she|him|her|his"
    r"|they|them|guys?|man|woman|people\s+(?:behind|running)|team)\b",
    re.I,
)
_NAME_RE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b")


def _sentences(text: str) -> List[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text or '') if s.strip()]


def allegations(text: str) -> List[str]:
    """Sentences of ``text`` that allege wrongdoing by a person: a
    wrongdoing word and, in the same sentence, a role, a pronoun for a
    person or a person's name ("Is New Found Gold a scam?" is about a
    company and does not count)."""
    out = []
    for sentence in _sentences(text):
        if not _WRONGDOING_RE.search(sentence):
            continue
        if _PERSON_REF_RE.search(sentence) or any(
                _a_persons_name(m.group(0)) for m in _NAME_RE.finditer(sentence)):
            out.append(sentence.strip())
    return out


_ACCOUNTS = (
    r"rrsps?|tfsas?|resps?|rrifs?|liras?|fhsas?|401\s?\(?k\)?|ira|roth(?:\s+ira)?|pension|retirement(?:\s+(?:savings|fund|account|money))?"
    r"|savings|life\s+savings|nest\s+egg|inheritance|mortgage|margin(?:\s+account)?|brokerage\s+account|trading\s+account"
    r"|kids['’]?\s+(?:education|college)\s+fund"
)
_MONEY = (
    r"(?:(?:c|us|ca|a)?\$\s?\d[\d,]*(?:\.\d+)?\s*(?:k|m|mm|thousand|million|grand)?"
    r"|\d[\d,]*(?:\.\d+)?\s*(?:k|grand|thousand|million)\s*(?:dollars?|bucks)?"
    r"|\d[\d,]*(?:\.\d+)?\s*(?:dollars|bucks)"
    r"|\d[\d,]*(?:\.\d+)?\s*(?:shares|units|warrants)"
    r"|\d+(?:\.\d+)?\s*%\s+of\s+(?:my|our))"
)
_PERSONAL_RES = [
    re.compile(r"\bmy\s+(?:" + _ACCOUNTS + r")\b", re.I),
    # Not "my position" alone, which is also an opinion ("my position is
    # that the grade carries it").
    re.compile(r"\b(?:position\s+siz(?:e|ing)|my\s+(?:cost\s+basis|average\s+(?:cost|price)|avg\s+(?:cost|price)"
               r"|entry\s+price|stake|holdings?|(?:whole|entire|full|current|small|large|big|starter)\s+position"
               r"|position\s+(?:in|of)\b))", re.I),
    # "I own 50,000 shares", "I put $10k into it", "I'm down $3,000".
    re.compile(
        r"\b(?:i|we)\s*(?:['’]ve|\s+have|\s+had|['’]m|\s+am)?\s*(?:own|have|hold|holding|bought|buy|put|invested|added|sank|lost|made|am\s+down|am\s+up|down|up|in\s+for)\b"
        r"[^.?!\n]{0,40}?" + _MONEY,
        re.I,
    ),
    # "$20k in it", "10,000 shares of it".
    re.compile(_MONEY + r"\s+(?:in|into|of)\s+(?:it|this|them|the\s+stock|the\s+shares|my\s+account)\b", re.I),
    re.compile(r"\d+(?:\.\d+)?\s*%\s+of\s+my\s+(?:portfolio|account|net\s+worth|savings|money)\b", re.I),
]


def personal_amounts(text: str) -> List[str]:
    """What in ``text`` is about the reader's own money: an account named
    as theirs ("my RRSP"), a position, or an amount they hold or put in."""
    found = []
    for rx in _PERSONAL_RES:
        found.extend(m.group(0).strip() for m in rx.finditer(text or ''))
    return found


_RELATIONS = (
    r"broker|advisor|adviser|planner|friend|buddy|pal|brother|sister|wife|husband|partner|girlfriend|boyfriend"
    r"|dad|father|mom|mum|mother|son|daughter|uncle|aunt|cousin|colleague|co-?worker|neighbou?r|boss|accountant"
    r"|banker|grandfather|grandmother|grandpa|grandma|nephew|niece|in-law|father-in-law|brother-in-law"
)
_NAME = r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?"
_THIRD_PARTY_RES = [
    # "my broker Dave Smith", "my friend, Joe" (the name with its capital).
    re.compile(r"\bmy\s+(?:" + _RELATIONS + r")\b,?\s+(?-i:" + _NAME + r")", re.I),
    # "Dave Smith, my broker".
    re.compile(r"(?-i:\b" + _NAME + r"),?\s+(?:who\s+is\s+)?my\s+(?:" + _RELATIONS + r")\b", re.I),
    # "a guy named Joe", "a poster called GoldBug".
    re.compile(r"\b(?:a|some|this|one)\s+(?:guy|man|woman|person|poster|user|trader|analyst|newsletter(?:\s+writer)?)\s+(?:named|called)\s+\S+", re.I),
    # An @handle.
    re.compile(r"(?<![\w.])@[A-Za-z_][A-Za-z0-9_]{2,}"),
]
# "Rick Rule said", "Dave Smith on CEO.ca": a person's name (a given name
# first, so "Agnico Eagle said" is a company) with a verb of saying,
# recommending or holding, or a forum, after it. Checked against the
# platform's record before it counts (``named_third_parties``).
_NAME_CUE_RE = re.compile(
    r"(?<![A-Za-z])([A-Z][a-z]+(?:\s+(?:[A-Z]\.|[A-Z][a-z]+|Mc[A-Z][a-z]+|O['’][A-Z][a-z]+|(?:van|von|de|da|del|la|le)\s+[A-Z][a-z]+)){1,2})"
    r"(?:['’]s\s+(?:newsletter|letter|fund|picks?|portfolio|channel|podcast|tweet|post|call)"
    r"|,?\s+(?:said|says|told\s+(?:me|us)|recommended|recommends|thinks|likes|loves|is\s+buying|bought|buys"
    r"|owns|holds|is\s+in\b|is\s+long|pumped|pumps|touted|touts|tipped|mentioned|wrote|tweeted|posted|called\s+it|picked"
    r"|on\s+(?:ceo\.ca|stockhouse|reddit|twitter|x\b|youtube|discord|telegram|substack|the\s+podcast)))"
)
# Given names, so that a capitalised pair with a verb after it is taken for
# a person only when it opens with one ("Agnico Eagle said", "Rio Tinto
# bought" are companies). Common English, French and Italian given names,
# and those of the sector's best-known commentators.
_GIVEN_NAMES = frozenset("""
aaron adam adrian al alan albert alex alexander alexandra alice alison allan amanda amy andre andrea andrew
andy angela ann anna anne anthony antoine art arthur barbara barry ben benjamin bernard bert beth betty bill
blake bob bobby brad bradley brandon brenda brent brett brian bruce bryan carl carlos carol caroline catherine
chad charles charlie chris christian christine christopher chuck claire claude colin connor craig dale dan dana
daniel danny darren dave david dean debbie dennis derek diana diane dominic don donald doug douglas drew
duncan dustin dylan ed eddie edward elaine elizabeth emily emma eric erik ethan evan frank francois frederic
gary gavin gene geoff geoffrey george gerald glen glenn gordon graham grant greg gregory guy harry heather
helen henry ian jack jacob jacques james jamie jane janet jared jason jay jean jeff jeffrey jennifer jeremy
jerry jesse jessica jill jim jimmy joe joel john johnny jon jonathan jordan jose joseph josh joshua joyce juan
julia julie justin karen kate katherine kathy keith kelly ken kenneth kevin kim kirk kyle larry laura lauren
lawrence lee leo linda lisa lobo louis luc luke marc marcel marco margaret maria marie mario mark martin mary
matt matthew maurice max megan melissa michael michel michelle mike mitch nancy nathan neil nick nicholas
nicole noah norm norman oliver olivier pat patrick paul paula peter phil philip philippe pierre rachel ralph
randy ray raymond rebecca rene rich richard rick rob robert robin rod rodney roger ron ronald ross roy russ
russell ryan sam samuel sandra sara sarah scott sean serge shane shannon sharon simon stan stephanie stephen
steve steven stuart sue susan ted terry thomas tim timothy todd tom tommy tony travis trevor troy tyler
victor vincent walter warren wayne will william yves zach
""".split())


def _a_persons_name(name: str) -> bool:
    return name.split()[0].lower() in _GIVEN_NAMES


def named_third_parties(text: str) -> List[str]:
    """People the reader names who are not on the platform's record: a
    relation with a name ("my broker Dave Smith"), an @handle, "a guy named
    X", or a name followed by a verb of saying or holding ("Rick Rule
    said") that is neither a company nor a person on the management table
    or in the SEDI filings. A director or an insider of record is a matter
    of public filing and does not count."""
    text = text or ''
    found = []
    for rx in _THIRD_PARTY_RES:
        found.extend(m.group(0).strip() for m in rx.finditer(text))
    for m in _NAME_CUE_RE.finditer(text):
        name = m.group(1)
        if not _a_persons_name(name) or _on_record(name):
            continue
        found.append(name)
    return found


def _on_record(name: str) -> bool:
    """A company the platform holds, or a person on a management table or
    in the SEDI filings."""
    try:
        from core.socrates_context import find_companies, find_people
        return bool(find_companies(name)) or bool(find_people(name))
    except Exception:  # noqa: BLE001
        # No lookup (no database): count the name, which keeps the page
        # off the queue rather than letting it through unread.
        return False


FLAG_LABELS = {
    'allegation': 'A question alleges wrongdoing by a person',
    'personal_amount': "A question gives the reader's own money or account",
    'third_party': 'A question names a third party',
}


def privacy_flags(texts: Iterable[str]) -> List[dict]:
    """The three moderation flags over the reader's questions:
    ``[{code, label, found}]``, in the order of FLAG_LABELS."""
    allegation, personal, third = [], [], []
    for text in texts:
        allegation.extend(allegations(text))
        personal.extend(personal_amounts(text))
        third.extend(named_third_parties(text))
    out = []
    for code, found in (('allegation', allegation), ('personal_amount', personal), ('third_party', third)):
        if found:
            out.append({'code': code, 'label': FLAG_LABELS[code], 'found': found[:5]})
    return out


# --------------------------------------------------------------------------
# The answer and the public page
# --------------------------------------------------------------------------

def turn_notes(message: str) -> List[str]:
    """Lines for the turn context naming what the reasons hold that the
    answer must leave out."""
    notes = []
    if allegations(message):
        notes.append("One of these reasons alleges wrongdoing by a person. Leave it out entirely: do not "
                     "repeat, quote, paraphrase or answer it, and answer the other reasons.")
    if personal_amounts(message):
        notes.append("The reader mentions their own money, holding or account. Leave it out entirely: "
                     "nothing about it, and nothing about what the reader should do.")
    return notes


def is_thesis_turn(t) -> bool:
    return getattr(t, 'role', '') == 'user' and getattr(t, 'mode', '') == THESIS_MODE


def is_thesis_dialogue(turns: Sequence) -> bool:
    """The dialogue opens with a thesis."""
    first = next((t for t in sorted(turns, key=lambda t: (t.created_at, t.id)) if t.role == 'user'), None)
    return first is not None and is_thesis_turn(first)


def public_heading(d, turns: Optional[Sequence] = None) -> str:
    """"A thesis on {company}, cross-examined" for a dialogue that opens
    with a thesis, else ''. The company is the dialogue's own, else the one
    the thesis names."""
    turns = list(d.turns.all()) if turns is None else list(turns)
    if not is_thesis_dialogue(turns):
        return ''
    company = d.company
    if company is None:
        first = next(t for t in sorted(turns, key=lambda t: (t.created_at, t.id)) if t.role == 'user')
        company = thesis_company(first.content)
    name = company.name if company is not None else 'a company'
    return f"A thesis on {name}, cross-examined"


REASONS_HIDDEN = "The reader's reasons are not shown."


def public_turn_content(d, t) -> Optional[str]:
    """The text of a turn on the public page: a thesis turn's reasons only
    when the owner allowed it. None means the turn shows as it is."""
    if is_thesis_turn(t) and not getattr(d, 'thesis_reasons_public', False):
        return ''
    return None
