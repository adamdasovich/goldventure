"""Directory outreach: tell each firm its profile exists and invite it to claim it.

    python manage.py send_directory_outreach --status
    python manage.py send_directory_outreach                      # dry run: render the next batch
    python manage.py send_directory_outreach --send --limit 10    # send the next 10 not yet contacted
    python manage.py send_directory_outreach --draft 1,3,39       # the text for firms the owner emails himself

One email per firm, ever: every send is appended to OUTREACH_LOG and a firm
in the log is skipped on later runs. A firm is contactable when it is public,
not yet claimed, and has a published address on record (its general email,
else an office email, both read from its own website by the onboarding).
The large firms the owner writes to himself have no address on record, so
they are never sent; --draft renders their text without sending.

CASL: the addresses are published business contacts and the message is
relevant to the firm's business, the implied-consent case the law allows,
provided the email identifies the sender, carries a mailing address and
offers a way to opt out. The footer supplies all three; nothing is sent
without a postal address.
"""
import csv
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Max

from core.management.commands.send_ir_outreach import clean_email, do_not_contact

SITE = "https://juniorminingintelligence.com"
OUTREACH_LOG = Path(settings.BASE_DIR) / "outreach" / "directory_outreach_log.csv"
MIN_MENTIONS = 5


def evidence(p) -> dict:
    """The firm's own numbers, as its profile shows them."""
    from core.models.services import ServiceMention
    from core.service_directory import mention_filter
    from core.trading_calendar import today_et

    since = today_et() - timedelta(days=365)
    counted = p.mentions.filter(mention_filter(), mentioned_on__gte=since)
    labels = dict(ServiceMention.ROLES)
    roles = [(labels.get(r["role"], r["role"]).lower(), r["n"])
             for r in counted.values("role").annotate(n=Count("id")).order_by("-n")]
    companies = list(counted.values("company__name").annotate(n=Count("id"), last=Max("mentioned_on"))
                     .order_by("-n", "-last").values_list("company__name", flat=True)[:3])
    return {"named": counted.count(), "companies": counted.values("company_id").distinct().count(),
            "roles": roles, "examples": companies}


def contact(p) -> str:
    e = clean_email(p.general_email)
    if e:
        return e
    for o in p.offices.all():
        e = clean_email(o.email)
        if e:
            return e
    return ""


def _list(names):
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def render(p, ev: dict, email: str, sender_name: str, postal: str) -> tuple[str, str]:
    url = f"{SITE}{p.profile_path}"
    dealer = p.kind == "dealer"
    # The leading role only: a breakdown shows the extractor's stray roles
    # ("laboratory" for an engineering firm) to the one reader who knows.
    if len(ev["roles"]) == 1:
        roles = f", as their {ev['roles'][0][0]}"
    elif ev["roles"]:
        roles = f", mostly as their {ev['roles'][0][0]}"
    else:
        roles = ""
    examples = f". They include {_list(ev['examples'])}".rstrip(".") if ev["examples"] else ""
    where = f" (it takes a work email at {p.domain})" if p.domain else ""
    subject = f"{p.name} in the Junior Mining Intelligence directory"
    body = f"""Hi,

I'm the editor of Junior Mining Intelligence, a free research site for junior mining investors. In the last 12 months, {ev['companies']} junior mining companies named {p.name} in {ev['named']} of their news releases{roles}{examples}.

Those mentions are now on a free profile in our new directory of {"investment dealers" if dealer else "service companies"} that work with junior miners:

{url}

Each entry quotes the sentence from the company's release and links to the release itself.

From the "Is this your firm?" box on the page, you can claim the profile{where} and add your description, services, offices and contacts, correct anything we have wrong, or ask us to take the page down. The profile is free.

If this isn't the right inbox, I'd be grateful if you passed it to whoever handles marketing or business development.

Thanks,
The Editor
Junior Mining Intelligence
{SITE}
"""
    reason = (f"{email} is published on {p.domain} as {possessive(p.name)} contact address" if email and p.domain
              else f"you work with {p.name}")
    body += f"""
--
You are receiving this because {reason}. Reply "no thanks" and I will not write again.
Junior Mining Intelligence (jmi.rocks), {postal}
"""
    return subject, body


def read_log() -> dict[int, dict]:
    if not OUTREACH_LOG.exists():
        return {}
    with OUTREACH_LOG.open(newline="", encoding="utf-8") as fh:
        return {int(r["provider_id"]): r for r in csv.DictReader(fh)}


def append_log(row: dict):
    OUTREACH_LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not OUTREACH_LOG.exists()
    with OUTREACH_LOG.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["provider_id", "provider", "email", "sent_at", "status"])
        if new:
            w.writeheader()
        w.writerow(row)


class Command(BaseCommand):
    help = "Send (or preview) the directory claim invitation to firms not yet contacted."

    def add_arguments(self, parser):
        parser.add_argument("--send", action="store_true", help="actually send (default: dry run)")
        parser.add_argument("--status", action="store_true", help="show counts and exit")
        parser.add_argument("--limit", type=int, default=10, help="firms per run (default 10)")
        parser.add_argument("--provider", type=int, help="only this firm id")
        parser.add_argument("--draft", default="", help="comma-separated firm ids: print their text, send nothing")
        parser.add_argument("--from-email", default=os.getenv("OUTREACH_FROM_EMAIL", "info@juniorminingintelligence.com"))
        # Signed by the editor, not a person (owner, 2026-11-10), so the From
        # name is the site's and OUTREACH_FROM_NAME (the IR outreach's) is not read.
        parser.add_argument("--from-name", default="Junior Mining Intelligence")
        parser.add_argument("--reply-to", default=os.getenv("OUTREACH_REPLY_TO", ""))
        parser.add_argument("--postal", default=os.getenv("OUTREACH_POSTAL_ADDRESS", ""))

    def handle(self, *args, **opts):
        from core.service_directory import visible

        postal = (opts["postal"] or "").strip()
        if opts["draft"]:
            ids = [int(x) for x in opts["draft"].split(",") if x.strip().isdigit()]
            for p in visible().filter(id__in=ids).order_by("name"):
                subject, body = render(p, evidence(p), "", opts["from_name"], postal or "[postal address]")
                self.stdout.write("=" * 72)
                self.stdout.write(f"{p.name} (id {p.id})   Subject: {subject}\n")
                self.stdout.write(body)
            return

        log = read_log()
        firms = visible().filter(status="unclaimed").prefetch_related("offices").order_by("name")
        if opts["provider"]:
            firms = firms.filter(id=opts["provider"])
        queue, no_email, few = [], 0, 0
        # Addresses only: the file's ids are companies', not firms'.
        dnc_emails = do_not_contact()[1]
        refused = 0
        for p in firms:
            if p.id in log:
                continue
            email = contact(p)
            if not email:
                no_email += 1
                continue
            if email.lower() in dnc_emails:
                refused += 1
                continue
            ev = evidence(p)
            if ev["named"] < MIN_MENTIONS:
                few += 1
                continue
            queue.append((p, email, ev))
        queue.sort(key=lambda t: -t[2]["companies"])
        self.stdout.write(f"contactable: {len(queue)}  already sent: {len(log)}  no address on record: {no_email}  "
                          f"under {MIN_MENTIONS} mentions: {few}  do not contact: {refused}")
        if opts["status"]:
            for p, email, ev in queue:
                self.stdout.write(f"  {ev['companies']:4} companies  {p.name} <{email}>")
            return

        batch = queue[: opts["limit"]]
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

        for p, email, ev in batch:
            subject, body = render(p, ev, email, opts["from_name"], postal or "[postal address]")
            if not opts["send"]:
                self.stdout.write("=" * 72)
                self.stdout.write(f"To: {email}")
                self.stdout.write(f"From: {opts['from_name']} <{opts['from_email']}>   Reply-To: {reply_to or '(none)'}")
                self.stdout.write(f"Subject: {subject}\n")
                self.stdout.write(body)
                continue
            message = Mail(from_email=Email(opts["from_email"], opts["from_name"]), to_emails=To(email),
                           subject=subject, plain_text_content=Content("text/plain", body))
            message.reply_to = ReplyTo(reply_to)
            try:
                status = str(client.send(message).status_code)
            except Exception as exc:  # noqa: BLE001
                status = f"error: {str(exc)[:120]}"
            append_log({"provider_id": p.id, "provider": p.name, "email": email,
                        "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": status})
            self.stdout.write(f"{status:>10}  {p.name} <{email}>")

        if not opts["send"]:
            self.stdout.write("=" * 72)
            self.stdout.write(f"dry run: {len(batch)} rendered, nothing sent. Add --send to send this batch.")
