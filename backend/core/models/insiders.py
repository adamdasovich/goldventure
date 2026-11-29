"""
Insider activity: SEDI insider filings per company, sourced from TMX Money.

  InsiderFiling          one SEDI transaction (a buy, sell, grant, exercise…)
                         keyed on TMX's transaction id. Re-fetched rows
                         overwrite in place, so amendments land on the same
                         row.
  InsiderCoverageState   per company: which TMX symbol answered, whether TMX
                         has any filings for it, when to ask again. The
                         `no_data` and `no_symbol` rows are the "companies
                         TMX Money does not cover" list.
  InsiderFetchRun        one execution of the nightly fetch.

Fetcher: mcp_servers/tmx_insider_client.py. Task: core/tasks_insiders.py.
"""

from django.db import models
from django.db.models import BooleanField, ExpressionWrapper, F, Q

from mcp_servers.tmx_insider_client import CATEGORY_CHOICES

# The share classes an open-market trade counts on: the equity arm names
# the classes, the derivative arm removes anything that only refers to one
# ("Options to purchase Subordinate Voting Shares", "Common Share Purchase
# Warrants", "Class A Preferred Shares", "Rights RSU").
_EQUITY_CLASS = (
    Q(security_designation__istartswith='common')
    | Q(security_designation__istartswith='ordinary')
    | Q(security_designation__icontains='subordinate voting')
    | Q(security_designation__icontains='multiple voting')
    | Q(security_designation__iregex=r'^class [a-z] ')
)
_DERIVATIVE = (
    Q(security_designation__icontains='option')
    | Q(security_designation__icontains='warrant')
    | Q(security_designation__icontains='right')
    | Q(security_designation__icontains='unit')
    | Q(security_designation__icontains='preferred')
    | Q(security_designation__icontains='debenture')
    | Q(security_designation__icontains='convertible')
    | Q(security_designation__icontains='note')
    | Q(security_designation__iregex=r'\b[dpr]su')
)
EQUITY_DESIGNATION = _EQUITY_CLASS & ~_DERIVATIVE

# SEDI's "Acquisition or disposition carried out privately" (TMX code 5): a
# trade between holders, which TMX_TYPE_CATEGORY files under 'private' with
# the placements (codes 2 and 7, under a prospectus or an exemption). Not a
# placement unless it matches one of the issuer's rounds (the Insider
# Placement Tracker's match, `placements(private_trades=True)`): New Found
# Gold's C$3.2M of "placements" in 12 months was Eric Sprott's and Sprott
# Mining's purchase from Dundee on 2025-12-16, at $4.00, matching no round
# (2026-11-28). Counted on their own as private purchases.
PRIVATE_TRADE_CODE = 5
PRIVATE_TRADE = Q(tmx_type_code=PRIVATE_TRADE_CODE)

# A filed unit price this many times the company's current price is a typo,
# and its value is kept out of every sum: Metals Creek's 2,500,000 shares at
# C$125,000 on 2026-03-03 (row 32095) were C$312.5 billion of a C$312.9
# billion year of private trades. One-sided and wide, so neither a
# consolidation since (old filings priced lower) nor a crash (old filings
# priced higher, up to 99.9%) is caught by it. No price to judge by: kept.
IMPLAUSIBLE_PRICE_RATIO = 1000
PLAUSIBLE_PRICE = (Q(unit_price__isnull=True) | Q(company__current_price__isnull=True)
                   | Q(company__current_price__lte=0)
                   | Q(unit_price__lte=F('company__current_price') * IMPLAUSIBLE_PRICE_RATIO))

from .users import Company


class InsiderFilingQuerySet(models.QuerySet):
    """The one definition of what counts as a signal, shared by every reader."""

    def common_shares(self):
        """Equity shares: common, ordinary, subordinate / multiple voting, Class A."""
        return self.filter(EQUITY_DESIGNATION)

    def by_people(self):
        """Filed by a person or holder, not by the issuer about itself. An
        issuer's own trades (buybacks filed under the public-market code)
        are corporate actions, not insider conviction."""
        return self.exclude(relationship='Issuer')

    def plausible(self):
        """Filings whose unit price is not a typo (PLAUSIBLE_PRICE)."""
        return self.filter(PLAUSIBLE_PRICE)

    def with_price_ok(self):
        """Every filing, each marked `price_ok` (PLAUSIBLE_PRICE): a list that
        shows filings gives no value for one whose price is a typo, as the
        sums leave it out (2026-11-29)."""
        return self.annotate(price_ok=ExpressionWrapper(PLAUSIBLE_PRICE, output_field=BooleanField()))

    def distinct_trades(self):
        """One filing per trade: a trade several insiders reported (a 10%
        holder and whoever controls it or sits on its board) counts once
        (core/insider_duplicates.py, 2026-11-29)."""
        return self.filter(duplicate_report=False)

    def signal(self):
        """Open-market trades of equity shares: the buys and sells we sum."""
        return self.filter(category='open_market').common_shares().by_people().plausible().distinct_trades()

    def placements(self, private_trades: bool = False):
        """Insiders — including 10% holders — taking up a financing (under a
        prospectus or an exemption). `private_trades=True` adds the trades
        carried out privately, for a reader that matches each filing to a
        round itself."""
        qs = self.filter(category='private', amount__gt=0)
        if not private_trades:
            qs = qs.exclude(PRIVATE_TRADE)
        return qs.common_shares().by_people().plausible().distinct_trades()

    def private_purchases(self):
        """Equity shares an insider bought privately from another holder
        (PRIVATE_TRADE), not from the issuer."""
        return (self.filter(category='private', amount__gt=0).filter(PRIVATE_TRADE)
                .common_shares().by_people().plausible().distinct_trades())


class InsiderFiling(models.Model):
    """One SEDI transaction as reported by TMX Money."""

    objects = InsiderFilingQuerySet.as_manager()

    # PROTECT (2026-10-24): TMX only serves a window of history; a cascade
    # would lose filings nothing can fetch again.
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='insider_filings')
    # Unique per company, not globally: two directory rows that resolve to
    # the same TMX symbol (a duplicate onboarding) each keep their own copy
    # instead of stealing the rows from each other every night.
    tmx_transaction_id = models.BigIntegerField(db_index=True)

    issuer_number = models.CharField(max_length=12, blank=True, default='')
    insider_number = models.CharField(max_length=20, blank=True, default='', db_index=True)
    insider_name = models.CharField(max_length=200, blank=True, default='')
    relationship = models.CharField(max_length=120, blank=True, default='')
    # Direct / Indirect / Combo
    ownership_type = models.CharField(max_length=20, blank=True, default='')

    transaction_date = models.DateField(db_index=True)
    filing_date = models.DateField(null=True, blank=True)

    # TMX's own code and its label; `category` is our coarse grouping.
    tmx_type_code = models.PositiveSmallIntegerField(default=0)
    transaction_type = models.CharField(max_length=120, blank=True, default='')
    category = models.CharField(max_length=16, choices=CATEGORY_CHOICES, default='other')

    security_designation = models.CharField(max_length=200, blank=True, default='')
    underlying_security = models.CharField(max_length=200, blank=True, default='')

    # Signed: positive acquired, negative disposed.
    amount = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    unit_price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    price_currency = models.CharField(max_length=3, blank=True, default='')
    # Magnitude (never signed); abs(amount) * unit_price when TMX gives none.
    market_value = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    balance_after = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    is_amendment = models.BooleanField(default=False)
    # Reports a trade another filing already stands for: the same company,
    # day, amount and price filed by a 10% holder and whoever controls it or
    # sits on its board (core/insider_duplicates.py, set after every fetch).
    # Left out of every sum across insiders (distinct_trades()).
    duplicate_report = models.BooleanField(
        default=False, db_default=False,
        help_text='Reports a trade another filing already stands for (core/insider_duplicates.py); '
                  'left out of every sum across insiders.')

    raw = models.JSONField(default=dict, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'insider_filings'
        ordering = ['-transaction_date', '-tmx_transaction_id']
        constraints = [
            models.UniqueConstraint(fields=['company', 'tmx_transaction_id'], name='insfil_company_tx_uniq'),
        ]
        indexes = [
            models.Index(fields=['company', 'transaction_date'], name='insfil_company_date_idx'),
            models.Index(fields=['category', 'transaction_date'], name='insfil_category_date_idx'),
        ]

    def __str__(self):
        return f"{self.company_id} {self.transaction_date} {self.insider_name} {self.amount}"

    @property
    def is_acquisition(self) -> bool:
        return self.amount > 0


class InsiderCoverageState(models.Model):
    """Per-company fetch state, and the coverage verdict."""

    #   pending    never asked
    #   covered    TMX returned filings for the symbol
    #   no_data    TMX answered but knows no filings (the "not covered" list)
    #   no_symbol  company has no ticker, or is not on TSX / TSX-V / CSE
    #   error      the last request failed; retried next run
    #   disabled   switched off by a superuser
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('covered', 'Covered'),
        ('no_data', 'No data on TMX'),
        ('no_symbol', 'No TMX symbol'),
        ('error', 'Error'),
        ('disabled', 'Disabled'),
    ]

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='insider_coverage')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending', db_index=True)
    # The symbol that answered (e.g. "GTCH:CNX"), or the last one tried.
    tmx_symbol = models.CharField(max_length=24, blank=True, default='')
    # Set by a superuser to override the ticker-derived symbol.
    symbol_override = models.CharField(max_length=24, blank=True, default='')

    fetch_attempts = models.PositiveIntegerField(default=0)
    consecutive_empty = models.PositiveSmallIntegerField(default=0)
    last_fetch_at = models.DateTimeField(null=True, blank=True)
    next_fetch_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Months requested on the last successful fetch (36 on first contact,
    # then the short refresh window).
    last_window_months = models.PositiveSmallIntegerField(default=0)

    filings_count = models.PositiveIntegerField(default=0)
    latest_transaction_date = models.DateField(null=True, blank=True)
    latest_filing_date = models.DateField(null=True, blank=True)
    last_result = models.CharField(max_length=300, blank=True, default='')
    last_error = models.TextField(blank=True, default='')
    notes = models.TextField(blank=True, default='')
    # Conviction score (core/insider_conviction.py): 0-100 with 50 neutral,
    # None without open-market trades in the window; the components that
    # explain it in `conviction`. Refreshed by the nightly fetch.
    conviction_score = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True)
    conviction = models.JSONField(default=dict, blank=True)
    conviction_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'insider_coverage_states'
        indexes = [
            models.Index(fields=['status', 'next_fetch_at'], name='inscov_status_next_idx'),
        ]

    def __str__(self):
        return f"{self.company_id}: {self.status} {self.tmx_symbol} next={self.next_fetch_at}"


class InsiderFetchRun(models.Model):
    """One execution of the insider fetch."""

    STATUS_CHOICES = [
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='running')
    dry_run = models.BooleanField(default=False)

    companies_selected = models.PositiveIntegerField(default=0)
    companies_fetched = models.PositiveIntegerField(default=0)
    requests_made = models.PositiveIntegerField(default=0)
    filings_new = models.PositiveIntegerField(default=0)
    filings_updated = models.PositiveIntegerField(default=0)
    companies_covered = models.PositiveIntegerField(default=0)
    companies_no_data = models.PositiveIntegerField(default=0)
    companies_no_symbol = models.PositiveIntegerField(default=0)
    errors = models.PositiveIntegerField(default=0)

    stats = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'insider_fetch_runs'
        ordering = ['-started_at']

    def __str__(self):
        return f"insider run {self.id} {self.status} {self.started_at:%Y-%m-%d %H:%M}"

    @property
    def duration_seconds(self):
        if self.finished_at:
            return int((self.finished_at - self.started_at).total_seconds())
        return None
