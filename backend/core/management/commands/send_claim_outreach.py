"""Issuer claim outreach: companies raising money now, asked to claim their page.

    python manage.py send_claim_outreach                     # dry run: render the next batch
    python manage.py send_claim_outreach --limit 3
    python manage.py send_claim_outreach --company 38        # one company
    python manage.py send_claim_outreach --status            # counts
    python manage.py send_claim_outreach --send --limit 10   # send the next 10

Written 2026-12-02 from the growth review. A company with an open financing
wants attention this month, and its page here already holds its round, its
releases and its documents. The email quotes that record (not audience
numbers, which are small), and asks two things: claim the page (free during
the beta; the company then edits it, posts its documents and events) and
link it from the company's investor page. Same rails as send_ir_outreach:
the published contact address, a CASL footer with the postal address and an
opt-out line, SendGrid, one email per company ever (its own log), and a
company the IR campaign wrote to in the last COOL_OFF_DAYS is skipped so no
company gets two of ours in a month. A dry run by default: nothing is sent
without --send, and the owner decides when that is.
"""
import csv
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.management.commands.send_ir_outreach import (
    OUTREACH_LOG as IR_LOG, SITE, pick_contact, profile_url, read_log as read_ir_log,
)
from core.models import Company, CompanyAccessRequest, Document, Financing, NewsRelease
from core.money import financing_amount

CLAIM_LOG = Path(settings.BASE_DIR) / "outreach" / "claim_outreach_log.csv"
# A round announced in this window and not closed is "raising now".
OPEN_ROUND_DAYS = 120
COOL_OFF_DAYS = 30
TECHNICAL_TYPES = ("ni43101", "pea", "technical_report")


def read_log() -> dict[int, dict]:
    if not CLAIM_LOG.exists():
        return {}
    with CLAIM_LOG.open(newline="", encoding="utf-8") as fh:
        return {int(r["company_id"]): r for r in csv.DictReader(fh)}


def append_log(row: dict):
    CLAIM_LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not CLAIM_LOG.exists()
    with CLAIM_LOG.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["company_id", "company", "email", "source", "sent_at", "status"])
        if new:
            w.writeheader()
        w.writerow(row)


def _recent_ir(now) -> set[int]:
    """Companies the IR campaign wrote to within COOL_OFF_DAYS."""
    out = set()
    if not IR_LOG.exists():
        return out
    for cid, row in read_ir_log().items():
        try:
            sent = datetime.fromisoformat(row.get("sent_at", ""))
        except ValueError:
            continue
        if sent.tzinfo is None:
            sent = sent.replace(tzinfo=timezone.utc)
        if now - sent <= timedelta(days=COOL_OFF_DAYS):
            out.add(cid)
    return out


def record(c: Company, today) -> dict:
    """What the page holds for `c`, from its own rows."""
    rnd = (Financing.objects.filter(company=c, is_deleted=False, is_closed=False,
                                    announced_date__gte=today - timedelta(days=OPEN_ROUND_DAYS))
           .exclude(status="cancelled").order_by("-announced_date").first())
    releases = NewsRelease.objects.filter(company=c, release_date__gte=today - timedelta(days=365)).count()
    technical = Document.objects.filter(company=c, document_type__in=TECHNICAL_TYPES).count()
    deck = (Document.objects.filter(company=c, document_type="presentation", document_date__isnull=False)
            .order_by("-document_date").first())
    return {"round": rnd, "releases": releases, "technical": technical, "deck": deck}


def render(c: Company, email: str, rec: dict, postal: str) -> tuple[str, str]:
    rnd = rec["round"]
    raise_line = ""
    if rnd is not None:
        # The round's own currency, read from the listing as the digest
        # does (amount_raised_usd is a misnomer; core/money.py).
        amount = financing_amount(rnd.amount_raised_usd, c.exchange) if rnd.amount_raised_usd else ""
        raise_line = (f"Your {rnd.get_financing_type_display().lower()}"
                      f"{' of ' + amount if amount else ''}, announced "
                      f"{rnd.announced_date:%B} {rnd.announced_date.day}, is on the page and on our "
                      f"Open Financings list, where investors look for rounds to join.")
    facts = []
    if rec["releases"]:
        facts.append(f"{rec['releases']} news releases from the last twelve months")
    if rec["technical"]:
        facts.append(f"{rec['technical']} technical report{'s' if rec['technical'] != 1 else ''}")
    if rec["deck"] is not None:
        d = rec["deck"].document_date
        facts.append(f"your corporate presentation dated {d:%B} {d.year}")
    facts_line = (f"It also holds {', '.join(facts[:-1])}{' and ' if len(facts) > 1 else ''}{facts[-1]}."
                  if facts else "")
    subject = f"{c.name}: your page on Junior Mining Intelligence"
    body = f"""Hi,

Could you pass this to whoever handles investor relations at {c.name}?

{c.name} has a page on Junior Mining Intelligence, a free research site for junior mining investors:

{profile_url(c)}

{raise_line} {facts_line}

Two things would help investors who find you there:

1. Claim the page. It is free during our beta. Once claimed, your team can correct anything on it, post documents and presentations, and list events, so investors see your current material rather than ours. "Register as Company Representative", on the page's Overview tab, starts it.
2. If your investor page lists research resources, a link to your page here helps investors find it.

If anything on the page is wrong, reply and I will fix it the same day.

Thanks,
The Editor
Junior Mining Intelligence
{SITE}
"""
    body = body.replace("\n\n \n", "\n\n").replace("\n\n\n", "\n\n")
    body += f"""
--
You are receiving this because {email} is published as {c.name}'s contact address. Reply "no thanks" and I will not write again.
Junior Mining Intelligence, {postal}
"""
    return subject, body


class Command(BaseCommand):
    help = "Send (or preview) the claim email to companies with an open financing. Dry run by default."

    def add_arguments(self, parser):
        parser.add_argument("--send", action="store_true", help="actually send (default: dry run)")
        parser.add_argument("--status", action="store_true", help="show counts and exit")
        parser.add_argument("--limit", type=int, default=10, help="companies per run (default 10)")
        parser.add_argument("--company", type=int, help="only this company id")
        parser.add_argument("--from-email", default=os.getenv("OUTREACH_FROM_EMAIL", "info@juniorminingintelligence.com"))
        # Signed by the editor, not a person (owner, 2026-12-02, as the
        # directory outreach since 2026-11-10): the From name is the site's
        # and OUTREACH_FROM_NAME (the IR outreach's) is not read.
        parser.add_argument("--from-name", default="Junior Mining Intelligence")
        parser.add_argument("--reply-to", default=os.getenv("OUTREACH_REPLY_TO", ""))
        parser.add_argument("--postal", default=os.getenv("OUTREACH_POSTAL_ADDRESS", ""))

    def handle(self, *args, **opts):
        now = datetime.now(timezone.utc)
        today = now.date()
        log = read_log()
        recent_ir = _recent_ir(now)
        claimed = set(CompanyAccessRequest.objects.filter(status__in=("approved", "pending"))
                      .values_list("company_id", flat=True))
        raising = set(Financing.objects.filter(is_deleted=False, is_closed=False,
                                               announced_date__gte=today - timedelta(days=OPEN_ROUND_DAYS))
                      .exclude(status="cancelled").values_list("company_id", flat=True))
        companies = Company.objects.filter(is_active=True, is_deleted=False, id__in=raising).order_by("name")
        if opts["company"]:
            companies = Company.objects.filter(id=opts["company"])

        queue, skipped = [], {"claimed": 0, "sent_before": 0, "ir_recent": 0, "no_email": 0}
        for c in companies:
            if c.id in claimed:
                skipped["claimed"] += 1
                continue
            if c.id in log:
                skipped["sent_before"] += 1
                continue
            if c.id in recent_ir:
                skipped["ir_recent"] += 1
                continue
            email, source = pick_contact(c)
            if not email:
                skipped["no_email"] += 1
                continue
            queue.append((c, email, source))

        self.stdout.write(f"raising now: {len(raising)}  to write: {len(queue)}  "
                          + "  ".join(f"{k}: {v}" for k, v in skipped.items()))
        if opts["status"]:
            return

        batch = queue[: opts["limit"]]
        postal = (opts["postal"] or "").strip()
        reply_to = (opts["reply_to"] or "").strip()
        if opts["send"]:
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

        for c, email, source in batch:
            subject, body = render(c, email, record(c, today), postal or "[postal address]")
            if not opts["send"]:
                self.stdout.write("=" * 72)
                self.stdout.write(f"From: {opts['from_name']} <{opts['from_email']}>")
                self.stdout.write(f"To: {email}   ({source})")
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
            append_log({"company_id": c.id, "company": c.name, "email": email, "source": source,
                        "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": status})
            self.stdout.write(f"{status:>10}  {c.name} <{email}>")

        if not opts["send"]:
            self.stdout.write("=" * 72)
            self.stdout.write(f"dry run: {len(batch)} rendered, nothing sent. Add --send to send this batch.")
