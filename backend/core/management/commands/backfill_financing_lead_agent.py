"""Fill Financing.lead_agent from Claude's read of the round's own releases.

417 of 451 live rounds had no lead agent on 2026-09-28, #39 among them
although its release says "Led by Canaccord Genuity". Most were recorded
before the form pre-filled the agent from the extraction (2026-09-24);
the flags linked to 27 of them carry an extracted lead_agent.

Only the extraction is used. A headline's "led by" names investors as
often as agents ("Led by Michael Gentile", "Led by a Strategic Investor"),
and a finder is not a lead agent, so answers naming only a finder are
skipped. Where the round's flags disagree, the final closing's answer wins,
then the source flag's, then the longest.

    manage.py backfill_financing_lead_agent            # list what would be set
    manage.py backfill_financing_lead_agent --apply    # set it, after a JSON backup

Only blank lead_agent values are written; nothing is overwritten.

Run it AFTER `audit_superseded_flags --apply`. A 'Superseded:' link made
before the check existed can sit on the wrong round (22 of 195 on
2026-09-28, e.g. Oroco 1409 on #39 instead of #471), and its agent belongs
to that other round. Such links are skipped here unless the checked rule
(supersede_recorded_flags.recorded_round) still picks this round, so an
early run cannot write a wrong agent, but it fills fewer rounds than it
will once the audit has relinked them. On 2026-09-28 two of 24 rounds took
their only agent from such a link: Silver Tiger #155 (flag 1402, which
belongs to #421) and Trident #216 (flag 1210, which belongs to #508).
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction

from core.management.commands.repair_financing_records import write_backup
from core.management.commands.supersede_recorded_flags import recorded_round
from core.models import Financing, NewsReleaseFlag

MAX_LEN = Financing._meta.get_field('lead_agent').max_length
# supersede_recorded_flags' and audit_superseded_flags' default window.
SUPERSEDE_WINDOW = timedelta(days=240)


def trusted_link(flag: NewsReleaseFlag, financing: Financing) -> bool:
    """False for a 'Superseded:' link the checked rule would not make to
    `financing`; its extraction describes another round's terms."""
    if not (flag.review_notes or '').startswith('Superseded:'):
        return True
    pick, _ = recorded_round(flag, SUPERSEDE_WINDOW)
    return pick is not None and pick.id == financing.id


def agent_from_flags(financing: Financing, flags: list) -> str:
    answers = []
    for flag in flags:
        terms = flag.extracted_terms or {}
        agent = (terms.get('lead_agent') or '').strip()
        if not agent or 'finder' in agent.lower():
            continue
        rank = (terms.get('stage') == 'final_closing', flag.id == financing.source_news_flag_id, len(agent))
        answers.append((rank, agent))
    if not answers:
        return ''
    return max(answers)[1][:MAX_LEN]


class Command(BaseCommand):
    help = 'Fill blank Financing.lead_agent from the extracted terms of its flags (dry run unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **opts):
        plan = []
        untrusted = []
        for financing in Financing.objects.filter(is_deleted=False, lead_agent='').select_related('company').order_by('id'):
            flags = list(NewsReleaseFlag.objects.filter(created_financing=financing)
                         .select_related('news_release').defer('news_release__search_vector'))
            if financing.source_news_flag_id and all(f.id != financing.source_news_flag_id for f in flags):
                source = (NewsReleaseFlag.objects.select_related('news_release').defer('news_release__search_vector')
                          .filter(id=financing.source_news_flag_id).first())
                if source is not None:
                    flags.append(source)
            kept = [f for f in flags if trusted_link(f, financing)]
            untrusted += [(f, financing) for f in flags if f not in kept and (f.extracted_terms or {}).get('lead_agent')]
            agent = agent_from_flags(financing, kept)
            if agent:
                plan.append((financing, agent))
                self.stdout.write(f'  #{financing.id:<5} {financing.company.name[:26]:<26} -> {agent}')
        for flag, financing in untrusted:
            self.stdout.write(f'  skipped flag #{flag.id} on #{financing.id}: its Superseded: link fails the '
                              f'check; run audit_superseded_flags --apply first')
        self.stdout.write(f'{len(plan)} round(s) would get a lead agent')
        if not opts['apply'] or not plan:
            if not opts['apply']:
                self.stdout.write('Dry run. Re-run with --apply to write them after a backup.')
            return

        path = write_backup('backfill_financing_lead_agent', {
            'financings': [{'id': f.id, 'lead_agent': f.lead_agent} for f, _ in plan],
        })
        self.stdout.write(f'Backup: {path}')
        with transaction.atomic():
            for financing, agent in plan:
                # Re-checked inside the write: a reviewer may have filled it
                # since the list was built.
                Financing.objects.filter(id=financing.id, lead_agent='').update(lead_agent=agent)
        self.stdout.write(self.style.SUCCESS(f'{len(plan)} lead agent(s) set'))
