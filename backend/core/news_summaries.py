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

Model: claude-opus-5 at low effort. A public-facing paragraph about a
specific company's specific result is worth the top tier; the task itself
is short factual compression, so low effort is plenty. Batch pricing makes
it about $59 for the 6,815 rows that had text on 2026-09-14.
"""
import logging
import re
from datetime import date
from typing import Iterable, Optional

from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

logger = logging.getLogger(__name__)

MODEL = "claude-opus-5"
EFFORT = "low"
# Written to summary_model (summary left empty) when the model reports the
# stored text is not a press release. See candidates() and apply().
NOT_A_RELEASE_MARK = "not_a_release"
# Output ceiling. The 20-row trial on 2026-09-14 hit a 400 cap on 4 rows
# (median 368 tokens): asked for "two or three sentences" the model wrote
# three very long ones. The prompt now caps words; this is headroom, not a
# target, and thinking tokens count against it too.
MAX_TOKENS = 1024
# Long enough for any real release (p90 of stored bodies is 17k chars);
# short enough that a mis-scraped page dump cannot cost a dollar on its own.
MAX_INPUT_CHARS = 40_000
# Anything shorter than this is a stub or a cookie banner, not a release.
MIN_INPUT_CHARS = 200
# Requests per batch. The API allows 100,000; smaller batches finish sooner
# and a failure invalidates less.
BATCH_SIZE = 1000
# Longest summary we will store. Three sentences run 300-450 characters;
# past this the model has started narrating rather than summarising.
MAX_SUMMARY_CHARS = 700

# Batch pricing (half of list): claude-opus-5 $5/$25 per MTok.
PRICE_INPUT_PER_MTOK = 2.50
PRICE_OUTPUT_PER_MTOK = 12.50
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
        batch = client.messages.batches.create(requests=chunk)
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
    from core.models import NewsRelease

    client = _client()
    counts = {"written": 0, "not_release": 0, "errored": 0, "other": 0}
    now = timezone.now()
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
            NewsRelease.objects.filter(id=release_id, summary="").update(
                summary_model=NOT_A_RELEASE_MARK,
                summary_generated_at=now,
            )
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
