"""
Extract structured resource and economic data from already-processed documents.

Why this exists
---------------
`gpu_worker.py` chunks and embeds documents for semantic search but performs no
structured extraction — across 2,286 completed jobs it produced 2 ResourceEstimate
rows and zero EconomicStudy rows. That is why Grade Ranker, Resource Growth,
EV/oz and P/NAV are hollow: they read `resource_estimates` and `economic_studies`,
which the GPU pipeline never writes.

The text those tables need is already in Postgres. 129 technical reports have
been chunked — roughly 62.7M characters — so extraction needs Claude over
existing rows, not another GPU run and not a re-download.

Cost control
------------
Sending whole reports would be enormous and mostly wasted: a 500-page NI 43-101
is overwhelmingly geology narrative, and the resource and economic figures sit in
a handful of sections. Chunks are scored against the vocabulary those sections
use and only the top-scoring ones are sent, which keeps a document to a few tens
of thousands of tokens instead of hundreds of thousands.

Usage
-----
    python manage.py extract_resources --dry-run --limit 3
    python manage.py extract_resources --limit 10
    python manage.py extract_resources
"""

import json
import re
import time
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import (
    Document, DocumentChunk, EconomicStudy, Project, ResourceEstimate,
)

# Sections that carry the numbers we want, in the words those sections use.
# Weighted: a chunk naming a resource category is far more likely to hold a
# resource table than one that merely mentions gold.
CHUNK_SIGNALS = [
    (10, re.compile(r'\b(measured|indicated|inferred)\s+(and\s+indicated\s+)?(mineral\s+)?resource', re.I)),
    (10, re.compile(r'\bmineral\s+resource\s+(estimate|statement|summary)', re.I)),
    (9, re.compile(r'\b(proven|probable)\s+(mineral\s+)?reserve', re.I)),
    (8, re.compile(r'\bcut-?off\s+grade', re.I)),
    (8, re.compile(r'\bcontained\s+(gold|silver|copper|metal|ounces)', re.I)),
    (7, re.compile(r'\bnet\s+present\s+value|\bNPV\b|\bafter-?tax\s+NPV', re.I)),
    (7, re.compile(r'\binternal\s+rate\s+of\s+return|\bIRR\b', re.I)),
    (6, re.compile(r'\ball-?in\s+sustaining\s+cost|\bAISC\b', re.I)),
    (6, re.compile(r'\binitial\s+capital|\bcapex\b|\bpayback\s+period', re.I)),
    (6, re.compile(r'\bmine\s+life|\bannual\s+production', re.I)),
    (5, re.compile(r'\b(gold|silver)\s+price\s+(assumption|of\s+US\$)', re.I)),
    (5, re.compile(r'\bg/t\b|\bgrams?\s+per\s+tonne\b', re.I)),
    (4, re.compile(r'\btonnes?\b|\bMt\b|\bmillion\s+tonnes', re.I)),
]

# Roughly 4 characters per token; enough headroom for the biggest reports
# without sending an entire document.
MAX_CONTEXT_CHARS = 120_000

EXTRACTION_PROMPT = """You are reading excerpts from a mining technical report (NI 43-101, PEA, or similar).

Extract ONLY figures that are explicitly stated in the text. Do not calculate,
infer, or estimate any value. If a field is not stated, use null. It is far
better to return null than a plausible-looking number that is not in the text.

Return ONLY a JSON object, no prose and no markdown fence, in exactly this shape:

{
  "project_name": "<the project this report covers, or null>",
  "country": "<country, or null>",
  "primary_commodity": "<gold|silver|copper|zinc|lead|nickel|cobalt|lithium|uranium|graphite|manganese|rare_earths|platinum|palladium|iron_ore|tin|vanadium|tungsten|molybdenum|antimony|niobium|tantalum|multi_metal|other, or null>",
  "report_date": "<YYYY-MM-DD of the report, or null>",
  "effective_date": "<YYYY-MM-DD effective date of the estimate, or null>",
  "qualified_person": "<lead QP name, or null>",
  "mineral_resources": [
    {
      "category": "<measured|indicated|mni|inferred|proven|probable>",
      "tonnes": <number of tonnes, not millions - convert Mt to tonnes>,
      "gold_grade_gpt": <number or null>,
      "gold_ounces": <TROY OUNCES, not thousands - see units rule>,
      "silver_grade_gpt": <number or null>,
      "silver_ounces": <TROY OUNCES, not thousands - see units rule>,
      "copper_grade_pct": <number or null>,
      "cutoff_grade": <number or null>
    }
  ],
  "economic_study": {
    "study_type": "<pea|pfs|fs, or null if this is not an economic study>",
    "release_date": "<YYYY-MM-DD or null>",
    "currency": "<ISO code of the currency the report writes beside the NPV and initial capex (CAD, USD, AUD ...), or null>",
    "npv_5_usd_millions": <number or null>,
    "irr_percent": <number or null>,
    "payback_years": <number or null>,
    "mine_life_years": <number or null>,
    "annual_production_oz": <number or null>,
    "aisc_per_oz": <number or null>,
    "initial_capex_usd_millions": <number or null>,
    "gold_price_assumption": <number or null>
  }
}

Rules:
- UNITS ARE THE MOST COMMON ERROR. Resource tables almost always report
  contained metal in THOUSANDS of ounces, under headings like "koz",
  "'000 oz", "Au (koz)" or "Contained Gold (thousand ounces)". Convert to
  whole troy ounces: a table reading "1,145" under "koz" is 1145000, NOT 1145.
  Likewise "Moz" or "million ounces": "1.15 Moz" is 1150000.
- Sanity-check every resource row before returning it: tonnes x grade(g/t) / 31.1035
  should approximately equal your ounces figure. If it does not, you have a
  unit error - fix it rather than returning the mismatched numbers.
- "tonnes" must be in tonnes. If the report says "12.4 Mt", return 12400000.
- Use "mni" for a combined Measured & Indicated row.
- Return an empty mineral_resources list if the excerpts contain no resource table.
- Set economic_study.study_type to null if the excerpts contain no economic study.
- npv_5_usd_millions and initial_capex_usd_millions are the figures in the
  currency the report states them in, despite their names: never convert
  between currencies. economic_study.currency is "CAD" when the report
  writes them in Canadian dollars (C$, CAD, Cdn$), "USD" for US dollars
  (US$, USD), the ISO code of any other currency it writes them in ("AUD"
  for A$), null when the text does not say.
- Never repeat a Measured & Indicated total as separate Measured and Indicated rows.
- If the message lists the company's projects already on file and the report
  covers one of them, return that project_name exactly as listed."""


class Command(BaseCommand):
    help = "Extract resource estimates and economic studies from processed document text."

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=0,
                            help="Stop after this many documents. 0 = all.")
        parser.add_argument('--dry-run', action='store_true',
                            help="Extract and report without writing to the database.")
        parser.add_argument('--model', default='claude-opus-5',
                            help="Claude model id (default: claude-opus-5).")
        parser.add_argument('--document-id', type=int,
                            help="Process a single document, for debugging.")
        parser.add_argument('--redo', action='store_true',
                            help="Re-extract documents that already produced a resource estimate.")
        parser.add_argument('--unmarked', action='store_true',
                            help="Only reports `extract_resources` has never read (resources_extracted_at "
                                 "empty), whether or not they produced a row: the nightly task's selection.")
        parser.add_argument('--max-cost', type=float, default=0,
                            help="Stop before the next report once the run's own cost (Opus 5 list rates) "
                                 "reaches this many US dollars. 0 = no cap.")
        parser.add_argument('--newest-first', action='store_true',
                            help="Take the newest documents first (with --limit).")

    # ------------------------------------------------------------------

    def handle(self, *args, **opts):
        import anthropic
        from django.conf import settings

        self.client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        self.model = opts['model']
        self.dry_run = opts['dry_run']

        documents = self._target_documents(opts)
        total = len(documents)
        self.stdout.write(f"{total} document(s) to extract with {self.model}\n")
        if not total:
            return

        stats = {'resources': 0, 'studies': 0, 'empty': 0, 'failed': 0,
                 'in_tokens': 0, 'out_tokens': 0}
        started = time.time()

        in_a_row = 0
        for i, document in enumerate(documents, 1):
            cost_now = stats['in_tokens'] / 1e6 * 5 + stats['out_tokens'] / 1e6 * 25
            if opts.get('max_cost') and cost_now >= opts['max_cost']:
                self.stdout.write(self.style.WARNING(
                    f"Stopped at {i - 1}/{total}: the run has cost ~${cost_now:.2f}, its cap is ${opts['max_cost']:.2f}."))
                break
            label = f"[{i}/{total}] {document.company.name[:26]:26s}"
            try:
                self._extract_one(document, label, stats)
                in_a_row = 0
            except Exception as exc:
                stats['failed'] += 1
                in_a_row += 1
                self.stderr.write(self.style.ERROR(f"{label} FAILED: {type(exc).__name__}: {exc}"))
                # Three in a row is a credit or an outage, not three bad reports (2026-12-06).
                if in_a_row >= 3:
                    self.stderr.write(self.style.ERROR(f"Stopped at {i}/{total}: three failures in a row."))
                    break

        elapsed = time.time() - started
        self.stdout.write(self.style.SUCCESS(
            f"\nDone in {elapsed:.0f}s — {stats['resources']} resource estimates, "
            f"{stats['studies']} economic studies, {stats['empty']} with nothing to extract, "
            f"{stats['failed']} failed"
        ))
        # Priced at claude-opus-5 list rates so the run reports its own cost.
        cost = stats['in_tokens'] / 1e6 * 5 + stats['out_tokens'] / 1e6 * 25
        self.stdout.write(
            f"Tokens: {stats['in_tokens']:,} in / {stats['out_tokens']:,} out "
            f"(~${cost:.2f} at Opus 5 list rates)"
        )
        if self.dry_run:
            self.stdout.write(self.style.NOTICE("Dry run — nothing written."))

    # ------------------------------------------------------------------

    def _target_documents(self, opts):
        qs = Document.objects.filter(
            document_type__in=('ni43101', 'pea', 'technical_report')
        ).select_related('company').order_by('id')

        if opts.get('document_id'):
            return list(qs.filter(id=opts['document_id']))

        # Only documents whose text we actually hold.
        with_chunks = DocumentChunk.objects.values_list('document_id', flat=True).distinct()
        qs = qs.filter(id__in=with_chunks)

        if not opts['redo']:
            done = ResourceEstimate.objects.filter(
                report_url__startswith='doc:'
            ).values_list('report_url', flat=True)
            already = {int(u.split(':', 1)[1]) for u in done if u.split(':', 1)[1].isdigit()}
            qs = qs.exclude(id__in=already)

        if opts.get('unmarked'):
            qs = qs.filter(resources_extracted_at__isnull=True)
        if opts.get('newest_first'):
            qs = qs.order_by('-id')
        documents = list(qs)
        if opts['limit']:
            documents = documents[:opts['limit']]
        return documents

    def _select_context(self, document):
        """Pick the chunks most likely to contain resource and economic tables."""
        chunks = list(
            DocumentChunk.objects.filter(document=document)
            .order_by('chunk_index')
            .values('chunk_index', 'text')
        )
        scored = []
        for chunk in chunks:
            text = chunk['text'] or ''
            score = sum(weight for weight, pattern in CHUNK_SIGNALS if pattern.search(text))
            if score:
                scored.append((score, chunk['chunk_index'], text))

        scored.sort(key=lambda row: (-row[0], row[1]))

        selected, size = [], 0
        for score, index, text in scored:
            if size + len(text) > MAX_CONTEXT_CHARS:
                continue
            selected.append((index, text))
            size += len(text)

        # Restore document order so tables read the way they were written.
        selected.sort(key=lambda row: row[0])
        return "\n\n---\n\n".join(text for _, text in selected), len(selected), len(chunks)

    def _ask_claude(self, context, known_projects=()):
        """Call Claude and return parsed JSON, or None."""
        # The model never saw the company's existing projects, so it named the
        # asset however the report did and _resolve_project created a new row
        # whenever that spelling shared no identity tokens with the stored one.
        # Listing them lets it answer with the stored name.
        known = ''
        if known_projects:
            known = (
                "Projects already on file for this company:\n"
                + "\n".join(f"- {name}" for name in known_projects)
                + "\n\n"
            )
        # max_tokens caps thinking AND response text together on Claude Opus 5,
        # where thinking is on by default. At 8000 the reasoning ate the budget
        # and the JSON came back truncated mid-object — which surfaced as
        # "Claude did not return JSON" against a fragment like "the JSON:",
        # i.e. the tail of a cut-off response rather than a model that ignored
        # the format instruction.
        message = self.client.messages.create(
            model=self.model,
            max_tokens=16000,
            system=EXTRACTION_PROMPT,
            messages=[{"role": "user", "content": f"{known}Report excerpts:\n\n{context}"}],
        )

        # Claude Opus 5 thinks by default, so content[0] is a thinking block —
        # take the first text block rather than indexing blindly.
        text = next(
            (block.text for block in message.content if block.type == 'text'), ''
        )
        usage = (message.usage.input_tokens, message.usage.output_tokens)

        if message.stop_reason == 'max_tokens':
            raise ValueError(
                "response truncated at max_tokens — raise the cap or send fewer chunks"
            )

        cleaned = text.strip()
        if cleaned.startswith('```'):
            cleaned = re.sub(r'^```(?:json)?\s*|\s*```$', '', cleaned)
        try:
            return json.loads(cleaned), usage
        except json.JSONDecodeError:
            start, end = cleaned.find('{'), cleaned.rfind('}') + 1
            if start != -1 and end > start:
                return json.loads(cleaned[start:end]), usage
            raise ValueError(f"Claude did not return JSON: {cleaned[:160]!r}")

    def _extract_one(self, document, label, stats):
        """Read one report; when the model answered (rows or none), mark the
        report read (Document.resources_extracted_at). A failed call raises
        before the mark, so the report is tried again."""
        if self._extract_one_inner(document, label, stats) is not False and not self.dry_run:
            Document.objects.filter(id=document.id).update(resources_extracted_at=timezone.now())

    def _extract_one_inner(self, document, label, stats):
        context, used, available = self._select_context(document)
        if not context:
            stats['empty'] += 1
            self.stdout.write(f"{label} no resource/economic text in {available} chunks")
            return

        known_projects = list(
            Project.objects.filter(company=document.company, is_active=True)
            .order_by('name').values_list('name', flat=True)[:60]
        )
        data, (tokens_in, tokens_out) = self._ask_claude(context, known_projects)
        stats['in_tokens'] += tokens_in
        stats['out_tokens'] += tokens_out

        resources = data.get('mineral_resources') or []
        study = data.get('economic_study') or {}
        has_study = bool(study.get('study_type'))

        self.stdout.write(
            f"{label} {used}/{available} chunks -> "
            f"{len(resources)} resource rows, study={'yes' if has_study else 'no'} "
            f"({data.get('project_name') or 'unnamed project'})"
        )

        if self.dry_run or (not resources and not has_study):
            if not resources and not has_study:
                stats['empty'] += 1
            return

        with transaction.atomic():
            project = self._resolve_project(document, data)
            if not project:
                self.stderr.write(f"{label} could not resolve a project — skipped")
                return False        # figures were read but not saved: not marked, so tried again
            stats['resources'] += self._save_resources(document, project, data, resources)
            if has_study:
                stats['studies'] += self._save_study(document, project, study)

    # ------------------------------------------------------------------

    def _resolve_project(self, document, data):
        """Find or create the project this report covers."""
        from core.claude_validator import (
            find_existing_project, normalize_commodity, stage_key_from_text,
        )
        from mcp_servers.company_scraper import normalize_country

        if document.project_id:
            return document.project

        name = (data.get('project_name') or '').strip()
        company = document.company

        if name:
            # The shared matching rule: case-insensitive name, identity-token
            # equality (structural words only -- commodity names are NOT
            # noise, or "Nickel Island" matches "Rice Island"), then curated
            # aliases. Exact-name matching alone split Almaden's single Ixtaca
            # deposit across six Project rows, which duplicated it through
            # Grade Ranker and made Resource Growth read as six one-report
            # projects.
            existing = find_existing_project(company, name)
            if existing:
                return existing

        if not name:
            # Fall back to the company's flagship before inventing a project —
            # a duplicate project would split its resource history in two.
            # Active only: a hidden project is not where new estimates belong.
            flagship = Project.objects.filter(
                company=company, is_flagship=True, is_active=True
            ).first()
            if flagship:
                return flagship
            # Otherwise only an unambiguous company: with several projects the
            # old alphabetical .first() attached estimates to whichever name
            # sorted first.
            active = list(Project.objects.filter(company=company, is_active=True)[:2])
            return active[0] if len(active) == 1 else None

        # Nothing invented: blank commodity and country when the report does
        # not say (this used to default to 'gold'), and a stage the report
        # itself supports -- its study type, or 'resource' when it states one.
        study_type = ((data.get('economic_study') or {}).get('study_type') or '')
        stage = stage_key_from_text(study_type) if study_type else ''
        if not stage and data.get('mineral_resources'):
            stage = 'resource'
        return Project.objects.create(
            company=company,
            name=name[:200],
            country=normalize_country(data.get('country') or '')[:100],
            primary_commodity=normalize_commodity(data.get('primary_commodity')),
            project_stage=stage,
        )

    @staticmethod
    def _decimal(value, places='0.001'):
        if value in (None, '', False):
            return None
        try:
            return Decimal(str(value)).quantize(Decimal(places))
        except (InvalidOperation, TypeError, ValueError):
            return None

    @staticmethod
    def _date(value, fallback):
        if not value:
            return fallback
        try:
            return timezone.datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
        except (ValueError, TypeError):
            return fallback

    def _save_resources(self, document, project, data, resources):
        report_date = self._date(data.get('report_date'), document.document_date)
        effective = self._date(data.get('effective_date'), report_date)

        # Replace this document's rows wholesale rather than upserting each one.
        #
        # (project, category, report_date) is not unique: one report routinely
        # states an Indicated resource for several deposits or zones, so
        # update_or_create raised MultipleObjectsReturned on exactly the
        # multi-deposit reports that carry the most data. Keying on the
        # document's provenance marker instead keeps reruns idempotent while
        # letting a report contribute as many rows as it actually states.
        marker = f"doc:{document.id}"
        ResourceEstimate.objects.filter(project=project, report_url=marker).delete()

        saved = 0
        for row in resources:
            tonnes = self._decimal(row.get('tonnes'), '0.01')
            if not tonnes or tonnes <= 0:
                # tonnes is non-nullable and a resource row without it is not
                # a usable estimate.
                continue
            category = (row.get('category') or '').lower().strip()
            if category not in dict(ResourceEstimate.RESOURCE_CATEGORIES):
                continue

            ResourceEstimate.objects.create(
                project=project,
                category=category,
                report_date=report_date,
                standard='ni43101',
                tonnes=tonnes,
                gold_grade_gpt=self._decimal(row.get('gold_grade_gpt')),
                gold_ounces=self._decimal(row.get('gold_ounces'), '0.01'),
                silver_grade_gpt=self._decimal(row.get('silver_grade_gpt')),
                silver_ounces=self._decimal(row.get('silver_ounces'), '0.01'),
                copper_grade_pct=self._decimal(row.get('copper_grade_pct')),
                cutoff_grade=self._decimal(row.get('cutoff_grade')),
                effective_date=effective,
                qualified_person=(data.get('qualified_person') or '')[:200],
                report_url=marker,
            )
            saved += 1
        return saved

    @staticmethod
    def _currency(value):
        """'CAD' or 'USD' from the model's answer, else '' (not recorded,
        read as US$ as before). The answer may come as a code or a sign."""
        text = str(value or '').strip().upper().replace(' ', '')
        if text in ('CAD', 'C$', 'CA$', 'CAD$', 'CDN', 'CDN$', 'CANADIANDOLLARS'):
            return 'CAD'
        if text in ('USD', 'US$', 'USD$', 'U.S.$', 'US', 'USDOLLARS'):
            return 'USD'
        return ''

    @classmethod
    def _other_currency(cls, value) -> bool:
        """True when the answer names a currency the study cannot record
        ('AUD', 'A$', 'MXN'): its NPV and capex would be read as US$."""
        text = str(value or '').strip().upper().replace(' ', '')
        if not text or text in ('NULL', 'NONE', 'N/A') or cls._currency(value):
            return False
        return bool(re.fullmatch(r'[A-Z]{3}|[A-Z]{1,3}\$', text))

    def _save_study(self, document, project, study):
        study_type = (study.get('study_type') or '').lower().strip()
        if study_type not in dict(EconomicStudy.STUDY_TYPES):
            return 0

        release = self._date(study.get('release_date'), document.document_date)
        # Same reasoning as _save_resources: key on the document, not on
        # (project, study_type, release_date), which is not unique either.
        marker = f"doc:{document.id}"
        # A currency the study cannot record (A$, MX$): a blank currency reads
        # as US$, so its NPV and capex are left out rather than stored as
        # US dollars; the rest of the study is currency-free or per ounce.
        foreign = self._other_currency(study.get('currency'))
        if foreign:
            self.stdout.write(f"  study figures in {study.get('currency')}: NPV and capex not stored "
                              f"(document {document.id})")
        EconomicStudy.objects.filter(project=project, report_url=marker).delete()
        EconomicStudy.objects.create(
            project=project,
            study_type=study_type,
            release_date=release,
            currency=self._currency(study.get('currency')),
            **{
                'npv_5_usd': None if foreign else self._decimal(study.get('npv_5_usd_millions'), '0.01'),
                'irr_percent': self._decimal(study.get('irr_percent'), '0.01'),
                'payback_years': self._decimal(study.get('payback_years'), '0.1'),
                'mine_life_years': self._decimal(study.get('mine_life_years'), '0.1'),
                'annual_production_oz': (
                    int(study['annual_production_oz'])
                    if study.get('annual_production_oz') else None
                ),
                'aisc_per_oz': self._decimal(study.get('aisc_per_oz'), '0.01'),
                'initial_capex_usd': None if foreign else self._decimal(
                    study.get('initial_capex_usd_millions'), '0.01'
                ),
                'gold_price_assumption': self._decimal(
                    study.get('gold_price_assumption'), '0.01'
                ),
                'report_url': f"doc:{document.id}",
            },
        )
        return 1
