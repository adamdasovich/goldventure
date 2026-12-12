from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from django.utils.text import slugify
from decimal import Decimal



# Note: Abstract base models available in base_models.py for future refactoring
# from .base_models import TimestampedModel, SoftDeleteModel, ActivatableModel


# ============================================================================
# CORE USER & COMPANY MODELS
# ============================================================================

class User(AbstractUser):
    """Extended user model with role-based access"""
    USER_TYPES = [
        ('admin', 'Platform Admin'),
        ('company', 'Company Representative'),
        ('investor', 'Investor'),
        ('analyst', 'Analyst'),
        ('mining_company', 'Mining Company'),
        ('prospector', 'Prospector'),
        ('broker', 'Broker / Advisor'),
        ('student', 'Student'),
    ]
    user_type = models.CharField(max_length=20, choices=USER_TYPES, default='investor')
    company = models.ForeignKey('Company', on_delete=models.SET_NULL, null=True, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    linkedin_url = models.URLField(blank=True)
    bio = models.TextField(blank=True)
    # When the user last opened their dashboard daily briefing — powers the
    # "since your last visit" framing.
    last_briefing_seen = models.DateTimeField(null=True, blank=True)
    # The Saturday watchlist briefing email. On for new accounts since
    # 2026-12-08 (the owner's decision, migration 0174; it was opt-in), and
    # switched on that day for every active account that had not said no to
    # email (backup /root/emails_on_backup_20261208-182032.json). Sent only
    # to a watchlist with companies in it; one-click unsubscribe and the
    # sender's postal address on every send (CASL).
    email_briefing_enabled = models.BooleanField(default=True)
    # Opt-out (default on) for the Friday weekly industry report email.
    # Every send carries a one-click unsubscribe link and the sender's postal
    # address (CASL), and the dashboard has a switch. Migration 0081 turned it
    # on for every account that existed on 2026-09-22.
    email_weekly_industry_report_enabled = models.BooleanField(default=True)
    # The daily watchlist alerts digest: one email an evening listing what
    # happened at watched companies that day, nothing on a quiet day. On for
    # new accounts since 2026-12-08, as the Saturday email above (it was
    # opt-in, migration 0127).
    email_alerts_enabled = models.BooleanField(default=True)
    # Which events the digest carries. Keys: news, financings, insiders,
    # documents (booleans; documents since 2026-12-02: a new technical report
    # or financial filing processed for a watched company) and price_move_pct
    # (a number, or null for no price alerts). Missing keys take
    # ALERT_PREFERENCE_DEFAULTS.
    alert_preferences = models.JSONField(default=dict, blank=True)
    # When the one-time welcome email was sent — guards against double-sends
    # and makes the existing-user backfill batch safe to re-run.
    welcome_email_sent_at = models.DateTimeField(null=True, blank=True)
    # The last Toronto day this account made a signed-in API request, stamped
    # once a day by core.authentication.SeenJWTAuthentication (2026-12-02).
    # Not last_login: Django's password-reset token hashes last_login, so a
    # visit from another device would void a reset link sent minutes before.
    last_seen_at = models.DateTimeField(null=True, blank=True)
    # When the reader pressed "Tell me when unlimited questions are
    # available" on the cap panel (first press only; 2026-12-02). The count
    # of these is the demand the paid tier waits on (owner, 2026-10-17).
    socrates_unlimited_interest_at = models.DateTimeField(null=True, blank=True)
    # The A/B arms this browser was in when the account was opened
    # ({'prof1': 'b', ...}), copied from its jmi_ab_* cookies by
    # register_user (core/ab_tests.py, 2026-12-11). Sign-ups per arm are
    # counted from here; GA4 never sees which arm an account came from.
    ab_arms = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'users'

    ALERT_PREFERENCE_DEFAULTS = {
        'news': True,
        'financings': True,
        'insiders': True,
        'documents': True,
        'price_move_pct': 10,
    }

    def alert_settings(self):
        """alert_preferences with the defaults filled in."""
        prefs = dict(self.ALERT_PREFERENCE_DEFAULTS)
        if isinstance(self.alert_preferences, dict):
            prefs.update({k: v for k, v in self.alert_preferences.items() if k in prefs})
        return prefs


class WeeklyMailLog(models.Model):
    """
    One row per weekly email delivered: (user, kind, week_ending). The Monday
    briefing and the Friday industry report run under acks_late, so a worker
    lost mid-loop redelivers the whole task, which used to mail everyone a
    second time; the send loops skip the users logged here (audit 2026-10-24).
    Imported by module path (core.models.users), not re-exported.
    """
    KINDS = [
        ('briefing', 'Weekly watchlist briefing'),
        ('industry_report', 'Weekly industry report'),
        # Daily: week_ending holds the digest's date.
        ('alerts', 'Daily watchlist alerts'),
        # Once per account, ever: week_ending holds the day it was sent
        # (core/socrates_emails.py).
        ('first_question', 'First-question note'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='weekly_mail_logs')
    kind = models.CharField(max_length=20, choices=KINDS)
    week_ending = models.DateField()
    sent_at = models.DateTimeField(auto_now_add=True)
    # 'alerts' only: the end of the window that digest covered (6 PM, or an
    # early manual run's start); the next digest starts here. It used to be
    # written over sent_at, so sent_at was not the send time. Empty for the
    # weekly kinds, and for alerts rows from before 2026-11-04, whose
    # sent_at still holds it (migration 0128 copied it across).
    window_end = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'weekly_mail_logs'
        unique_together = [('user', 'kind', 'week_ending')]

    def __str__(self):
        return f"{self.kind} {self.week_ending} -> user {self.user_id}"


class SavedView(models.Model):
    """
    A tool page as a member set it up, kept to open again (2026-12-02): the
    investor tools read their filters from the address, so a view is the
    page's path and query. Listed on the dashboard; saved with one button on
    the tool page (components/SaveViewButton.tsx), and kept through sign-up
    for a visitor (lib/pendingAction `save_view`). Imported by module path
    (core.models.users), not re-exported.
    """
    MAX_PER_USER = 20

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='saved_views')
    # A path on this site with its query, never a full address
    # (views/saved_views.clean_path).
    path = models.CharField(max_length=500)
    title = models.CharField(max_length=200)
    tool = models.CharField(max_length=60, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'saved_views'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['user', 'path'], name='saved_view_user_path'),
        ]

    def __str__(self):
        return f"{self.user_id}: {self.path}"


class GrowthSnapshot(models.Model):
    """
    The growth plan's numbers as they stood on one day (2026-12-08), written
    by the Monday quality mail's task (core/growth_cohorts.record). The
    returning-watchers count depends on `User.last_seen_at`, which keeps
    only the latest day, so it cannot be worked out later: until this table
    each Monday's email was its only record. One row a Toronto day; a second
    write the same day replaces it. Imported by module path
    (core.models.users), not re-exported.
    """
    taken_on = models.DateField(unique=True)
    readers = models.PositiveIntegerField()
    seen_7d = models.PositiveIntegerField()
    watching_5 = models.PositiveIntegerField()
    returning_watchers = models.PositiveIntegerField()
    # Readers with each watchlist email switched off (both are on by
    # default since 2026-12-08, so an off is a reader's own choice).
    saturday_off = models.PositiveIntegerField(default=0)
    alerts_off = models.PositiveIntegerField(default=0)
    # The whole of growth_cohorts.summary() that day (cohort table included).
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'growth_snapshots'
        ordering = ['-taken_on']

    def __str__(self):
        return f"{self.taken_on}: {self.returning_watchers} returning watchers"


class Company(models.Model):
    """Junior mining companies"""
    COMPANY_STATUS = [
        ('private', 'Private'),
        ('public', 'Public - Listed'),
        ('public_cpc', 'CPC/SPAC'),
        ('subsidiary', 'Subsidiary'),
    ]

    EXCHANGE_CHOICES = [
        ('tsx', 'TSX'),
        ('tsxv', 'TSX Venture'),
        ('cse', 'CSE'),
        ('otc', 'OTC'),
        ('asx', 'ASX'),
        ('aim', 'AIM London'),
        ('nyse', 'NYSE'),
        ('nyse_american', 'NYSE American'),
        ('nasdaq', 'NASDAQ'),
        ('other', 'Other'),
    ]

    APPROVAL_STATUS = [
        ('pending_approval', 'Pending Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    COMPANY_SIZE_CHOICES = [
        ('1-10', '1-10 employees'),
        ('11-50', '11-50 employees'),
        ('51-200', '51-200 employees'),
        ('201-500', '201-500 employees'),
        ('501-1000', '501-1000 employees'),
        ('1000+', '1000+ employees'),
    ]

    name = models.CharField(max_length=200)
    slug = models.SlugField(
        max_length=220,
        blank=True,
        default='',
        help_text="URL-friendly slug derived from name; used in /companies/{id}-{slug}",
    )
    legal_name = models.CharField(max_length=200, blank=True)
    former_names = models.TextField(
        blank=True,
        default='',
        help_text=(
            "Previous names, one per line, most recent first. Appended "
            "automatically by save() whenever `name` changes. Plain text "
            "rather than a JSON list so it substring-matches the same way "
            "`name` does — see Company.name_q()."
        ),
    )
    ticker_symbol = models.CharField(max_length=10, blank=True)
    exchange = models.CharField(max_length=20, choices=EXCHANGE_CHOICES, blank=True)
    status = models.CharField(max_length=20, choices=COMPANY_STATUS)

    # Corporate info
    incorporation_date = models.DateField(null=True, blank=True)
    jurisdiction = models.CharField(max_length=100, blank=True)
    website = models.URLField(blank=True)
    news_url = models.URLField(blank=True, default='', help_text="Custom news page URL if different from standard patterns")
    last_working_news_url = models.URLField(blank=True, default='', help_text="Auto-cached: URL pattern that last successfully found news")
    # The few sites that refuse the droplet's datacenter IP outright (the
    # SiteGround sg-captcha stub, pair Networks' closed 443). With this
    # ticked AND settings.SCRAPER_EGRESS_PROXY_URL set, the news crawl and
    # the management read go through the paid residential proxy
    # (mcp_servers/egress_proxy.py). Either one missing: the direct route.
    use_egress_proxy = models.BooleanField(
        default=False,
        help_text=("Fetch this company's site through the paid egress proxy "
                   "(SCRAPER_EGRESS_PROXY_URL). Only for a site that blocks the server's IP: "
                   "SiteGround's sg-captcha stub, a host that never opens 443 to us. "
                   "Does nothing until the proxy URL is configured."),
    )
    # An issuer whose announcements are an exchange's as well as its own:
    # ASX-listed (also when the exchange stored here is its TSX-V or TSX
    # listing: Mithril, Resouro, AuMEGA, Southern Cross) or on AIM (Orosur).
    # Its list holds forms and periodic documents whose titles repeat
    # ("Change of Director's Interest Notice", "Total Voting Rights") and
    # whose dates are no dateline, so the release-text rules that compare
    # headlines and datelines across a company's rows leave it alone
    # (news_bodies.files_exchange_forms). A company stored with exchange
    # 'asx' counts without the tick.
    files_exchange_forms = models.BooleanField(
        default=False, db_default=False,
        help_text=("Its announcements include an exchange's forms and periodic documents (ASX, AIM), "
                   "whose titles repeat and whose dates are not a dateline. Tick for a dual-listed "
                   "issuer stored under its Canadian exchange; a company stored as ASX counts already."),
    )
    # When the weekly document-discovery crawl last visited this company's
    # site. The discovery task orders by this (nulls first) and stamps it after
    # every visit — including failed crawls, so a broken site cannot pin itself
    # to the head of the rotation and starve everyone behind it. Without this
    # the task sliced [:limit] off default ordering and crawled the same 25
    # companies every week, forever.
    last_discovered_at = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text="Last visit by the weekly document-discovery crawl",
    )
    headquarters_city = models.CharField(max_length=100, blank=True)
    headquarters_country = models.CharField(max_length=100, blank=True)

    # Key contacts
    ceo_name = models.CharField(max_length=200, blank=True)
    cfo_name = models.CharField(max_length=200, blank=True)
    ir_contact_name = models.CharField(max_length=200, blank=True)
    ir_contact_email = models.EmailField(blank=True)
    ir_contact_phone = models.CharField(max_length=20, blank=True)

    # Market data
    market_cap_usd = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    shares_outstanding = models.BigIntegerField(null=True, blank=True)
    # Where the count came from and when: 'tmx' (the exchange's own figure,
    # weekly refresh), 'yahoo' (backfill / non-Canadian listings), 'admin',
    # 'filing', or '' for a count of unknown provenance (onboarding, older
    # scripts). The index snapshots its own counts at each review.
    shares_outstanding_source = models.CharField(max_length=20, blank=True, default='')
    shares_outstanding_as_of = models.DateField(null=True, blank=True)
    current_price = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    # The US trading symbol beside the home listing (core/us_listing.py,
    # 2026-12-09): read weekly from the company's own releases, where the
    # listings stand together ("(TSXV: AUMB) (OTCQX: AUMBF)"). `us_market`
    # is a key of us_listing.US_MARKETS (otcqx, otcqb, otcid, pink, otc,
    # nyse_american, nyse, nasdaq). `us_symbol_source` is 'release' or
    # 'admin'; an editor's symbol is never changed by the weekly read.
    # `us_symbol_seen_on` is the newest release that states it.
    us_symbol = models.CharField(max_length=10, blank=True, default='')
    us_market = models.CharField(max_length=20, blank=True, default='')
    us_symbol_source = models.CharField(max_length=20, blank=True, default='')
    us_symbol_seen_on = models.DateField(null=True, blank=True)
    us_symbol_checked_at = models.DateTimeField(null=True, blank=True)

    # Meta
    description = models.TextField(blank=True)
    logo_url = models.URLField(blank=True)
    is_active = models.BooleanField(default=True)
    # Admin override for the JMI sub-index assignment (core/index_calc.py
    # assign_commodity). Empty = read it from the projects. A
    # Project.COMMODITY_TYPES key; validated by the review endpoint.
    index_commodity = models.CharField(max_length=20, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Soft delete fields (critical records should never be hard deleted)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        'User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='deleted_companies'
    )

    # Auto-population fields
    tagline = models.CharField(max_length=500, blank=True, help_text="Company tagline or slogan")
    logo_file = models.ImageField(upload_to='company_logos/', blank=True, null=True)
    source_website_url = models.URLField(blank=True, help_text="Original website URL used for scraping")
    auto_populated = models.BooleanField(default=False, help_text="Was this company auto-populated via scraping?")
    last_scraped_at = models.DateTimeField(null=True, blank=True, help_text="Last time data was scraped")
    data_completeness_score = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="0-100 score indicating data completeness"
    )
    requires_manual_review = models.BooleanField(default=False, help_text="Flagged for manual review")

    # Additional contact fields
    general_email = models.EmailField(blank=True)
    media_email = models.EmailField(blank=True)
    general_phone = models.CharField(max_length=30, blank=True)

    # Social media
    linkedin_url = models.URLField(blank=True)
    twitter_url = models.URLField(blank=True)
    facebook_url = models.URLField(blank=True)
    youtube_url = models.URLField(blank=True)

    # Address
    street_address = models.CharField(max_length=300, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)

    # User submission fields
    approval_status = models.CharField(
        max_length=20,
        choices=APPROVAL_STATUS,
        default='approved',
        help_text="Approval status for user-submitted companies"
    )
    company_size = models.CharField(max_length=20, choices=COMPANY_SIZE_CHOICES, blank=True)
    industry = models.CharField(max_length=100, blank=True)
    contact_email = models.EmailField(blank=True, help_text="Main contact email for user-submitted companies")
    brief_description = models.CharField(max_length=2000, blank=True, help_text="Brief company description")
    presentation = models.TextField(blank=True, help_text="Company presentation text for user submissions")
    rejection_reason = models.TextField(blank=True, help_text="Reason for rejection if status is rejected")
    submitted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='submitted_companies',
        help_text="User who submitted this company"
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_companies',
        help_text="Admin who reviewed this company"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True, help_text="When the company was reviewed")
    is_user_submitted = models.BooleanField(default=False, help_text="Was this company submitted by a user?")

    class Meta:
        db_table = 'companies'
        verbose_name_plural = 'companies'
        ordering = ['name']
        indexes = [
            models.Index(fields=['is_active'], name='idx_company_is_active'),
            models.Index(fields=['approval_status'], name='idx_company_approval_status'),
            models.Index(fields=['is_active', 'approval_status'], name='idx_company_active_status'),
            models.Index(fields=['ticker_symbol'], name='idx_company_ticker'),
            # Added by migration 0056 but never declared here, so makemigrations
            # kept proposing to drop it. Slug is the lookup key for company
            # URLs, so the index stays and the model now matches the database.
            models.Index(fields=['slug'], name='idx_company_slug'),
        ]

    def __str__(self):
        return f"{self.name} ({self.ticker_symbol})" if self.ticker_symbol else self.name

    @property
    def profile_path(self) -> str:
        """Canonical path of the profile page: /companies/{id}-{slug}
        (/companies/{id} alone also resolves and redirects). One place for
        the rule; the assistant's sources, the Core Shack card and the
        subscription emails all build links from it."""
        return f"/companies/{self.id}-{self.slug}" if self.slug else f"/companies/{self.id}"

    @classmethod
    def from_db(cls, db, field_names, values):
        # Stash the name as loaded so save() can tell a rename from a no-op.
        # Skipped when name was deferred (.only()/.defer()) — reading it here
        # would fire a second query per row.
        instance = super().from_db(db, field_names, values)
        if 'name' in field_names:
            instance._loaded_name = instance.name
        return instance

    @property
    def former_names_list(self):
        """`former_names` as a list, most recent first, blanks dropped."""
        return [n.strip() for n in self.former_names.splitlines() if n.strip()]

    def add_former_name(self, old_name):
        """
        Record a previous name. Most recent first, case-insensitively deduped,
        and never the company's current name.

        Also prunes the current name out of the existing list: renaming A -> B
        and later back to A must not leave the company listed as formerly
        itself. Returns True if `former_names` changed at all, which includes
        a prune with no addition.
        """
        old_name = (old_name or '').strip()
        current = (self.name or '').strip().casefold()

        existing = [n for n in self.former_names_list if n.casefold() != current]

        if (old_name and old_name.casefold() != current
                and not any(n.casefold() == old_name.casefold() for n in existing)):
            existing.insert(0, old_name)

        new_value = '\n'.join(existing)
        changed = new_value != self.former_names
        self.former_names = new_value
        return changed

    @staticmethod
    def name_q(term, prefix=''):
        """
        Match a company by name, including names it used to trade under.

        Renames are routine in this sector — a TSXV name change arrives with a
        new ticker and usually a consolidation — and articles, filings and
        documents keep using the old name long afterwards. Matching `name`
        alone silently drops all of them on the floor the day we rename.

        `prefix` walks a relation, e.g. name_q(term, 'company__') to filter a
        queryset of something that points at Company.

        A blank term matches nothing. `icontains=''` matches every row, and
        several callers — the AI assistant's company tools among them — pass a
        caller-supplied string straight through without checking it, so an
        empty one would quietly return an arbitrary company as the answer.
        """
        term = (term or '').strip()
        if not term:
            return models.Q(pk__in=[])
        return (
            models.Q(**{f'{prefix}name__icontains': term})
            | models.Q(**{f'{prefix}former_names__icontains': term})
        )

    @staticmethod
    def identity_q(term, prefix=''):
        """`name_q` plus an exact ticker match — the usual 'find this company
        from a free-text identifier' filter. Blank matches nothing: an empty
        ticker would otherwise match every company that has no ticker."""
        term = (term or '').strip()
        if not term:
            return models.Q(pk__in=[])
        return (
            Company.name_q(term, prefix)
            | models.Q(**{f'{prefix}ticker_symbol__iexact': term})
        )

    @classmethod
    def find_by_exact_name(cls, name, queryset=None):
        """
        Find the company that goes, or used to go, by exactly this name.

        For duplicate detection on create — where `name_q`'s substring match
        is far too loose ("Gold Corp." would collide with half the table).
        A company re-encountered under its pre-rename name is the same
        company, not a new one.

        Two steps because `former_names` is newline-separated text: the
        `icontains` narrows to a handful of candidates in the database, then
        the exact per-line comparison happens in Python. That avoids building
        a regex out of a company name, where a stray '.' or '(' would either
        match too much or blow up.
        """
        name = (name or '').strip()
        if not name:
            return None

        qs = cls.objects if queryset is None else queryset
        match = qs.filter(name__iexact=name).first()
        if match:
            return match

        folded = name.casefold()
        for candidate in qs.filter(former_names__icontains=name):
            if any(n.casefold() == folded for n in candidate.former_names_list):
                return candidate
        return None

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        # A caller saving only current_price is not renaming anything, so leave
        # slug and former_names alone. Fields derived from name are only
        # touched when name itself is being written.
        touching_name = update_fields is None or 'name' in update_fields
        also_write = []

        # Keep slug in sync with name. Truncated to 220 to leave room in the URL.
        if self.name and touching_name:
            expected = slugify(self.name)[:220]
            if self.slug != expected:
                self.slug = expected
                also_write.append('slug')

        # Record the outgoing name on a rename. Compared stripped, so that
        # re-saving a name that picked up stray whitespace is not filed as a
        # rename to itself.
        loaded_name = getattr(self, '_loaded_name', None)
        renamed = (
            loaded_name is not None
            and loaded_name.strip() != (self.name or '').strip()
        )
        if self.pk and touching_name and renamed:
            if self.add_former_name(loaded_name):
                also_write.append('former_names')

        # An explicit update_fields would otherwise drop the derived columns —
        # that is how a slug ends up stranded against a name it no longer
        # matches.
        if update_fields is not None and also_write:
            kwargs['update_fields'] = list(update_fields) + also_write

        super().save(*args, **kwargs)
        self._loaded_name = self.name

    def calculate_completeness_score(self):
        """Calculate data completeness score based on filled fields"""
        fields_weights = {
            'name': 10,
            'ticker_symbol': 8,
            'exchange': 5,
            'website': 8,
            'description': 10,
            'ceo_name': 5,
            'ir_contact_email': 5,
            'headquarters_city': 3,
            'headquarters_country': 3,
            'logo_url': 5,
            'market_cap_usd': 5,
            'shares_outstanding': 5,
            'linkedin_url': 3,
            'twitter_url': 2,
        }
        # Check projects exist
        has_projects = self.projects.exists() if self.pk else False

        score = 0
        total_weight = sum(fields_weights.values()) + 13  # +13 for projects

        for field, weight in fields_weights.items():
            value = getattr(self, field, None)
            if value:
                score += weight

        if has_projects:
            score += 13

        self.data_completeness_score = int((score / total_weight) * 100)
        return self.data_completeness_score

    def soft_delete(self, user=None):
        """Soft delete this company record."""
        self.is_deleted = True
        self.deleted_at = timezone.now()
        if user:
            self.deleted_by = user
        self.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])

    def restore(self):
        """Restore a soft-deleted company record."""
        self.is_deleted = False
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])


# ============================================================================
# MINING PROJECT MODELS
# ============================================================================

