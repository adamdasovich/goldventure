"""
Onboard a service company or dealer from its website URL.

    python manage.py onboard_service_provider --url https://www.example.com             # free: pages + cost estimate
    python manage.py onboard_service_provider --url https://www.example.com --preview   # billed Claude call, writes nothing
    python manage.py onboard_service_provider --url https://www.example.com --apply [--kind dealer] [--draft]

--browser reads the site with Chromium instead of plain HTTP. --apply runs
the same checklist the admin page does (core/service_onboarding.py) and
prints it; run it as the service user so files land with the right owner:
    runuser -u goldventure -- venv/bin/python manage.py onboard_service_provider ...
"""

import json

from django.core.management.base import BaseCommand, CommandError

from core.models.services import ServiceOnboardingRun
from core.service_catalog import domain_of
from core.service_onboarding import (NeedsBrowser, OnboardingError, StepStop, call_claude, check_url,
                                     clean_extraction, cost_usd, estimate_cost_usd, read_site_browser,
                                     read_site_plain, run_onboarding)


class Command(BaseCommand):
    help = 'Onboard a service company or dealer from its website (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--url', required=True)
        parser.add_argument('--kind', choices=['auto', 'service', 'dealer'], default='auto')
        parser.add_argument('--browser', action='store_true', help='Read the site with Chromium')
        parser.add_argument('--preview', action='store_true', help='Ask Claude (billed) and print; write nothing')
        parser.add_argument('--apply', action='store_true', help='Run and save the onboarding')
        parser.add_argument('--draft', action='store_true', help='With --apply: save as a draft, not published')
        parser.add_argument('--provider', type=int, help='Fill in this firm (id) rather than match by name')

    def handle(self, *args, **opts):
        if opts['apply']:
            target = None
            if opts.get('provider'):
                from core.models.services import ServiceProvider
                target = ServiceProvider.objects.filter(pk=opts['provider'], is_deleted=False).first()
                if target is None:
                    raise CommandError(f"No firm {opts['provider']}")
            run = ServiceOnboardingRun.objects.create(url=opts['url'], kind=opts['kind'], publish=not opts['draft'],
                                                      provider=target)
            outcome = run_onboarding(run, browser=opts['browser'])
            if outcome == 'needs_browser':
                outcome = run_onboarding(run, browser=True)
            run.refresh_from_db()
            for step, info in (run.steps or {}).items():
                self.stdout.write(f"  {info.get('status', ''):8} {step}: {info.get('summary', '')}")
            self.stdout.write(f'run {run.id}: {outcome}, US${run.cost_usd}')
            return

        try:
            url, domain = check_url(opts['url'], target_id=opts.get('provider'))
        except StepStop as stop:
            raise CommandError(str(stop))
        try:
            pages = read_site_browser(url, domain) if opts['browser'] else read_site_plain(url, domain)
        except NeedsBrowser as nb:
            raise CommandError(f'{nb}: re-run with --browser')
        except OnboardingError as e:
            raise CommandError(str(e))
        for p in pages:
            self.stdout.write(f'  {len(p.text):6,} chars  {p.url}')
        self.stdout.write(f'{domain_of(url)}: {len(pages)} pages, estimate US${estimate_cost_usd(pages)}')
        if not opts['preview']:
            self.stdout.write('Dry run. --preview asks Claude (billed) without writing; --apply saves.')
            return
        raw, usage = call_claude(url, pages)
        clean, notes = clean_extraction(raw, pages)
        self.stdout.write(json.dumps(clean, indent=1, ensure_ascii=False))
        for n in notes:
            self.stdout.write(f'  dropped: {n}')
        self.stdout.write(f"US${cost_usd(usage['model'], usage['input_tokens'], usage['output_tokens'])} "
                          f"({usage['input_tokens']:,} in, {usage['output_tokens']:,} out). Nothing written.")
