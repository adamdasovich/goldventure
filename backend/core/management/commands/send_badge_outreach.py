"""Index-member badge outreach: each Junior Mining Index member is offered its badge.

    python manage.py send_badge_outreach                     # dry run: render the next batch
    python manage.py send_badge_outreach --status            # counts and the review's state
    python manage.py send_badge_outreach --company 38        # one company
    python manage.py send_badge_outreach --send --limit 20   # send the next 20

Written 2026-12-08 for links. Bing's Webmaster Tools counted no site linking
here, and the embeds built on 2026-12-04 had been shown by no site but this
one. The member badge (`/embed/member/<id>`, `badgeSnippet` in
frontend/lib/indexEmbed.ts) is a picture inside a link to the index's page,
so a badge on a company's investor page is a link from that company's own
domain. The email gives the company its own snippet.

Who: every company in a JMI index today, and every company the stored
quarterly proposal adds (`joining`: told it joins at the open after the
effective date). A company the stored proposal drops from any index is left
out (`changes_in_review`): its badge would go blank, or name another index,
within days. The proposal is stored on the second Friday of March, June,
September and December; within REVIEW_GUARD_DAYS before that day, with no
proposal stored yet, --send is refused: members the review drops would be
offered a badge that is about to go blank.

Same rails as send_claim_outreach: the published contact address, the CASL
footer (postal address, opt-out line), SendGrid, signed "The Editor" from
"Junior Mining Intelligence", one email per company ever (its own log), and
no company that another of our campaigns wrote to in the last COOL_OFF_DAYS.
A company or address in outreach/do_not_contact.csv (one company id or one
email per line; the people who replied "no thanks" to any of our emails) is
never written to. A dry run by default: nothing is sent without --send, and
the owner decides when that is.
"""
import csv
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.dilution_receipt import EXCHANGE_LABELS
from core.index_calc import basket_on, ensure_definitions, review_dates
from core.management.commands.send_claim_outreach import CLAIM_LOG
from core.management.commands.send_ir_outreach import (
    OUTREACH_LOG as IR_LOG, SITE, pick_contact, profile_url,
)
from core.models import Company, IndexEvent
from core.trading_calendar import next_trading_day, today_et

OUTREACH_DIR = Path(settings.BASE_DIR) / "outreach"
BADGE_LOG = OUTREACH_DIR / "badge_outreach_log.csv"
DO_NOT_CONTACT = OUTREACH_DIR / "do_not_contact.csv"
COOL_OFF_DAYS = 30
# A member whose master spell began this recently "joined" at a review.
JOINED_DAYS = 45
REVIEW_GUARD_DAYS = 14
METAL_WORD = {"jmi-gold": "gold", "jmi-silver": "silver", "jmi-copper": "copper", "jmi-lithium": "lithium"}


def read_log() -> dict[int, dict]:
    if not BADGE_LOG.exists():
        return {}
    with BADGE_LOG.open(newline="", encoding="utf-8") as fh:
        return {int(r["company_id"]): r for r in csv.DictReader(fh)}


def append_log(row: dict):
    BADGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not BADGE_LOG.exists()
    with BADGE_LOG.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["company_id", "company", "email", "source", "kind",
                                           "index", "sent_at", "status"])
        if new:
            w.writeheader()
        w.writerow(row)


def do_not_contact(path: Path = DO_NOT_CONTACT) -> tuple[set[int], set[str]]:
    """(company ids, lower-cased emails) from the do-not-contact file. Lines
    starting with # are notes; anything else is an id or an address."""
    ids, emails = set(), set()
    if not path.exists():
        return ids, emails
    for line in path.read_text(encoding="utf-8").splitlines():
        cell = line.split(",")[0].strip()
        if not cell or cell.startswith("#"):
            continue
        if cell.isdigit():
            ids.add(int(cell))
        elif "@" in cell:
            emails.add(cell.lower())
    return ids, emails


def recently_written(now: datetime, logs=(IR_LOG, CLAIM_LOG)) -> set[int]:
    """Companies another campaign wrote to within COOL_OFF_DAYS."""
    out = set()
    for path in logs:
        if not path.exists():
            continue
        with path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                try:
                    sent = datetime.fromisoformat(row.get("sent_at", ""))
                    cid = int(row["company_id"])
                except (ValueError, KeyError, TypeError):
                    continue
                if sent.tzinfo is None:
                    sent = sent.replace(tzinfo=timezone.utc)
                if now - sent <= timedelta(days=COOL_OFF_DAYS):
                    out.add(cid)
    return out


def pending_review(today: date, defs) -> dict:
    """The next quarterly review as stored, or what is missing.

    {'ref', 'eff', 'opens', 'stored', 'adds': {company_id: index code},
     'drops': set of company ids, 'members': master count after it}."""
    master = next(d for d in defs if d.is_master)
    upcoming = review_dates(today, today + timedelta(days=120))
    out = {"ref": None, "eff": None, "opens": None, "stored": False, "adds": {}, "drops": set(), "members": None}
    if not upcoming:
        return out
    ref, eff = upcoming[0]
    out.update(ref=ref, eff=eff, opens=next_trading_day(eff))
    if IndexEvent.objects.filter(index=master, date=eff, kind="reconstitution").exists():
        # Applied: today's baskets already hold it. Nothing pending.
        out["stored"] = True
        out["applied"] = True
        return out
    events = {e.index.code: e for e in IndexEvent.objects.filter(kind="proposal", date=ref).select_related("index")}
    if master.code not in events:
        return out
    out["stored"] = True
    for d in defs:
        e = events.get(d.code)
        if e is None or not d.is_published:
            continue
        detail = e.detail or {}
        for a in detail.get("adds") or []:
            cid = int(a["company_id"])
            # The badge names a sub-index before the master, as company_index does.
            if not d.is_master or cid not in out["adds"]:
                out["adds"][cid] = d.code
        for dr in detail.get("drops") or []:
            out["drops"].add(int(dr["company_id"]))
        if d.is_master:
            out["members"] = detail.get("members")
    return out


def current_members(today: date, defs) -> dict[int, tuple[str, date]]:
    """company id -> (the index its badge names today, its master spell's first day)."""
    out: dict[int, tuple[str, date]] = {}
    published = [d for d in defs if d.is_published]
    master = next(d for d in published if d.is_master)
    started = {r.company_id: r.effective_from for r in basket_on(master, today)}
    for d in published:
        if d.is_master:
            continue
        for r in basket_on(d, today):
            out.setdefault(r.company_id, (d.code, started.get(r.company_id) or r.effective_from))
    for cid, first in started.items():
        out.setdefault(cid, (master.code, first))
    return out


def ticker_line(c) -> str:
    sym = (c.ticker_symbol or "").strip().upper()
    if not sym:
        return ""
    ex = EXCHANGE_LABELS.get((c.exchange or "").lower(), (c.exchange or "").upper())
    return f"{ex}: {sym}" if ex else sym


def badge_snippet(company_id: int, company_name: str, index_code: str, index_name: str) -> str:
    """The HTML badgeSnippet (frontend/lib/indexEmbed.ts) gives on the site; keep the two the same."""
    def attr(s: str) -> str:
        return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
    link = f"{SITE}/indexes/{index_code}?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=jmi_badge"
    return (f'<a href="{link}" target="_blank" rel="noopener">'
            f'<img src="{SITE}/embed/member/{company_id}" '
            f'alt="{attr(company_name)} is a member of the {attr(index_name)} index" '
            f'width="240" height="80" style="border:0" loading="lazy">'
            f'</a>')


def possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def _day(d: date) -> str:
    return f"{d:%A}, {d:%B} {d.day}"


def render(c, email: str, kind: str, index_code: str, index_name: str, members: int,
           opens: date | None, joined_on: date | None, postal: str) -> tuple[str, str]:
    """kind: 'joining' (joins at the open on `opens`), 'joined' (on `joined_on`) or 'member'."""
    tick = ticker_line(c)
    who = f"{c.name} ({tick})" if tick else c.name
    metal = METAL_WORD.get(index_code)
    sub = f" and its {metal} sub-index, {index_name}" if metal else ""
    comma = "," if metal else ""
    family = (f"The JMI holds {members} juniors listed on the TSX, TSX Venture and CSE, weighted by market "
              f"cap. Membership follows published rules (market cap, share price and trading), reviewed each "
              f"quarter; no company applies or pays to be in it:")
    if kind == "joining":
        subject = f"{c.name} joins the Junior Mining Index on {opens:%B} {opens.day}"
        lead = (f"{who} joins the Junior Mining Index (JMI){sub}{comma} at the open on {_day(opens)}, in the "
                f"index's quarterly review.")
        when = f" It shows from the morning of {_day(opens)}."
    elif kind == "joined":
        subject = f"{c.name} joined the Junior Mining Index: a badge for your investor page"
        lead = (f"{who} joined the Junior Mining Index (JMI){sub}{comma} on {_day(joined_on)}, in the index's "
                f"quarterly review.")
        when = ""
    else:
        subject = f"{c.name}: a Junior Mining Index badge for your investor page"
        lead = f"{who} is a member of the Junior Mining Index (JMI){sub}."
        when = ""
    body = f"""Hi,

Could you pass this to whoever handles investor relations at {c.name}?

{lead} {family}

{SITE}/indexes/methodology

If you would like to show it, here is a badge for your investor page:

{SITE}/embed/member/{c.id}

To show it, paste this HTML where the badge should go:

{badge_snippet(c.id, c.name, index_code, index_name)}

It names the index {c.name} is in and follows each quarterly review by itself. If a review takes {c.name} out, the badge goes blank, so it never shows a membership that has ended.{when} It links to the index's page:

{SITE}/indexes/{index_code}

{possessive(c.name)} own page on the site: {profile_url(c)}

Thanks,
The Editor
Junior Mining Intelligence
{SITE}
"""
    body += f"""
--
You are receiving this because {email} is published as {possessive(c.name)} contact address. Reply "no thanks" and I will not write again.
Junior Mining Intelligence (jmi.rocks), {postal}
"""
    return subject, body


class Command(BaseCommand):
    help = "Send (or preview) the index-member badge email. Dry run by default."

    def add_arguments(self, parser):
        parser.add_argument("--send", action="store_true", help="actually send (default: dry run)")
        parser.add_argument("--status", action="store_true", help="show counts and exit")
        parser.add_argument("--limit", type=int, default=10, help="companies per run (default 10)")
        parser.add_argument("--company", type=int, help="only this company id")
        parser.add_argument("--from-email", default=os.getenv("OUTREACH_FROM_EMAIL", "info@juniorminingintelligence.com"))
        parser.add_argument("--from-name", default="Junior Mining Intelligence")
        parser.add_argument("--reply-to", default=os.getenv("OUTREACH_REPLY_TO", ""))
        parser.add_argument("--postal", default=os.getenv("OUTREACH_POSTAL_ADDRESS", ""))

    def handle(self, *args, **opts):
        now = datetime.now(timezone.utc)
        today = today_et()
        defs = ensure_definitions()
        names = {d.code: d.name for d in defs}
        master = next(d for d in defs if d.is_master)
        review = pending_review(today, defs)
        members = current_members(today, defs)
        master_count = basket_on(master, today).count()

        if review["ref"] is None:
            state = "no review in the next 120 days"
        elif review.get("applied"):
            state = f"review of {review['eff']} applied"
        elif review["stored"]:
            joining = [cid for cid in review["adds"] if cid not in members]
            changing = review["drops"] | {cid for cid in review["adds"] if cid in members}
            state = (f"proposal of {review['ref']} stored, effective at the open on {review['opens']}: "
                     f"{len(joining)} joining, {len(changing)} changing or leaving")
        else:
            state = f"next proposal {review['ref']} (effective at the open on {review['opens']}), not stored yet"
        guard = (review["ref"] is not None and not review["stored"]
                 and (review["ref"] - today).days <= REVIEW_GUARD_DAYS)
        self.stdout.write(f"review: {state}")

        candidates: dict[int, tuple[str, str, date | None]] = {}
        for cid, (code, first) in members.items():
            kind = "joined" if first and first >= today - timedelta(days=JOINED_DAYS) and first > master.base_date else "member"
            candidates[cid] = (kind, code, first)
        moving = set()
        if review["stored"] and not review.get("applied"):
            for cid, code in review["adds"].items():
                if cid in members:
                    # Already a member, moved to another sub-index: its badge
                    # changes name at the review. Written to after it.
                    moving.add(cid)
                else:
                    candidates[cid] = ("joining", code, None)

        log = read_log()
        recent = recently_written(now)
        dnc_ids, dnc_emails = do_not_contact()
        companies = {c.id: c for c in Company.objects.filter(id__in=candidates, is_active=True, is_deleted=False)}
        if opts["company"]:
            companies = {k: v for k, v in companies.items() if k == opts["company"]}

        queue = []
        skipped = {"sent_before": 0, "do_not_contact": 0, "changes_in_review": 0,
                   "written_recently": 0, "no_email": 0}
        for c in sorted(companies.values(), key=lambda x: x.name.lower()):
            kind, code, first = candidates[c.id]
            if c.id in log:
                skipped["sent_before"] += 1
                continue
            email, source = pick_contact(c)
            if c.id in dnc_ids or (email and email.lower() in dnc_emails):
                skipped["do_not_contact"] += 1
                continue
            if kind != "joining" and (c.id in review["drops"] or c.id in moving):
                skipped["changes_in_review"] += 1
                continue
            if c.id in recent:
                skipped["written_recently"] += 1
                continue
            if not email:
                skipped["no_email"] += 1
                continue
            queue.append((c, email, source, kind, code, first))

        kinds = {k: sum(1 for q in queue if q[3] == k) for k in ("joining", "joined", "member")}
        self.stdout.write(f"members today: {len(members)}  to write: {len(queue)} "
                          f"({', '.join(f'{k} {v}' for k, v in kinds.items())})  "
                          + "  ".join(f"{k}: {v}" for k, v in skipped.items()))
        if opts["status"]:
            return

        batch = queue[: opts["limit"]]
        postal = (opts["postal"] or "").strip()
        reply_to = (opts["reply_to"] or "").strip()
        if opts["send"]:
            if guard:
                raise CommandError(f"the review proposal of {review['ref']} is not stored yet: members it drops "
                                   f"would be offered a badge that goes blank on {review['opens']}. Send after it.")
            # A send whose log row cannot be written would be sent again next
            # run: outreach/ is root's on the server, as for the other campaigns.
            target = BADGE_LOG if BADGE_LOG.exists() else BADGE_LOG.parent
            if not os.access(target, os.W_OK):
                raise CommandError(f"{target} is not writable by this user; send as the user that owns it (root)")
            if not postal:
                raise CommandError("a postal address is required (OUTREACH_POSTAL_ADDRESS or --postal); CASL")
            if not reply_to:
                raise CommandError("a reply-to address is required (OUTREACH_REPLY_TO or --reply-to)")
            from sendgrid import SendGridAPIClient
            from sendgrid.helpers.mail import Content, Email, Mail, ReplyTo, To
            api_key = getattr(settings, "EMAIL_HOST_PASSWORD", None) or os.getenv("SENDGRID_API_KEY")
            if not api_key:
                raise CommandError("SendGrid API key not configured")
            client = SendGridAPIClient(api_key)
        elif guard:
            self.stdout.write(f"note: --send is refused until the proposal of {review['ref']} is stored")

        count = review["members"] if review["stored"] and review["members"] else master_count
        for c, email, source, kind, code, first in batch:
            subject, body = render(c, email, kind, code, names[code], count, review["opens"],
                                   first if kind == "joined" else None, postal or "[postal address]")
            if not opts["send"]:
                self.stdout.write("=" * 72)
                self.stdout.write(f"From: {opts['from_name']} <{opts['from_email']}>")
                self.stdout.write(f"To: {email}   ({source}, {kind}, {code})")
                self.stdout.write(f"Subject: {subject}")
                self.stdout.write("")
                self.stdout.write(body)
                continue
            message = Mail(from_email=Email(opts["from_email"], opts["from_name"]), to_emails=To(email),
                           subject=subject, plain_text_content=Content("text/plain", body))
            message.reply_to = ReplyTo(reply_to)
            try:
                status = str(client.send(message).status_code)
            except Exception as exc:  # noqa: BLE001
                status = f"error: {str(exc)[:120]}"
            append_log({"company_id": c.id, "company": c.name, "email": email, "source": source, "kind": kind,
                        "index": code, "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "status": status})
            self.stdout.write(f"{status:>10}  {c.name} <{email}>  ({kind})")

        if not opts["send"]:
            self.stdout.write("=" * 72)
            self.stdout.write(f"dry run: {len(batch)} rendered, nothing sent. Add --send to send this batch.")
