from datetime import timedelta

from django.db import models, transaction
from django.db.models import Count, Q
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from decimal import Decimal
from .users import User, Company




# ============================================================================
# MINING PROJECT MODELS
# ============================================================================

# Stage spellings writers produce that are not PROJECT_STAGES keys. `choices`
# is not enforced on save, so on 2026-09-28 500 of 1,359 projects carried
# 'exploration' (440 of the verifier's 442 auto-adds, which hard-code it), plus
# 'operation', 'feasibility' and 5 blanks. Every stage filter — Grade Ranker,
# portfolio mix, the assistant's list_projects — treated those rows as having
# no stage at all.
_STAGE_ALIASES = {
    'exploration': 'early_exploration',
    'early_stage_exploration': 'early_exploration',
    'grassroots_exploration': 'grassroots',
    'resource_definition': 'resource',
    'resource_stage': 'resource',
    'preliminary_economic_assessment': 'pea',
    'prefeasibility': 'pfs',
    'pre_feasibility': 'pfs',
    'pre_feasibility_study': 'pfs',
    'feasibility': 'fs',
    'feasibility_study': 'fs',
    'dfs': 'fs',
    'bfs': 'fs',
    'construction': 'development',
    'operation': 'production',
    'operating': 'production',
    'producing': 'production',
    'care_and_maintenance': 'care_maintenance',
}
# What an unknown or blank stage becomes: the value 726 rows already carry as
# "nothing better is known".
DEFAULT_PROJECT_STAGE = 'early_exploration'


def normalize_project_stage(value):
    """Map any stage spelling onto a Project.PROJECT_STAGES key."""
    key = (value or '').strip().lower().replace('-', '_').replace(' ', '_')
    valid = {k for k, _ in Project.PROJECT_STAGES}
    if key in valid:
        return key
    return _STAGE_ALIASES.get(key, DEFAULT_PROJECT_STAGE)


class Project(models.Model):
    """Mining projects - can be multiple per company"""
    PROJECT_STAGES = [
        ('grassroots', 'Grassroots Exploration'),
        ('early_exploration', 'Early Stage Exploration'),
        ('advanced_exploration', 'Advanced Exploration'),
        ('resource', 'Resource Stage'),
        ('pea', 'PEA Completed'),
        ('pfs', 'PFS Completed'),
        ('fs', 'Feasibility Study'),
        ('permitting', 'Permitting'),
        ('development', 'Development'),
        ('production', 'Production'),
        ('care_maintenance', 'Care & Maintenance'),
        ('closed', 'Closed'),
    ]

    COMMODITY_TYPES = [
        # Precious Metals
        ('gold', 'Gold'),
        ('silver', 'Silver'),
        ('platinum', 'Platinum Group Metals'),
        ('palladium', 'Palladium'),
        # Critical/Battery Minerals
        ('lithium', 'Lithium'),
        ('cobalt', 'Cobalt'),
        ('nickel', 'Nickel'),
        ('graphite', 'Graphite'),
        ('manganese', 'Manganese'),
        ('rare_earths', 'Rare Earth Elements'),
        # Base Metals
        ('copper', 'Copper'),
        ('zinc', 'Zinc'),
        ('lead', 'Lead'),
        ('iron_ore', 'Iron Ore'),
        ('tin', 'Tin'),
        # Energy/Specialty Minerals
        ('uranium', 'Uranium'),
        ('vanadium', 'Vanadium'),
        ('tungsten', 'Tungsten'),
        ('molybdenum', 'Molybdenum'),
        ('antimony', 'Antimony'),
        ('niobium', 'Niobium'),
        ('tantalum', 'Tantalum'),
        # Other
        ('multi_metal', 'Multi-Metal'),
        ('other', 'Other'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='projects')
    name = models.CharField(max_length=200)
    # Other names the project goes by in headlines and report filenames: "El
    # Domo" for Curipamba, "IBW" for Iberian Belt West, "BANAUR" in Banyan's
    # AurMac report filename, "Loki" for the Loki Flake Graphite Deposit. On
    # 2026-09-28, 54 huntable report flags matched no project, several of
    # them only for want of one of these. Read by core/project_linking and the
    # report hunter's project match; written by manage.py upsert_project_rows.
    aliases = models.JSONField(
        default=list, blank=True,
        help_text='Alternative names (JSON list of strings) matched like the project name',
    )
    project_stage = models.CharField(max_length=30, choices=PROJECT_STAGES)
    primary_commodity = models.CharField(max_length=20, choices=COMMODITY_TYPES)

    # Location
    country = models.CharField(max_length=100)
    province_state = models.CharField(max_length=100, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    # Set by core/project_locations (manage.py verify_project_locations,
    # weekly): the stored province is named in a sentence that names the
    # project. Page titles name the province only when it is set (SEO plan
    # of 2026-12-09: Honey Badger's Nanisivik, in Nunavut, was stored under
    # Yukon). A changed province or country clears it until the next check.
    location_verified = models.BooleanField(default=False)
    location_checked_at = models.DateTimeField(null=True, blank=True)
    location_note = models.CharField(max_length=300, blank=True, default='')

    # Project details
    description = models.TextField(blank=True)
    ownership_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        default=100.00
    )

    # Key dates
    acquisition_date = models.DateField(null=True, blank=True)
    last_drill_program = models.DateField(null=True, blank=True)

    # Meta
    is_flagship = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'projects'
        ordering = ['-is_flagship', 'name']
        indexes = [
            models.Index(fields=['is_active'], name='idx_project_is_active'),
            models.Index(fields=['company', 'is_active'], name='idx_project_company_active'),
        ]

    def __str__(self):
        return f"{self.name} - {self.company.name}"

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        # Only when both were read: a deferred field is not a change.
        if 'country' in field_names and 'province_state' in field_names:
            loaded = dict(zip(field_names, values))
            instance._loaded_location = (loaded['country'], loaded['province_state'])
        return instance

    def save(self, *args, **kwargs):
        # A province or country changed since this row was read is not the
        # one the location check verified (core/project_locations.py).
        loaded = getattr(self, '_loaded_location', None)
        if (loaded is not None and self.location_verified
                and loaded != (self.country, self.province_state)):
            self.location_verified = False
            self.location_note = 'location changed since the last check'
            update_fields = kwargs.get('update_fields')
            if update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'location_verified', 'location_note'}
        # Normalised here rather than in each writer: the verifier, both
        # document-processor paths and onboarding all create through
        # get_or_create, so this one place covers every one of them.
        self.project_stage = normalize_project_stage(self.project_stage)
        with transaction.atomic():
            super().save(*args, **kwargs)
            # At most one flagship per company. Nothing enforced it — the
            # serializer and admin accept is_flagship on any row — so two
            # flagged rows left the profile's "led by" sentence and the SEO
            # commodity to whichever row sorted first. The newest flag wins.
            if self.is_flagship:
                Project.objects.filter(
                    company_id=self.company_id, is_flagship=True,
                ).exclude(pk=self.pk).update(is_flagship=False)

    # Linked releases are counted over this window for the flagship fallback.
    FLAGSHIP_RELEASE_WINDOW_DAYS = 365

    @classmethod
    def flagships_for(cls, company_ids):
        """
        {company_id: Project} — each company's principal active project.

        The one rule every consumer should share: the flagged row, else the
        project with the most releases linked in the last 12 months, else the
        lowest id. On 2026-09-28 only 5 of 1,359 projects were flagged, and
        each consumer fell back differently — the weekly report to lowest id,
        investor tools to alphabetical, flagship_stage to nothing at all. On a
        31-company probe against a hand-picked lead asset, most linked
        releases was right 26 times, lowest id 22 and alphabetical 13.
        """
        ids = {int(cid) for cid in company_ids if cid is not None}
        if not ids:
            return {}
        from core.trading_calendar import today_et  # Toronto's date on a UTC box (2026-10-24)
        cutoff = today_et() - timedelta(days=cls.FLAGSHIP_RELEASE_WINDOW_DAYS)
        rows = (
            cls.objects.filter(company_id__in=ids, is_active=True)
            .annotate(recent_releases=Count(
                'newsrelease', filter=Q(newsrelease__release_date__gte=cutoff),
            ))
            .order_by('company_id', '-is_flagship', '-recent_releases', 'id')
        )
        out = {}
        for project in rows:
            out.setdefault(project.company_id, project)
        return out

    @classmethod
    def flagship_for(cls, company):
        """The principal active project of one company (see flagships_for)."""
        company_id = getattr(company, 'pk', company)
        return cls.flagships_for([company_id]).get(company_id)




class ResourceEstimate(models.Model):
    """NI 43-101 or JORC compliant resource estimates"""
    RESOURCE_CATEGORIES = [
        ('inferred', 'Inferred'),
        ('indicated', 'Indicated'),
        ('measured', 'Measured'),
        ('mni', 'Measured & Indicated'),
        ('proven', 'Proven (Reserve)'),
        ('probable', 'Probable (Reserve)'),
    ]

    STANDARDS = [
        ('ni43101', 'NI 43-101'),
        ('jorc', 'JORC'),
        ('samrec', 'SAMREC'),
        ('other', 'Other'),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='resources')
    category = models.CharField(max_length=20, choices=RESOURCE_CATEGORIES)
    standard = models.CharField(max_length=20, choices=STANDARDS, default='ni43101')

    # Resource quantities
    tonnes = models.DecimalField(max_digits=15, decimal_places=2)
    gold_grade_gpt = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)
    gold_ounces = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    silver_grade_gpt = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)
    silver_ounces = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    copper_grade_pct = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)

    # Report details
    report_date = models.DateField()
    cutoff_grade = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    effective_date = models.DateField()
    qualified_person = models.CharField(max_length=200, blank=True)
    report_url = models.URLField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'resource_estimates'
        ordering = ['-report_date']




class EconomicStudy(models.Model):
    """PEA, PFS, Feasibility Studies"""
    STUDY_TYPES = [
        ('pea', 'Preliminary Economic Assessment'),
        ('pfs', 'Pre-Feasibility Study'),
        ('fs', 'Feasibility Study'),
        ('updated_fs', 'Updated Feasibility Study'),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='economic_studies')
    study_type = models.CharField(max_length=20, choices=STUDY_TYPES)
    release_date = models.DateField()

    # The currency the study states its NPV and initial capex in (2026-11-29).
    # Despite their names, npv_5_usd and initial_capex_usd hold the figures as
    # the report states them, and some Canadian studies state C$ (Snowline's
    # Rogue C$3,367M was handed on as "US$3.37 billion"). Blank: not recorded,
    # read as US$ as before. AISC and the metal-price assumption stay per
    # ounce in US$ as stored.
    CURRENCIES = [('', 'Not recorded (read as US$)'), ('USD', 'US dollars'), ('CAD', 'Canadian dollars')]
    currency = models.CharField(
        max_length=3, choices=CURRENCIES, blank=True, default='', db_default='',
        help_text="Currency of the NPV and initial capex as the report states them; blank: not recorded")

    # Economics
    npv_5_usd = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True,
                                     help_text="NPV at 5% discount rate (millions, in the study's currency)")
    irr_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    payback_years = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)

    # Production
    annual_production_oz = models.IntegerField(null=True, blank=True, help_text="Annual gold production (oz)")
    mine_life_years = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)

    # Costs
    aisc_per_oz = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True,
                                       help_text="All-in Sustaining Cost (USD/oz)")
    initial_capex_usd = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True,
                                            help_text="Initial CAPEX (millions, in the study's currency)")

    # Assumptions
    gold_price_assumption = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    exchange_rate_assumption = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)

    # Documents
    report_url = models.URLField(blank=True)
    qualified_person = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'economic_studies'
        ordering = ['-release_date']

    @property
    def money_prefix(self) -> str:
        """'C$' for a study recorded in Canadian dollars, else 'US$'."""
        return 'C$' if self.currency == 'CAD' else 'US$'

    def usd_millions(self, value, rate=None):
        """`value` (npv_5_usd or initial_capex_usd: millions in the study's
        currency) in US$ millions. A C$ figure is converted at `rate`
        (core.money.usd_per_cad(); fetched when not given); None when there
        is no value or no rate."""
        if value is None:
            return None
        if self.currency != 'CAD':
            return float(value)
        if rate is None:
            from core.money import usd_per_cad
            rate = usd_per_cad()
        return float(value) * rate if rate else None


# ============================================================================
# FINANCING & INVESTOR RELATIONS
# ============================================================================




# ============================================================================
# FINANCING & INVESTOR RELATIONS
# ============================================================================

class Financing(models.Model):
    """Capital raises, private placements, bought deals"""
    # 'flow_through' was a type until migration 0085: a flow-through raise is a
    # private placement (or bought deal) whose STRUCTURE is flow-through, and
    # one round routinely sells hard-dollar and flow-through paper side by
    # side. That is now FinancingStructure.kind; the type says how it is sold.
    FINANCING_TYPES = [
        ('private_placement', 'Private Placement'),
        ('bought_deal', 'Bought Deal'),
        ('rights_offering', 'Rights Offering'),
        ('warrant_exercise', 'Warrant Exercise'),
        ('debt', 'Debt Financing'),
        ('royalty_stream', 'Royalty/Stream'),
        ('other', 'Other'),
    ]

    STATUS_CHOICES = [
        ('announced', 'Announced'),
        ('closing', 'Closing'),
        ('closed', 'Closed'),
        ('cancelled', 'Cancelled'),
    ]

    # Types that are sold as securities and therefore carry one or more
    # FinancingStructure rows. Debt, royalties and warrant exercises do not.
    EQUITY_TYPES = ('private_placement', 'bought_deal', 'rights_offering')

    # PROTECT (2026-10-24): a company delete cascaded through its rounds.
    # Company.soft_delete is the path; the admin's delete button is off.
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='financings')
    financing_type = models.CharField(max_length=30, choices=FINANCING_TYPES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    # Listed Issuer Financing Exemption (NI 45-106 s.5A): no hold period,
    # offering document instead of a prospectus. Set by the review forms.
    is_life = models.BooleanField(
        default=False,
        help_text='Sold under the Listed Issuer Financing Exemption (LIFE)',
    )
    # Subscription receipts whose proceeds sit in escrow until a condition is
    # met (an acquisition closing): not shares yet, and refunded if the
    # condition fails. Set by hand (2026-12-10, the owner's choice: mark and
    # leave out); the Dilution Receipt, the Dilution Tracker, Socrates'
    # dilution history, the tracker's sector line, the counter-question and
    # the Unimpressed mark's count trigger leave such a round's shares out.
    # Clear it when a release says the receipts converted. db_default: a
    # worker still on the old code can insert a round while the column exists.
    receipts_in_escrow = models.BooleanField(
        default=False, db_default=False,
        help_text='Subscription receipts still in escrow: not yet shares. Clear it when they convert.',
    )

    # Terms
    announced_date = models.DateField()
    closing_date = models.DateField(null=True, blank=True)
    # MISNOMER: this holds the amount in the financing's OWN currency, not USD.
    # Verified across the whole table — every one of 287 priced financings
    # satisfies amount == price_per_share * shares_issued, and price_per_share
    # sits at a median ratio of 1.00 against the company's CAD close (it would
    # cluster near 0.72 if the amount were USD against a CAD quote). In practice
    # that means CAD for the TSX/TSXV/CSE listings that dominate the table.
    # Renaming the column would touch serializers, admin and every consumer, so
    # the name stays and the API reports the currency explicitly instead.
    amount_raised_usd = models.DecimalField(
        max_digits=15, decimal_places=2,
        help_text="Amount raised in the financing's native currency (usually CAD), despite the field name.",
    )
    # The amount first announced. amount_raised_usd is the CURRENT headline
    # total, rewritten by upsizes and by closing; the full history is in
    # FinancingAmendment, this column is the cheap announced-vs-closed read.
    original_amount = models.DecimalField(
        max_digits=15, decimal_places=2, null=True, blank=True,
        help_text='Amount first announced, before any upsize or closing adjustment',
    )
    # A round that closes in tranches stays open (status 'closing') with the
    # sum of the tranches closed so far here; the final closing sets
    # is_closed. Null until a first tranche is recorded.
    amount_closed_to_date = models.DecimalField(
        max_digits=15, decimal_places=2, null=True, blank=True,
        help_text='Sum of tranche closings recorded so far; null if none',
    )
    # price_per_share / shares_issued / has_warrants / warrant_* are the
    # PRIMARY structure's terms, copied by sync_legacy_columns() so the many
    # read-side consumers (weekly report, warrant radar, investor tools,
    # notifications, assistant tools) keep working. Write the structures,
    # not these columns.
    price_per_share = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    shares_issued = models.BigIntegerField(null=True, blank=True)

    # Warrants (if applicable)
    has_warrants = models.BooleanField(default=False)
    warrant_strike_price = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    warrant_expiry_date = models.DateField(null=True, blank=True)

    # Use of proceeds
    use_of_proceeds = models.TextField(blank=True)

    # Lead agents/brokers
    lead_agent = models.CharField(max_length=200, blank=True)

    # Documents
    press_release_url = models.URLField(max_length=500, blank=True)
    notes = models.TextField(blank=True)

    # Closed financing tracking (for /closed-financings page)
    is_closed = models.BooleanField(default=False, help_text="Whether this financing has been marked as closed for display")
    closed_at = models.DateTimeField(null=True, blank=True, help_text="When the financing was marked as closed")
    closed_by = models.ForeignKey(
        'User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_financings',
        help_text="User who marked this financing as closed"
    )
    source_news_flag = models.ForeignKey(
        'NewsReleaseFlag',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_financings',
        help_text="The news flag that originated this financing"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # The Unimpressed mark (core/terms_mark.py, 2026-12-05): what the hourly
    # sweep read from this round's terms, or null for no mark. Written only by
    # terms_mark.refresh (a queryset update, so updated_at stays the round's);
    # served only when terms_mark_version is terms_mark.VERSION.
    terms_mark = models.JSONField(null=True, blank=True)
    terms_mark_version = models.PositiveSmallIntegerField(null=True, blank=True)
    terms_mark_checked_at = models.DateTimeField(null=True, blank=True)

    # Soft delete fields (financial records should never be hard deleted)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        'User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='deleted_financings'
    )

    class Meta:
        db_table = 'financings'
        ordering = ['-announced_date']

    def soft_delete(self, user=None):
        """Soft delete this financing record."""
        self.is_deleted = True
        self.deleted_at = timezone.now()
        if user:
            self.deleted_by = user
        self.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])

    def restore(self):
        """Restore a soft-deleted financing record."""
        self.is_deleted = False
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])

    def mark_as_closed(self, user=None):
        """Mark this financing as closed for display on the closed financings page."""
        from django.utils import timezone
        self.is_closed = True
        self.closed_at = timezone.now()
        self.closed_by = user
        if self.status != 'closed':
            self.status = 'closed'
        self.save()

    @property
    def is_open(self):
        return not self.is_closed and not self.is_deleted

    def primary_structure(self):
        """The structure the legacy per-share columns mirror: first by sort_order."""
        return self.structures.order_by('sort_order', 'id').first()

    @property
    def securities_issued(self):
        """The shares or units the round issued, every class counted: the sum
        of its structures' counts. `shares_issued` mirrors the first structure
        only (sync_legacy_columns), so a round sold as units and flow-through
        shares side by side counted as the units alone: Aston Bay's 2024 round
        read as 17,056,333 where it issued 30,947,666 (2026-11-27). A round
        with no structure (debt, a warrant exercise) keeps the flat column.
        Prefetch `structures` when reading it for many rounds."""
        counts = [s.securities_count for s in self.structures.all() if s.securities_count]
        return sum(counts) if counts else self.shares_issued

    @property
    def warrant_units(self):
        """The units of the round that carry warrants, every unit class
        counted. Shares sold beside them (flow-through or hard-dollar) carry
        none and are left out. `shares_issued` is the first class whatever it
        is: for units plus flow-through units it missed the second class, and
        where shares came first it counted a class with no warrants at all.
        A round with no structure keeps the flat column when it is marked as
        having warrants. Prefetch `structures` when reading it for many rounds."""
        structures = list(self.structures.all())
        if not structures:
            return self.shares_issued if self.has_warrants else None
        counts = [s.securities_count for s in structures if s.is_units and s.securities_count]
        return sum(counts) if counts else None

    def sync_legacy_columns(self, save=True):
        """Copy the primary structure's terms into the flat columns.

        has_warrants is true if ANY structure is units, because the warrant
        radar and the weekly report ask that question of the round, not of
        one tranche. Price and count come from the primary structure only,
        since a single column cannot hold two prices. A round with no
        structures (debt, royalty, warrant exercise) is left as entered.
        """
        structures = list(self.structures.order_by('sort_order', 'id'))
        if not structures:
            return
        primary = structures[0]
        self.price_per_share = primary.price
        self.shares_issued = primary.securities_count
        units = [s for s in structures if s.is_units]
        self.has_warrants = bool(units)
        first_units = units[0] if units else None
        self.warrant_strike_price = first_units.warrant_strike_price if first_units else None
        self.warrant_expiry_date = first_units.warrant_expiry_date if first_units else None
        if save:
            self.save(update_fields=[
                'price_per_share', 'shares_issued', 'has_warrants',
                'warrant_strike_price', 'warrant_expiry_date', 'updated_at',
            ])


class FinancingStructure(models.Model):
    """One class of security sold in a financing, with its own price and terms.

    A junior's round often sells hard-dollar ("working capital") shares or
    units next to flow-through shares or units at different prices, and a
    second flow-through series at a third price is not unusual. Each is one
    row here; Financing.amount_raised_usd is the sum of their amounts.
    A third series (2026-11-29): Cosa's bought deal of June 2026 sold hard-
    dollar and flow-through shares beside two charity flow-through classes,
    Saskatchewan at C$0.99 and national at C$0.87.
    """
    KINDS = [
        ('wc_shares', 'Working Capital Shares'),
        ('wc_units', 'Working Capital Units'),
        ('ft_shares', 'Flow-Through Shares'),
        ('ft_units', 'Flow-Through Units'),
        ('ft_shares_s2', 'Flow-Through Shares - Series II'),
        ('ft_units_s2', 'Flow-Through Units - Series II'),
        ('ft_shares_s3', 'Flow-Through Shares - Series III'),
        ('ft_units_s3', 'Flow-Through Units - Series III'),
    ]
    UNIT_KINDS = frozenset({'wc_units', 'ft_units', 'ft_units_s2', 'ft_units_s3'})
    FLOW_THROUGH_KINDS = frozenset({'ft_shares', 'ft_units', 'ft_shares_s2', 'ft_units_s2',
                                    'ft_shares_s3', 'ft_units_s3'})

    financing = models.ForeignKey(Financing, on_delete=models.CASCADE, related_name='structures')
    kind = models.CharField(max_length=20, choices=KINDS)
    amount = models.DecimalField(
        max_digits=15, decimal_places=2,
        help_text='Gross proceeds from this structure, same currency as the financing',
    )
    price = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    securities_count = models.BigIntegerField(
        null=True, blank=True, help_text='Shares or units issued under this structure',
    )
    # Units only
    warrants_per_unit = models.DecimalField(
        max_digits=4, decimal_places=2, null=True, blank=True,
        help_text='0.5 for a half warrant, 1 for a full warrant',
    )
    warrant_strike_price = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    warrant_expiry_date = models.DateField(null=True, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'financing_structures'
        ordering = ['sort_order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['financing', 'kind'], name='uniq_financing_structure_kind'),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} {self.amount} @ {self.price}'

    @property
    def is_units(self):
        return self.kind in self.UNIT_KINDS

    @property
    def is_flow_through(self):
        return self.kind in self.FLOW_THROUGH_KINDS


class FinancingAmendment(models.Model):
    """A dated change to a financing after it was announced: the audit trail.

    Upsizes and closings rewrite Financing.amount_raised_usd in place so the
    round keeps one id (the flags, investment interests and agreements that
    point at it stay attached); each rewrite leaves one of these behind with
    the amount before and after and the release that caused it.
    """
    KINDS = [
        ('upsize', 'Upsize'),
        ('downsize', 'Downsize'),
        ('reprice', 'Repricing'),
        ('tranche', 'Tranche closing'),
        ('close', 'Closing'),
        ('extend', 'Extension'),
        ('supersede', 'Superseded'),
    ]

    financing = models.ForeignKey(Financing, on_delete=models.CASCADE, related_name='amendments')
    kind = models.CharField(max_length=12, choices=KINDS)
    previous_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    new_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    effective_date = models.DateField(help_text='Date of the release that announced the change')
    source_news_flag = models.ForeignKey(
        'NewsReleaseFlag', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='amendments',
    )
    press_release_url = models.URLField(max_length=500, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        'User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='financing_amendments',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'financing_amendments'
        ordering = ['effective_date', 'id']

    def __str__(self):
        return f'{self.get_kind_display()} {self.previous_amount} -> {self.new_amount} on {self.effective_date}'




# ============================================================================
# MARKET DATA & INTELLIGENCE
# ============================================================================

