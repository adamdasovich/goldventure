"""
JMI market indexes: the Junior Mining Index and its commodity sub-indexes.

Five divisor-based, capped market-cap price indexes in Canadian dollars,
calculated from `StockPrice` closes every trading day after the 4:30 PM ET
price fetch. The rules live in core/index_calc.py; the proposal that set
them is the "Junior Mining Index Proposal" doc (2026-10-12).

Tables
  IndexDefinition      the five indexes (code, cap, base date and value)
  IndexConstituent     who is in which index over which dates, with the
                       share count and cap factor fixed at reconstitution
  IndexValue           one row per index per trading day: level, divisor,
                       coverage, status
  IndexEvent           every divisor change and every hold, with before /
                       after values, so any day can be audited
  ShareCountSnapshot   a dated share count per company, taken at each
                       reconstitution. Company.shares_outstanding has no
                       history of its own.
"""

from datetime import date
from decimal import Decimal

from django.db import models

MASTER_CODE = 'jmi'

# code, name, commodity ('' = master), cap weight, MetalPrice symbol
DEFAULT_INDEXES = [
    ('jmi', 'JMI Junior Mining Index', '', Decimal('0.10'), ''),
    ('jmi-gold', 'JMI Gold', 'gold', Decimal('0.15'), 'XAU'),
    ('jmi-silver', 'JMI Silver', 'silver', Decimal('0.15'), 'XAG'),
    ('jmi-copper', 'JMI Copper', 'copper', Decimal('0.15'), 'CU'),
    ('jmi-lithium', 'JMI Lithium', 'lithium', Decimal('0.15'), 'LI'),
]

BASE_DATE = date(2026, 3, 2)
BASE_VALUE = Decimal('1000.00')


class IndexDefinition(models.Model):
    code = models.SlugField(max_length=20, unique=True)
    name = models.CharField(max_length=80)
    # '' for the master index; otherwise a Project.COMMODITY_TYPES key.
    commodity = models.CharField(max_length=20, blank=True, default='')
    cap_weight = models.DecimalField(max_digits=5, decimal_places=4, default=Decimal('0.1000'))
    base_date = models.DateField(default=BASE_DATE)
    base_value = models.DecimalField(max_digits=12, decimal_places=2, default=BASE_VALUE)
    # A sub-index with fewer members than this is equal-weighted and
    # labelled "small sample"; with fewer than min_members it is not
    # calculated at all.
    equal_weight_below = models.PositiveIntegerField(default=15)
    min_members = models.PositiveIntegerField(default=5)
    # MetalPrice.metal for the overlay on the chart ('' = none).
    metal_symbol = models.CharField(max_length=3, blank=True, default='')
    # Levels before this date were reconstructed from stored closes with
    # today's share counts; null = not live yet (everything is reconstructed).
    live_from = models.DateField(null=True, blank=True)
    is_published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'market_indexes'
        ordering = ['id']

    def __str__(self):
        return f"{self.name} ({self.code})"

    @property
    def is_master(self) -> bool:
        return not self.commodity


def ensure_definitions():
    """The five index rows, created on first use. Returns them in order."""
    out = []
    for code, name, commodity, cap, metal in DEFAULT_INDEXES:
        row, _ = IndexDefinition.objects.get_or_create(
            code=code,
            defaults={'name': name, 'commodity': commodity, 'cap_weight': cap,
                      'metal_symbol': metal},
        )
        out.append(row)
    return out


class IndexConstituent(models.Model):
    """One membership spell: a company in an index from `effective_from`
    up to but not including `effective_to` (null while current)."""

    ENTRY_REASONS = [('base', 'Base'), ('reconstitution', 'Reconstitution')]
    EXIT_REASONS = [
        ('reconstitution', 'Reconstitution'),
        ('acquired', 'Acquired or merged'),
        ('stale', 'No close for 10 trading days'),
        ('deactivated', 'Deactivated by admin'),
        ('delisted', 'Left the eligible exchanges'),
        ('share_count', 'Share count failed its sanity check'),
    ]

    index = models.ForeignKey(IndexDefinition, on_delete=models.CASCADE, related_name='constituents')
    # PROTECT (2026-10-24): a published level is irreproducible without its spells.
    company = models.ForeignKey('core.Company', on_delete=models.PROTECT, related_name='index_memberships')
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    # Fixed at reconstitution; changed in between only by a split or
    # consolidation. split_markers is the ledger of every 'split-adj A:B
    # to DATE' marker the count accounts for: those the history carried
    # when the spell opened and those applied since. A marker the feed
    # writes later is applied whatever its `through` date, so a
    # restatement run after one with a later `through` is not missed
    # (the single latest-marker field it replaced missed exactly that).
    shares = models.BigIntegerField()
    cap_factor = models.DecimalField(max_digits=16, decimal_places=10, default=Decimal('1'))
    split_markers = models.JSONField(default=list, blank=True)
    # A close 5x from the previous close in use freezes the name: it is
    # priced at held_price (the previous close) every day, fresh close or
    # not, until a restatement of its history or an admin acceptance clears
    # it. Both releases are divisor-neutral.
    held_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    held_since = models.DateField(null=True, blank=True)
    # 'cap' or 'equal': the weighting the spell was opened with.
    weighting = models.CharField(max_length=5, default='cap')
    # Weight on the day the spell started; informational.
    weight = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    commodity = models.CharField(max_length=20, blank=True, default='')
    commodity_how = models.CharField(max_length=12, blank=True, default='')
    entry_reason = models.CharField(max_length=20, choices=ENTRY_REASONS, default='reconstitution')
    exit_reason = models.CharField(max_length=20, choices=EXIT_REASONS, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'market_index_constituents'
        unique_together = [('index', 'company', 'effective_from')]
        indexes = [
            models.Index(fields=['index', 'effective_from']),
            models.Index(fields=['index', 'effective_to']),
            models.Index(fields=['company', 'effective_to']),
        ]

    def __str__(self):
        return f"{self.index.code}: {self.company_id} from {self.effective_from}"


class IndexValue(models.Model):
    STATUS = [
        ('published', 'Published'),
        ('carried', 'Carried: under 90% of weight had a fresh close'),
        ('held', 'Held: index moved 8% or more, or failed reconciliation'),
    ]

    index = models.ForeignKey(IndexDefinition, on_delete=models.CASCADE, related_name='values')
    date = models.DateField()
    level = models.DecimalField(max_digits=16, decimal_places=6)
    # The divisor the level was computed with, and the one in force after
    # the close (differs only on a day with a reconstitution or deletion).
    divisor = models.DecimalField(max_digits=28, decimal_places=10)
    divisor_after = models.DecimalField(max_digits=28, decimal_places=10)
    day_return = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    constituents = models.PositiveIntegerField(default=0)
    # Share of index weight whose close is dated this day.
    fresh_weight = models.DecimalField(max_digits=6, decimal_places=4, default=Decimal('1'))
    # Names priced at an earlier close (no close today, or held by the
    # single-name move check).
    carried = models.PositiveIntegerField(default=0)
    held_names = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=12, choices=STATUS, default='published')
    note = models.CharField(max_length=200, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'market_index_values'
        unique_together = [('index', 'date')]
        ordering = ['-date']
        indexes = [models.Index(fields=['index', '-date'])]

    def __str__(self):
        return f"{self.index.code} {self.date}: {self.level} ({self.status})"


class IndexEvent(models.Model):
    KINDS = [
        ('base', 'Base'),
        ('proposal', 'Reconstitution proposal'),
        ('reconstitution', 'Reconstitution applied'),
        ('deletion', 'Deletion between reviews'),
        ('share_change', 'Share count adjusted for a split'),
        ('restatement', 'Published level restated'),
        ('accept', 'Admin accepted a frozen price or a share count'),
        ('hold', 'Day held or carried'),
        ('correction', 'Price history replaced; the switch absorbed by the divisor'),
        # 2026-10-24: the review raised after the day's levels committed;
        # nothing re-runs it on its own (index_calc._review_failed).
        ('review_failed', 'Reconstitution failed; not applied'),
    ]

    index = models.ForeignKey(IndexDefinition, on_delete=models.CASCADE, related_name='events')
    date = models.DateField()
    kind = models.CharField(max_length=20, choices=KINDS)
    divisor_before = models.DecimalField(max_digits=28, decimal_places=10, null=True, blank=True)
    divisor_after = models.DecimalField(max_digits=28, decimal_places=10, null=True, blank=True)
    level = models.DecimalField(max_digits=16, decimal_places=6, null=True, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'market_index_events'
        ordering = ['-date', '-id']
        indexes = [models.Index(fields=['index', '-date'])]

    def __str__(self):
        return f"{self.index.code} {self.date} {self.kind}"


class ShareCountSnapshot(models.Model):
    company = models.ForeignKey('core.Company', on_delete=models.PROTECT, related_name='share_count_snapshots')
    date = models.DateField()
    shares = models.BigIntegerField()
    # 'company' = Company.shares_outstanding as it stood; 'reconstructed' =
    # the same figure written into the back-history, which has no dated
    # count of its own.
    source = models.CharField(max_length=40, default='company')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'share_count_snapshots'
        unique_together = [('company', 'date')]
        ordering = ['-date']

    def __str__(self):
        return f"{self.company_id} {self.date}: {self.shares}"


class ShareConsolidation(models.Model):
    """A consolidation (or split) recorded apart from the price rows:
    `old_shares` became `new_shares`, and `last_old_day` is the last day
    priced in old shares. `core/share_terms.py` reads these beside the
    'split-adj' markers that `adjust_price_history` writes on StockPrice.

    For a history that arrived already restated, with no marker: `fix_listing`
    and `backfill_price_history` write Yahoo's split-adjusted series, so
    Sunday Lake Gold's 20:1 of 2026-10-19 left nothing on the price rows and
    its two pre-consolidation rounds read 788.5% of today's shares on the
    Dilution Tracker (2026-11-28). Not a marker on the price rows: a marker
    there sets off the index's restatement of closed spells
    (`index_calc.restate_closed_spells`), which would divide counts that are
    already right. The index never reads this table."""
    company = models.ForeignKey('core.Company', on_delete=models.CASCADE, related_name='share_consolidations')
    old_shares = models.DecimalField(max_digits=12, decimal_places=4,
                                     help_text='A in A:B: old shares that became B new ones (20 for a 20:1)')
    new_shares = models.DecimalField(max_digits=12, decimal_places=4, default=1,
                                     help_text='B in A:B (1 for a 20:1 consolidation)')
    last_old_day = models.DateField(help_text='The last trading day priced in old shares')
    source = models.CharField(max_length=40, blank=True, default='',
                              help_text="Where the ratio was read: 'release', 'yahoo', 'admin'")
    note = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'share_consolidations'
        unique_together = [('company', 'last_old_day')]
        ordering = ['company_id', 'last_old_day']

    def __str__(self):
        return f"{self.company_id} {self.old_shares.normalize():f}:{self.new_shares.normalize():f} to {self.last_old_day}"


class IndexYearReview(models.Model):
    """A year of the JMI in review (core/index_year_review.py, 2026-12-04):
    the levels, what moved the master since it went live, the financings
    closed and the technical reports dated in the year. A snapshot frozen
    when `manage.py index_year_review --apply` writes it, so the page shows
    the figures that were checked, not what the tables say later. Shown at
    /indexes/<year>; noindex, out of the sitemap and unlinked until
    `is_published` (the command's --publish, the owner's call)."""
    year = models.PositiveIntegerField(unique=True)
    # The last close covered.
    through = models.DateField()
    snapshot = models.JSONField(default=dict)
    # Each figure recomputed another way, the largest rows and every report
    # counted: what was read before the figures were trusted.
    checks = models.JSONField(default=dict, blank=True)
    generated_at = models.DateTimeField()
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'market_index_year_reviews'
        ordering = ['-year']

    def __str__(self):
        return f"JMI {self.year} in review through {self.through}{' (published)' if self.is_published else ''}"


# A change to a definition (is_published, live_from) must reach the public
# API at once, not when its 10-minute cache rolls.
from django.db.models.signals import post_save  # noqa: E402


def _bump_cache_on_definition_change(sender, **kwargs):
    from core.index_calc import bump_index_cache
    bump_index_cache()


post_save.connect(_bump_cache_on_definition_change, sender=IndexDefinition,
                  dispatch_uid='index_definition_cache_bump')
# The /indexes/ list names the published reviews (its sitemap and link).
post_save.connect(_bump_cache_on_definition_change, sender=IndexYearReview,
                  dispatch_uid='index_year_review_cache_bump')
