"""IR outreach: ask each company to check and link its profile.

    python manage.py send_ir_outreach --dry-run             # render the next batch, send nothing
    python manage.py send_ir_outreach --dry-run --limit 3
    python manage.py send_ir_outreach --send --limit 20     # send the next 20 not yet contacted
    python manage.py send_ir_outreach --status               # counts

One email per company, ever: every send is appended to OUTREACH_LOG and a
company in the log is skipped on later runs. Bounces and replies are not
tracked here; they land in the reply-to mailbox. Whoever replies "no thanks"
to any of our emails goes into DO_NOT_CONTACT (outreach/do_not_contact.csv on
the server, one company id or one address per line, # for notes), which
every outreach command reads (2026-12-08).

Canada's anti-spam law (CASL) applies to these messages. The addresses are
published business contacts and the message is relevant to the recipient's
role, which is the implied-consent case the law allows, provided the email
identifies the sender, carries a mailing address, and offers a way to opt
out. The footer supplies all three; refuse to send without an address.
"""
import csv
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.models import Company

SITE = "https://juniorminingintelligence.com"
OUTREACH_LOG = Path(settings.BASE_DIR) / "outreach" / "ir_outreach_log.csv"
DO_NOT_CONTACT = Path(settings.BASE_DIR) / "outreach" / "do_not_contact.csv"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


def clean_email(value: str) -> str:
    e = (value or "").strip()
    e = re.split(r"[,;\s]+", e)[0] if e else ""
    e = e.replace("%20", "")
    if not EMAIL_RE.match(e):
        return ""
    if re.search(r"\d{3,}$", e) or re.match(r"^\d{3,}", e):
        return ""
    return e.lower()


def do_not_contact(path: Path = DO_NOT_CONTACT) -> tuple[set[int], set[str]]:
    """(company ids, lower-cased addresses) nobody writes to again: the
    people who replied "no thanks" to any of our emails. A line is a company
    id or an address, anything after a comma a note; # starts a note line.
    The service-directory email matches addresses only (its ids are firms')."""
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


def pick_contact(c: Company) -> tuple[str, str]:
    """(email, source) — IR address first, then contact, then general."""
    for field in ("ir_contact_email", "contact_email", "general_email"):
        e = clean_email(getattr(c, field, ""))
        if e:
            return e, field
    return "", ""


def profile_url(c: Company) -> str:
    return f"{SITE}/companies/{c.id}-{c.slug}" if c.slug else f"{SITE}/companies/{c.id}"


def render(c: Company, email: str, source: str, sender_name: str, postal: str) -> tuple[str, str]:
    # `sender_name` is the From name; the signature is "The Editor" (2026-12-06).
    website = (c.website or "").rstrip("/")
    site_line = f" It links back to {website} for the source documents." if website else ""
    first = (c.ir_contact_name or "").strip().split(" ")[0] if source == "ir_contact_email" else ""
    greeting = f"Hi {first}," if first else "Hi there,"

    if source == "ir_contact_email":
        subject = f"{c.name} profile on Junior Mining Intelligence"
        body = f"""{greeting}

Junior Mining Intelligence is a free research site for junior mining investors. {c.name} has a profile on it:

{profile_url(c)}

It pulls together your projects, financings, resource estimates and news releases in one place.{site_line} Investors searching for {c.name} on Google are starting to land on it.

Two small asks:

1. If anything on the page is wrong or out of date, tell me and I will fix it the same day.
2. If you keep a list of research or investor resources on your site, a link to the profile would help investors find it, and it helps us keep the service free.

You can also claim the profile and manage it directly. Happy to set that up.

Thanks,
The Editor
Junior Mining Intelligence
{SITE}
"""
    else:
        subject = f"{c.name} investor profile, please forward to IR"
        body = f"""Hi,

Could you pass this to whoever handles investor relations at {c.name}?

Junior Mining Intelligence is a free research site for junior mining investors. {c.name} has a profile on it:

{profile_url(c)}

It brings together your projects, financings, resource estimates and news in one place.{site_line} If anything on it is wrong, I will fix it the same day. If you list investor resources on your site, a link to the profile helps investors find it.

Thanks,
The Editor
Junior Mining Intelligence
{SITE}
"""
    body += f"""
--
You are receiving this because {email} is published as {c.name}'s contact address. Reply "no thanks" and I will not write again.
Junior Mining Intelligence (jmi.rocks), {postal}
"""
    return subject, body


def read_log() -> dict[int, dict]:
    if not OUTREACH_LOG.exists():
        return {}
    with OUTREACH_LOG.open(newline="", encoding="utf-8") as fh:
        return {int(r["company_id"]): r for r in csv.DictReader(fh)}


def append_log(row: dict):
    OUTREACH_LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not OUTREACH_LOG.exists()
    with OUTREACH_LOG.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["company_id", "company", "email", "source", "sent_at", "status"])
        if new:
            w.writeheader()
        w.writerow(row)


class Command(BaseCommand):
    help = "Send (or preview) the IR outreach email to companies not yet contacted."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="render, send nothing (default)")
        parser.add_argument("--send", action="store_true", help="actually send")
        parser.add_argument("--status", action="store_true", help="show counts and exit")
        parser.add_argument("--limit", type=int, default=20, help="companies per run (default 20)")
        parser.add_argument("--company", type=int, help="only this company id")
        parser.add_argument("--from-email", default=os.getenv("OUTREACH_FROM_EMAIL", "info@juniorminingintelligence.com"))
        # Signed by the editor, not a person (owner, 2026-12-06, as the claim
        # outreach since 2026-12-02 and the directory outreach since
        # 2026-11-10): the From name is the site's and OUTREACH_FROM_NAME is
        # no longer read.
        parser.add_argument("--from-name", default="Junior Mining Intelligence")
        parser.add_argument("--reply-to", default=os.getenv("OUTREACH_REPLY_TO", ""))
        parser.add_argument("--postal", default=os.getenv("OUTREACH_POSTAL_ADDRESS", ""))

    def handle(self, *args, **opts):
        log = read_log()
        companies = Company.objects.filter(is_active=True).order_by("name")
        if opts["company"]:
            companies = companies.filter(id=opts["company"])
        queue = []
        no_email = 0
        refused = 0
        dnc_ids, dnc_emails = do_not_contact()
        for c in companies:
            email, source = pick_contact(c)
            if not email:
                no_email += 1
                continue
            if c.id in log:
                continue
            if c.id in dnc_ids or email in dnc_emails:
                refused += 1
                continue
            queue.append((c, email, source))

        self.stdout.write(f"contactable: {len(queue) + len(log)}  already sent: {len(log)}  "
                          f"remaining: {len(queue)}  no usable email: {no_email}  do not contact: {refused}")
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
            subject, body = render(c, email, source, opts["from_name"], postal or "[postal address]")
            if not opts["send"]:
                self.stdout.write("=" * 72)
                self.stdout.write(f"To: {email}   ({source})")
                self.stdout.write(f"From: {opts['from_name']} <{opts['from_email']}>   Reply-To: {reply_to or '(none)'}")
                self.stdout.write(f"Subject: {subject}")
                self.stdout.write("")
                self.stdout.write(body)
                continue
            message = Mail(
                from_email=Email(opts["from_email"], opts["from_name"]),
                to_emails=To(email),
                subject=subject,
                plain_text_content=Content("text/plain", body),
            )
            message.reply_to = ReplyTo(reply_to)
            try:
                resp = client.send(message)
                status = str(resp.status_code)
            except Exception as exc:  # noqa: BLE001
                status = f"error: {str(exc)[:120]}"
            append_log({
                "company_id": c.id, "company": c.name, "email": email, "source": source,
                "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": status,
            })
            self.stdout.write(f"{status:>10}  {c.name} <{email}>")

        if not opts["send"]:
            self.stdout.write("=" * 72)
            self.stdout.write(f"dry run: {len(batch)} rendered, nothing sent. Add --send to send this batch.")
