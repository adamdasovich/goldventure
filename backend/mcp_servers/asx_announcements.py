"""An ASX-listed company read from ASX's own public announcements feed (2026-11-29, Jindalee Lithium).

Jindalee's news moved to an InvestorHub site behind Vercel's bot challenge (a
proof-of-work page the crawler cannot pass), and its old /news/all answers
404: nothing of Jindalee's was on file. ASX publishes each company's newest
announcements as JSON:

    GET https://asx.api.markitdigital.com/asx-research/1.0/companies/<code>/announcements
        -> {"data": {"items": [{"date": "2026-11-18T03:05:32.000Z", "headline": "...",
                                "documentKey": "2924-03163231-6A1355609", "announcementType": "...",
                                "isPriceSensitive": false}, ...]}}

It answers the newest five whatever is asked for (count, page and the
markets search were tried): enough for a daily read to keep a company current,
no history. Each announcement is stored at the PDF address ASX's own site
links (the file endpoint with the public access token its pages carry), and
dated on Sydney's calendar, where it was lodged.

Used only for a company whose news_url is the feed's address: the crawler
then reads the feed and nothing else.

No Django, no network: an address or an answer in, items out.
"""
import html as html_lib
import re
from datetime import datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

FEED_RE = re.compile(r"^https://asx\.api\.markitdigital\.com/asx-research/1\.0/companies/([a-z0-9]{3,6})/announcements/?$",
                     re.IGNORECASE)
FILE_URL = ("https://cdn-api.markitdigital.com/apiman-gateway/ASX/asx-research/1.0/file/{key}"
            "?access_token=83ff96335c2d45a094df02a206a39ff4")
_KEY_RE = re.compile(r"^[0-9A-Za-z-]{8,40}$")
SYDNEY = ZoneInfo("Australia/Sydney")

# ASX's own forms, lodged as announcements and not news releases (2026-11-29):
# a substantial holder's notice, a director's interest notice (Appendix 3Y),
# the issued-capital notices (quotation, cessation, unquoted securities, a
# proposed issue: Appendix 2A, 3B, 3G, 3H; the monthly statement of CDIs on
# issue a TSX issuer quoted on ASX lodges), a buy-back notice, a cleansing
# notice and the corporate governance key (Appendix 4G). The feed gives the newest five only, and on 2026-11-29 Southern
# Cross Gold's five were all "Change in substantial holding"; its full list
# (irm_newsroom.py) carried a dozen such forms in a week. The announcement of
# a placement, its closing and a meeting's results are not forms and stay.
#
# Since 2026-12-02 (the owner's word) also the register's distribution
# schedule and its top-20 holders statement, lodged together ("SX2 - Updated
# Distribution Schedule", "SX2 - Updated Statement of Top 20 Holders of CDI",
# Mithril's "Top 20 Listed Option Holders and Distribution Summary"), and the
# company's constitution ("Updated Articles of Incorporation - SX2",
# "Replacement Constitution"; not "Constitutional Court"). An IRM list puts
# the ASX code before a headline ("SX2 - "), which until then hid a form.
#
# Since 2026-12-06 (the owner's word) the meeting papers, which are filed as
# announcements and are not news: a notice of meeting (annual, general,
# extraordinary, special; with or without its proxy form or notice of
# access; an addendum or amendment to one), a form of proxy or voting
# instruction form, a notice of access, a pro forma balance sheet, ASX's
# Form 604 and the notice of an initial substantial holder. The periodic
# reports (annual and half-year reports) stay, as the quarterlies do, and so
# does a meeting's results. Investor presentations are not in the rule: the
# owner was asked about one deck only, and the ASX companies' deck
# announcements number in the dozens (BACKLOG).
FORM_TITLE_RE = re.compile(
    r"^\s*(?:[a-z0-9]{2,5}\s*[-–—:]\s*)?"
    # An update of a listed form is that form ("Update - Proposed issue of
    # securities - MTH", "Update - Consolidation/Split - BAT"): the owner's
    # word, 2026-12-11. The code prefix above takes 2 to 5 letters and
    # "Update" has 6, so two were stored (AuMEGA R16226, Mithril R6625).
    r"(?:update\s*[-–—:]\s*)?"
    r"(?:change in substantial holding|becoming a substantial holder|ceasing to be a substantial holder"
    r"|(?:change of |initial |final )?directors?(?:['’]s|['’])? interest notices?"
    r"|notification (?:regarding unquoted securities|of cessation of securities|of buy-back)"
    r"|application for quotation of securities|proposed issue of securities|statement of cdis on issue"
    r"|cleansing (?:notice|statement)|appendix (?:2a|3b|3c|3g|3h|3x|3y|3z|4g)\b"
    r"|(?:updated |revised )?distribution (?:schedule|summary)"
    r"|(?:updated |revised )?(?:statement of )?top (?:20|twenty)\b[^|]{0,40}?\bholders"
    r"|(?:updated |replacement |amended |new |adoption of (?:a |the )?(?:new )?)?"
    r"(?:constitution\b|articles of (?:incorporation|association|continuance))"
    r"|(?:(?:addendum|amendment|supplement)\s+to\s+)?notice\s+of\s+(?:access\b|"
    r"(?:\d{4}\s+)?(?:(?:annual|general|extraordinary|special|and|&|shareholders?|security ?holders?|members?)"
    r"[\s/,]+)*(?:meeting|agm|egm)\b)"
    r"|(?:sample\s+)?(?:proxy form|form of proxy|voting instruction form)"
    r"|(?:reviewed |unaudited )?pro[- ]?forma (?:consolidated )?(?:balance sheet|statement of financial position)"
    r"|form 604\b|notice of (?:an? )?(?:initial|final) substantial holder"
    # Since 2026-12-09 (the owner's word) ASX's trading notices: a trading
    # halt or voluntary suspension and its request, a suspension from and a
    # reinstatement to quotation (7 were stored and shown at Mithril and
    # AuMEGA). The QuoteMedia reader and the wire watch already drop the
    # regulator's halt notices.
    r"|(?:request\s+for\s+(?:a\s+)?)?(?:trading\s+halt|voluntary\s+suspension)\b"
    r"|(?:suspension\s+from|reinstatement\s+to)\s+(?:official\s+)?quotation\b"
    # Since 2026-12-11 (the owner's word) the notification of a share
    # consolidation or split (Appendix 3A.3), lodged as "Consolidation/Split -
    # MTH" and updated as "Update - Consolidation/Split - BAT" (three rows on
    # file then, Mithril's and Waratah's, marked not a release in place). The
    # consolidation itself is still read from the stored title
    # (share_terms.unrecorded_consolidation_releases reads every row).
    r"|(?:notification\s+of\s+)?consolidation\s*/\s*split\b)",
    re.IGNORECASE)
# The feed's type for the holder and director notices; every one is a form.
FORM_TYPES = frozenset({"SECURITY HOLDER DETAILS"})
# A deck lodged as an announcement ("Investor Presentation", "Corporate
# Presentation - March 2026", "Precious Metals Summit Zurich Presentation",
# "AGM Presentation"), 2026-12-06, the owner's word: a deck is not a news
# release and has its own pipeline (core/company_decks.py). The word must end
# the title or its first clause, or the title is short (nine words or fewer:
# "Zurich PM Summit Presentation Nov 9-11", "Investor Presentation June
# 2022"), so "Presentation of ..." and a longer release that mentions a
# presentation mid-sentence are not caught.
DECK_TITLE_RE = re.compile(r"\bpresentations?\b\s*(?:$|[-–—:,(|])", re.IGNORECASE)
DECK_WORD_RE = re.compile(r"\bpresentations?\b", re.IGNORECASE)
DECK_SHORT_TITLE_WORDS = 9


# An ASX announcement's own address, wherever a page links it: the Investi
# widget's PDFs, ASX's file endpoint, an IRM newsroom's PDFs, ASX's own
# asxpdf archive. A form at one of these is a form whichever strategy reads
# the link (2026-12-09: the link pass stored Mithril's "Proposed issue of
# securities - MTH" and Waratah's "Change in substantial holding" from the
# Investi PDFs its widget draws, which the Investi reader itself refuses).
ANNOUNCEMENT_URL_RE = re.compile(
    r"^https?://(?:api\.investi\.com\.au/api/announcements/"
    r"|cdn-api\.markitdigital\.com/apiman-gateway/asx/asx-research/"
    r"|[a-z0-9-]+(?:\.live)?\.irmau\.com/pdf/"
    r"|(?:www\.|announcements\.)?asx\.com\.au/asxpdf/)",
    re.IGNORECASE)


def is_announcement_url(url) -> bool:
    return bool(ANNOUNCEMENT_URL_RE.match(str(url or "").strip()))


def is_form(title, kind: str = "") -> bool:
    """True for one of ASX's forms (FORM_TITLE_RE) or a deck announcement
    (DECK_TITLE_RE), or any announcement the feed types as a holder's or
    director's notice."""
    title = str(title or "")
    return (str(kind or "").strip().upper() in FORM_TYPES or bool(FORM_TITLE_RE.match(title))
            or bool(DECK_TITLE_RE.search(title))
            or (len(title.split()) <= DECK_SHORT_TITLE_WORDS and bool(DECK_WORD_RE.search(title)
                                                                      and not re.match(r"\s*presentation of\b", title, re.I))))


def feed_code(url) -> Optional[str]:
    """The ASX code when `url` is a company's announcements feed, else None."""
    m = FEED_RE.match((url or "").strip())
    return m.group(1).lower() if m else None


def items(payload) -> List[Dict]:
    """[{'title', 'href', 'date', 'type', 'is_form'}] from one answer, newest
    first. `is_form`: one of ASX's forms (`is_form`), which the crawler does
    not store."""
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    out = []
    for item in (data or {}).get("items") or []:
        key = str(item.get("documentKey") or "")
        title = html_lib.unescape(str(item.get("headline") or "")).strip()
        stamp = str(item.get("date") or "")
        if not _KEY_RE.match(key) or not title or not stamp:
            continue
        try:
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        kind = str(item.get("announcementType") or "")
        out.append({"title": title, "href": FILE_URL.format(key=key),
                    "date": moment.astimezone(SYDNEY).strftime("%Y-%m-%d"),
                    "type": kind, "is_form": is_form(title, kind)})
    return out
