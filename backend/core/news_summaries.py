"""
AI summaries for company press releases (NewsRelease.summary).

WHY
---
The news pages (/news, /news/{commodity}, /companies/{slug}/news) list
headline, date, type and a link. `summary` was empty on every one of 18,224
rows when those pages shipped on 2026-09-14, so the only body text on the
page was a raw two-sentence excerpt on the 18% of rows that had one. A
written summary per release is what makes a page of 400 headlines a page
nothing else on the web has.

HOW
---
Source text is whatever the RAG pipeline already fetched: `full_text` when
stored, otherwise the release's NewsChunk rows joined back together. The
scrapers never fetch bodies, so a release with neither has to go through
`backfill_news_embeddings` (or the nightly embed task) first; this module
never fetches a URL itself.

Requests go through the Message Batches API: asynchronous, half the
per-token price, done inside an hour in practice and 24 at most. Each batch
is recorded in NewsSummaryBatch so an interrupted run resumes by applying
results rather than resubmitting. The selection is always "has text, has
no summary", so failures simply come round again.

Model: claude-haiku-5-5 at low effort. The task is short factual
compression of a text the model is given in full, so the top tier bought
nothing measurable: the 2026-10-22 cost review found 2,859 summaries in 30
days at about $23 on claude-opus-5 batch pricing, the largest single
Anthropic line after the backfills. The same month on Haiku 5.5 is about
$0.50. (Opus 5 batch was about $59 for the 6,815 rows that had text on
2026-09-14.)
"""
import logging
import re
from datetime import date
from typing import Iterable, Optional

from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

logger = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"
EFFORT = "low"
# Written to summary_model (summary left empty) when the model reports the
# stored text is not a press release. See candidates() and apply().
NOT_A_RELEASE_MARK = "not_a_release"
# Written by `manage.py audit_news_bodies --apply` to a release whose stored
# body belonged to a different announcement (Harfang's placement summarised
# from an Eramet LOI, 2026-09 audit). Same effect as NOT_A_RELEASE_MARK.
WRONG_BODY_MARK = "wrong_body"
# Rows whose page we have judged unusable: the embed path must not fetch it
# back (mcp_servers/news_content_processor.py) and candidates() skips them.
BODY_REJECTED_MARKS = (NOT_A_RELEASE_MARK, WRONG_BODY_MARK)
# Written by a person's verdict (news_bodies.reject_by_hand): the row is not
# a release whatever its page says (a deck link, a newsletter, a paid media
# feature in the company's news list). Not one of BODY_REJECTED_MARKS on
# purpose: those judge a text and leave the sources after it to be read;
# this one judges the row, and no fetch reads over it except the admin's
# retry of that one release.
EDITOR_REJECTED_MARK = "editor_not_a_release"
# core.tasks.embed_recent_news_for_rag_task counts a company as pending when
# any of its releases dated inside its window (beat: days=7) has no NewsChunk,
# and that query does not read summary_model. The summariser marks releases
# the night the embed fetched them, so deleting a recent marked release's
# chunks would put its company back in the pending set every night until the
# date aged out, holding one of the 15 shuffled max_companies slots from real
# unembedded news (about 30 verdicts a day in September 2026). Until that
# query excludes BODY_REJECTED_MARKS, marked rows dated inside the window keep
# their chunks (their full_text still goes); purge_not_a_release_bodies and
# audit_news_bodies --apply clear them once they have aged out.
EMBED_WINDOW_DAYS = 7


def chunk_purge_cutoff() -> date:
    """Marked releases dated before this may lose their chunks. See EMBED_WINDOW_DAYS."""
    from datetime import timedelta
    # Same expression as the embed task's cutoff; it only moves forward, so a
    # row older than today's cutoff is outside every later night's window too.
    return timezone.localtime().date() - timedelta(days=EMBED_WINDOW_DAYS)
# Output ceiling. The 20-row trial on 2026-09-14 hit a 400 cap on 4 rows
# (median 368 tokens): asked for "two or three sentences" the model wrote
# three very long ones. The prompt now caps words; this is headroom, not a
# target, and thinking tokens count against it too.
MAX_TOKENS = 1024
# Long enough for any real release (p90 of stored bodies is 17k chars);
# short enough that a mis-scraped page dump cannot cost a dollar on its own.
MAX_INPUT_CHARS = 40_000
# Anything shorter than this is a stub or a cookie banner, not a release.
# 400, up from 200 on 2026-09-28: listing-page teasers of 200-400 characters
# passed and were summarised as if they were the release, and the embed path
# now refuses to store a body under 400 (news_content_processor.MIN_BODY_CHARS).
MIN_INPUT_CHARS = 400
# Requests per batch. The API allows 100,000; smaller batches finish sooner
# and a failure invalidates less.
BATCH_SIZE = 1000
# Longest summary we will store. Three sentences run 300-450 characters;
# past this the model has started narrating rather than summarising.
MAX_SUMMARY_CHARS = 700

# Batch pricing (half of list): claude-haiku-5-5 $0.10/$0.50 per MTok for
# prompts under 100K tokens; a release is a few thousand.
PRICE_INPUT_PER_MTOK = 0.05
PRICE_OUTPUT_PER_MTOK = 0.25
EST_OUTPUT_TOKENS = 150

SYSTEM_PROMPT = """You write summaries of junior mining company press releases for an investor news feed.

Write two or three plain sentences, no more than 80 words in total, stating what the release announces. Lead with the substance: the result, the deal, the amount, the decision. Keep every number, unit, grade, length, price and date exactly as the release states it. Name the project and jurisdiction when the release does. Do not add context, opinion, or anything the release does not say. Do not use promotional language from the release ("pleased to announce", "world-class", "exciting"). Do not begin with the company name and "announced"; begin with the fact. Do not use headings, bullet points or quotation marks.

If the text is not a press release (a login page, a navigation menu, an error page), reply with exactly: NOT_A_RELEASE"""


def release_text(release) -> str:
    """Body text for a release: stored full_text, else its chunks joined.

    Chunks carry a 50-token overlap and a "Title:" prefix on the first one;
    the model copes with the repetition, so this does not try to unpick it.
    """
    text = (release.full_text or "").strip()
    if not text:
        parts = list(
            release.chunks.order_by("chunk_index").values_list("text", flat=True)
        )
        text = "\n".join(p for p in parts if p).strip()
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:MAX_INPUT_CHARS]


# Words a headline shares with almost any mining release, so finding them in
# a body says nothing about whether it is THIS release. Also the press-release
# verbs. The company's own name words are added per call.
_HEADLINE_STOPWORDS = frozenset("""
announce announces announced announcement announcing report reports reported
reporting provide provides provided update updates updated corporate company
companies corp corporation incorporated limited ltd inc the and for with from
into over under its their this that these those new news release press further
additional upon about which will year years ended period quarter months month
three nine six twelve first second third fourth gold silver copper zinc lead
nickel lithium uranium cobalt platinum palladium tungsten antimony graphite rare
earth earths mineral minerals mining mines mine metals metal exploration
explorer explorers project projects property properties resource resources
ventures venture holdings group tsxv tsx cse otcqb otcqx otc fse frankfurt nyse
american canada canadian plc
""".split())
_HEADLINE_WORD = re.compile(r"[a-z]+")
# A grade or an interval ("12.3 g/t", "45.0 m"): copied verbatim from the
# release into its headline. Not a money amount, which the body often writes
# out another way ("C$12.5 Million" against "$12,500,000"): nothing straight
# after a currency sign, nothing followed by million or billion.
_HEADLINE_DECIMAL = re.compile(
    r"(?<![\d.$])(\d+\.\d+)(?!\.?\d)(?!\s*(?:million|billion)\b)", re.I
)


def _stem(word: str) -> str:
    for suffix in ("ings", "ing", "ies", "ied", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def headline_check(title: str, text: str, company_name: str = "") -> tuple[list, list, list]:
    """(content_words, missing_words, missing_numbers) of a headline in a body.

    The 2026-09 audit found 96 of 3,000 stored bodies (3.2%) did not contain
    their headline's words, and 31 of those carried a public summary of a
    different release; Opus flagged none of the 12 it was shown. A body that
    lacks the headline's substance words, or its grades, is not this release.
    Words are compared as stems at a word start, so "Drills" finds "drilling".
    """
    body = text or ""
    # release_text() joins chunks, and the first chunk opens with the title.
    if body.startswith("Title:"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
    body = body.lower()
    skip = _HEADLINE_STOPWORDS | set(_HEADLINE_WORD.findall((company_name or "").lower()))
    words = []
    for w in _HEADLINE_WORD.findall((title or "").lower()):
        if len(w) < 4 or w in skip:
            continue
        s = _stem(w)
        if s in skip or s in words:
            continue
        words.append(s)
    missing = [s for s in words if not re.search(r"\b" + re.escape(s), body)]
    numbers = [n for n in dict.fromkeys(_HEADLINE_DECIMAL.findall(title or "")) if n not in body]
    return words, missing, numbers


def headline_mismatch(title: str, text: str, company_name: str = "") -> bool:
    """True when the body is plainly not the headline's release: a grade from
    the headline is absent, or under a third of three or more content words
    appear. Deliberately loose; a closer call goes to the audit command."""
    words, missing, numbers = headline_check(title, text, company_name)
    if numbers:
        return True
    return len(words) >= 3 and (len(words) - len(missing)) * 3 < len(words)


def candidates(since: Optional[date] = None, limit: Optional[int] = None,
               company_id: Optional[int] = None):
    """Releases with text and no summary, newest first."""
    from core.models import NewsChunk, NewsRelease

    has_chunks = NewsChunk.objects.filter(news_release_id=OuterRef("pk"))
    qs = (
        NewsRelease.objects
        # summary_model="" excludes rows already judged NOT_A_RELEASE: they keep
        # an empty summary but carry the marker, so they are not resent daily.
        .filter(summary="", summary_model="", company__is_active=True, company__is_deleted=False)
        .annotate(_has_chunks=Exists(has_chunks))
        .filter(Q(full_text__gt="") | Q(_has_chunks=True))
        .select_related("company")
        .order_by("-release_date", "-id")
    )
    if since:
        qs = qs.filter(release_date__gte=since)
    if company_id:
        qs = qs.filter(company_id=company_id)
    if limit:
        qs = qs[:limit]
    return qs


def build_request(release, text: str) -> dict:
    """One Batches API request. Plain dicts: the SDK passes unknown keys
    through, and output_config predates the TypedDict on the pinned SDK."""
    company = release.company
    ticker = (company.ticker_symbol or "").strip()
    header = f"Company: {company.name}" + (f" ({ticker})" if ticker else "")
    header += f"\nDate: {release.release_date.isoformat() if release.release_date else 'unknown'}"
    header += f"\nHeadline: {release.title}"
    return {
        "custom_id": f"nr-{release.id}",
        "params": {
            "model": MODEL,
            "max_tokens": MAX_TOKENS,
            "output_config": {"effort": EFFORT},
            "system": SYSTEM_PROMPT,
            "messages": [
                {
                    "role": "user",
                    "content": f"{header}\n\nPress release text:\n\n{text}",
                }
            ],
        },
    }


def prepare(releases: Iterable) -> tuple[list[dict], int, int]:
    """(requests, skipped_short, input_chars) for the given releases."""
    requests, skipped, chars = [], 0, 0
    for r in releases:
        text = release_text(r)
        if len(text) < MIN_INPUT_CHARS:
            skipped += 1
            continue
        # A body from another release gets a fluent, public summary of the
        # wrong announcement; the page is better with headline and link.
        if headline_mismatch(r.title, text, r.company.name if r.company_id else ""):
            skipped += 1
            continue
        requests.append(build_request(r, text))
        chars += len(text) + len(SYSTEM_PROMPT) + 120
    return requests, skipped, chars


def estimate_cost(request_count: int, input_chars: int) -> dict:
    input_tokens = input_chars / 4
    output_tokens = request_count * EST_OUTPUT_TOKENS
    usd = (input_tokens * PRICE_INPUT_PER_MTOK + output_tokens * PRICE_OUTPUT_PER_MTOK) / 1_000_000
    return {
        "requests": request_count,
        "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens),
        "usd": round(usd, 2),
    }


def _client():
    import anthropic
    api_key = getattr(settings, "ANTHROPIC_API_KEY", "")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    return anthropic.Anthropic(api_key=api_key)


def submit(requests: list[dict], note: str = "") -> list:
    """Create one or more batches and record them. Returns NewsSummaryBatch rows."""
    from core.models import NewsSummaryBatch

    client = _client()
    rows = []
    for i in range(0, len(requests), BATCH_SIZE):
        chunk = requests[i:i + BATCH_SIZE]
        try:
            batch = client.messages.batches.create(requests=chunk)
        except Exception as exc:  # noqa: BLE001
            from claude_integration import billing
            billing.notice('news_summaries', exc)
            raise
        row = NewsSummaryBatch.objects.create(
            batch_id=batch.id,
            request_count=len(chunk),
            status=batch.processing_status,
            note=note,
        )
        rows.append(row)
        logger.info("[NEWS SUMMARY] submitted batch %s with %d requests", batch.id, len(chunk))
    return rows


def refresh_status(row) -> str:
    client = _client()
    batch = client.messages.batches.retrieve(row.batch_id)
    row.status = batch.processing_status
    row.save(update_fields=["status"])
    return row.status


def _clean_summary(text: str) -> str:
    text = " ".join((text or "").split()).strip().strip('"').strip()
    if not text or text.upper().startswith("NOT_A_RELEASE"):
        return ""
    if len(text) > MAX_SUMMARY_CHARS:
        cut = text[:MAX_SUMMARY_CHARS]
        end = max(cut.rfind(". "), cut.rfind(".\n"))
        text = cut[:end + 1] if end > 200 else cut
    return text


def apply(row) -> dict:
    """Write an ended batch's summaries to the releases. Idempotent."""
    from core.models import NewsChunk, NewsRelease

    client = _client()
    counts = {"written": 0, "not_release": 0, "errored": 0, "other": 0}
    now = timezone.now()
    purge_before = chunk_purge_cutoff()
    for result in client.messages.batches.results(row.batch_id):
        try:
            release_id = int(result.custom_id.split("-", 1)[1])
        except (IndexError, ValueError):
            counts["other"] += 1
            continue
        kind = result.result.type
        if kind != "succeeded":
            counts["errored"] += 1
            if kind == "errored":
                logger.warning("[NEWS SUMMARY] %s errored: %s", result.custom_id,
                               getattr(result.result, "error", ""))
            continue
        msg = result.result.message
        if msg.stop_reason not in ("end_turn", "stop_sequence"):
            counts["other"] += 1
            continue
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        summary = _clean_summary(text)
        if not summary:
            # The stored text was a login page, a menu, or similar. Record
            # the verdict so candidates() stops resending it; the summary
            # stays empty and the page falls back to headline and link.
            #
            # The text goes too. Until 2026-09-28 only the marker was written:
            # 463 of 470 such rows kept full_text, which the news pages serve
            # as the excerpt (newsfile robot pages, YouTube chrome, cookie
            # banners), and 468 kept 1,574 chunks in news RAG for the
            # assistant and the financing pre-fill to read. Deleting the
            # NewsChunk rows removes their vectors (core/signals.py), and the
            # embed path skips marked rows, so nothing fetches the page back.
            # Rows dated inside the nightly embed window keep their chunks for
            # now: see EMBED_WINDOW_DAYS.
            marked = NewsRelease.objects.filter(id=release_id, summary="").update(
                summary_model=NOT_A_RELEASE_MARK,
                summary_generated_at=now,
                full_text="",
            )
            if marked:
                NewsChunk.objects.filter(
                    news_release_id=release_id,
                    news_release__release_date__lt=purge_before,
                ).delete()
                # The verdict is on the text that was stored, which may have
                # been the page's menu while the release sat in a PDF beside
                # it or behind JavaScript: the body fetch tries the sources
                # after the one this text came from (news_bodies.on_verdict).
                from core.news_bodies import on_verdict
                on_verdict(release_id)
            counts["not_release"] += 1
            continue
        NewsRelease.objects.filter(id=release_id, summary="").update(
            summary=summary,
            summary_model=MODEL,
            summary_generated_at=now,
        )
        counts["written"] += 1

    row.status = "applied"
    row.applied_at = now
    row.written = counts["written"]
    row.save(update_fields=["status", "applied_at", "written"])
    logger.info("[NEWS SUMMARY] applied batch %s: %s", row.batch_id, counts)
    return counts


def apply_pending() -> dict:
    """Apply every recorded batch that has ended and not been applied."""
    from core.models import NewsSummaryBatch

    totals = {"batches": 0, "written": 0, "not_release": 0, "errored": 0, "other": 0, "still_running": 0}
    for row in NewsSummaryBatch.objects.exclude(status="applied").order_by("created_at"):
        status = refresh_status(row)
        if status != "ended":
            totals["still_running"] += 1
            continue
        counts = apply(row)
        totals["batches"] += 1
        for k in ("written", "not_release", "errored", "other"):
            totals[k] += counts[k]
    return totals
