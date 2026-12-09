"""
Service companies and investment dealers: the directory's own tables.

Deliberately not rows in `Company`. Company feeds the price fetch, share
counts, insider fetch, news crawl, management reads, financial hunt, screener,
index universe and Socrates' company tools; a lab or a dealer stored there
would need an exclusion in every one of them. These tables meet the issuer
data only through ServiceMention: a release, a financing or a report that
names the firm.

Phase 1 of the advertising plan (2026-11-09): the firms, their aliases, the
mentions extracted from stored releases and financings, and the superuser's
onboarding of a firm from its website URL. Claims, paid tiers, inquiries and
sponsorships come later and get their own tables then.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

KINDS = [
    ('service', 'Service company'),
    ('dealer', 'Investment dealer'),
]


class ServiceCategory(models.Model):
    """Two-level tree, seeded from core/service_catalog.py. A top-level
    category also decides which mention roles its firms can hold
    (service_catalog.ROLES_BY_TOP_CATEGORY)."""
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE,
                               related_name='children')
    kind = models.CharField(max_length=10, choices=KINDS, default='service')
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True, default='')
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = 'service_categories'
        ordering = ['sort_order', 'name']
        verbose_name_plural = 'service categories'

    def __str__(self):
        return self.name

    @property
    def top(self) -> 'ServiceCategory':
        return self.parent if self.parent_id else self


class ServiceProvider(models.Model):
    TIERS = [('free', 'Free'), ('featured', 'Featured'), ('premium', 'Premium')]
    STATUS = [
        ('unclaimed', 'Unclaimed'),          # built by us: seed, extraction or a superuser's onboarding
        ('claimed', 'Claimed'),
        ('pending_review', 'Pending review'),
        ('published', 'Published'),
        ('draft', 'Draft'),                  # a superuser onboarding held back from publishing
        ('suspended', 'Suspended'),
        ('opted_out', 'Opted out'),
    ]
    # Shown once the public directory exists (Phase 2).
    PUBLIC_STATUSES = ('unclaimed', 'claimed', 'published')
    SOURCES = [
        ('seed', 'Seed list'),
        ('url_onboarding', 'Onboarded from its website'),
        ('admin', 'Added by an admin'),
    ]
    EMPLOYEE_BANDS = [
        ('1-10', '1-10'), ('11-50', '11-50'), ('51-200', '51-200'), ('201-1000', '201-1,000'),
        ('1001-10000', '1,001-10,000'), ('10000+', '10,000+'),
    ]

    kind = models.CharField(max_length=10, choices=KINDS, default='service')
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, blank=True, default='')
    legal_name = models.CharField(max_length=200, blank=True, default='')
    website = models.URLField(blank=True, default='')
    # The website's host without "www.", lower case: the duplicate check for
    # onboarding and, later, the domain a claimant's work email must match.
    domain = models.CharField(max_length=200, blank=True, default='', db_index=True)
    logo_url = models.URLField(max_length=500, blank=True, default='')
    tagline = models.CharField(max_length=120, blank=True, default='')
    description = models.TextField(max_length=2000, blank=True, default='')
    founded_year = models.PositiveSmallIntegerField(null=True, blank=True)
    employee_band = models.CharField(max_length=12, choices=EMPLOYEE_BANDS, blank=True, default='')
    hq_city = models.CharField(max_length=100, blank=True, default='')
    hq_region = models.CharField(max_length=10, blank=True, default='', help_text="ISO 3166-2, e.g. CA-ON")
    hq_country = models.CharField(max_length=100, blank=True, default='')
    listed_ticker = models.CharField(max_length=20, blank=True, default='')
    listed_exchange = models.CharField(max_length=40, blank=True, default='')

    categories = models.ManyToManyField(ServiceCategory, related_name='providers', blank=True)
    commodities = models.JSONField(default=list, blank=True, help_text="Project.COMMODITY_TYPES keys")
    service_regions = models.JSONField(default=list, blank=True, help_text="ISO 3166-2 codes, e.g. CA-ON, US-NV, PE")
    serves_worldwide = models.BooleanField(default=False)
    qp_count = models.PositiveIntegerField(null=True, blank=True, help_text="Qualified persons on staff")

    # Dealers only. Nothing here is shown as a registration until an admin
    # has checked it (registration_checked_at).
    ciro_member = models.BooleanField(default=False)
    registration_note = models.CharField(max_length=300, blank=True, default='')
    registration_checked_at = models.DateTimeField(null=True, blank=True)
    offers_retail_accounts = models.BooleanField(default=False)

    general_email = models.EmailField(blank=True, default='')
    phone = models.CharField(max_length=40, blank=True, default='')
    linkedin_url = models.URLField(blank=True, default='')
    inquiry_email = models.EmailField(blank=True, default='', help_text="Where leads go (Premium, later)")

    # The firm's own news or blog page (core/service_releases.py); found by
    # the crawl when empty, editable on the admin page.
    news_url = models.URLField(max_length=500, blank=True, default='')
    releases_checked_at = models.DateTimeField(null=True, blank=True)
    # Firm-level review (2026-11-09): once an admin has read a sample of the
    # firm's matches and trusts them, its 0.8 mentions are confirmed, now and
    # by every later extraction run. Below 0.8 is still read one by one.
    mentions_trusted_at = models.DateTimeField(null=True, blank=True)
    mentions_trusted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                            on_delete=models.SET_NULL, related_name='+')

    tier = models.CharField(max_length=10, choices=TIERS, default='free')
    status = models.CharField(max_length=20, choices=STATUS, default='unclaimed')
    source = models.CharField(max_length=20, choices=SOURCES, default='admin')
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='+')
    verification_method = models.CharField(max_length=20, blank=True, default='',
                                           help_text="How the claim was checked: domain_email or admin")

    is_active = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_providers'
        ordering = ['name']
        indexes = [models.Index(fields=['kind', 'status', 'tier'], name='idx_svc_provider_kind_status')]

    def __str__(self):
        return self.name

    @property
    def profile_path(self) -> str:
        return f"/services/{self.id}-{self.slug}" if self.slug else f"/services/{self.id}"

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if self.name and (update_fields is None or 'name' in update_fields):
            self.slug = slugify(self.name)[:220]
            if update_fields is not None and 'slug' not in update_fields:
                kwargs['update_fields'] = list(update_fields) + ['slug']
        if update_fields is None or 'website' in update_fields:
            from core.service_catalog import domain_of
            self.domain = domain_of(self.website)
            if update_fields is not None and 'domain' not in update_fields:
                kwargs['update_fields'] = list(kwargs['update_fields']) + ['domain']
        super().save(*args, **kwargs)

    def soft_delete(self):
        self.is_deleted = True
        self.is_active = False
        self.deleted_at = timezone.now()
        self.save(update_fields=['is_deleted', 'is_active', 'deleted_at', 'updated_at'])


class ServiceProviderAlias(models.Model):
    """A name the extractor matches in release text. A short acronym (ALS,
    SGS, SRK) is case-sensitive so it never matches an ordinary word."""
    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='aliases')
    alias = models.CharField(max_length=200)
    case_sensitive = models.BooleanField(default=False)

    class Meta:
        db_table = 'service_provider_aliases'
        constraints = [models.UniqueConstraint(fields=['provider', 'alias'], name='uniq_svc_alias_per_provider')]

    def __str__(self):
        return f"{self.alias} -> {self.provider_id}"


class ServiceOffering(models.Model):
    """One service the firm sells, as its site describes it."""
    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='offerings')
    category = models.ForeignKey(ServiceCategory, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='offerings')
    name = models.CharField(max_length=160)
    description = models.CharField(max_length=500, blank=True, default='')
    # Rig types, methods, detection limits, turnaround: whatever the site states.
    capabilities = models.JSONField(default=dict, blank=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = 'service_offerings'
        ordering = ['sort_order', 'id']


class ServiceOffice(models.Model):
    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='offices')
    name = models.CharField(max_length=160, blank=True, default='')
    city = models.CharField(max_length=100, blank=True, default='')
    region = models.CharField(max_length=10, blank=True, default='', help_text="ISO 3166-2, e.g. CA-ON")
    country = models.CharField(max_length=100, blank=True, default='')
    address = models.CharField(max_length=300, blank=True, default='')
    phone = models.CharField(max_length=40, blank=True, default='')
    email = models.EmailField(blank=True, default='')
    is_head_office = models.BooleanField(default=False)

    class Meta:
        db_table = 'service_offices'
        ordering = ['-is_head_office', 'country', 'city']


class ServiceCertification(models.Model):
    """An accreditation or safety certificate the site states. Shown as a
    badge only once verified_at is set (an admin has seen the certificate or
    the accreditor's register)."""
    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='certifications')
    standard = models.CharField(max_length=80, help_text="ISO/IEC 17025, ISO 9001, ISO 14001, ISO 45001, COR ...")
    scope = models.CharField(max_length=300, blank=True, default='')
    number = models.CharField(max_length=80, blank=True, default='')
    issued_by = models.CharField(max_length=160, blank=True, default='')
    valid_until = models.DateField(null=True, blank=True)
    document_url = models.URLField(max_length=500, blank=True, default='')
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'service_certifications'
        ordering = ['standard']


class ServiceMention(models.Model):
    """A firm named in the issuer data, in a role: the facts every profile
    starts from. Payment never changes these rows; an admin's review does
    (status)."""
    ROLES = [
        ('assay_lab', 'Laboratory'),
        ('driller', 'Drilling contractor'),
        ('geophysics', 'Geophysical contractor'),
        ('report_author', 'Report author'),
        ('consultant', 'Consultant'),
        ('lead_agent', 'Lead agent'),
        ('finder', 'Finder'),
    ]
    SOURCES = [('release', 'News release'), ('financing', 'Financing record'), ('document', 'Report')]
    STATUS = [('pending', 'Pending'), ('confirmed', 'Confirmed'), ('rejected', 'Rejected')]
    # At or above this the extractor found the role cue in the sentence that
    # names the firm; below it, only in a neighbouring sentence.
    CONFIRM_THRESHOLD = 0.8

    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='mentions')
    company = models.ForeignKey('core.Company', on_delete=models.CASCADE, related_name='service_mentions')
    project = models.ForeignKey('core.Project', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='+')
    news_release = models.ForeignKey('core.NewsRelease', null=True, blank=True, on_delete=models.CASCADE,
                                     related_name='service_mentions')
    financing = models.ForeignKey('core.Financing', null=True, blank=True, on_delete=models.CASCADE,
                                  related_name='service_mentions')
    document = models.ForeignKey('core.Document', null=True, blank=True, on_delete=models.CASCADE,
                                 related_name='service_mentions')
    role = models.CharField(max_length=20, choices=ROLES)
    source = models.CharField(max_length=10, choices=SOURCES, default='release')
    alias = models.CharField(max_length=200, blank=True, default='', help_text="The alias that matched")
    evidence = models.CharField(max_length=500, help_text="The sentence that names the firm")
    mentioned_on = models.DateField()
    confidence = models.FloatField(default=0.8)
    jev_role_p = models.FloatField(
        null=True, blank=True,
        help_text="Jev's probability that the text says the firm did this work for the company "
                  "(core.service_mentions.jev_role_probability, 2026-12-08); null when not asked")
    status = models.CharField(max_length=10, choices=STATUS, default='pending')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'service_mentions'
        constraints = [
            models.UniqueConstraint(fields=['provider', 'news_release', 'role'],
                                    condition=Q(news_release__isnull=False),
                                    name='uniq_svc_mention_release_role'),
            models.UniqueConstraint(fields=['provider', 'financing', 'role'],
                                    condition=Q(financing__isnull=False),
                                    name='uniq_svc_mention_financing_role'),
        ]
        indexes = [
            models.Index(fields=['provider', '-mentioned_on'], name='idx_svc_mention_provider'),
            models.Index(fields=['company', 'role'], name='idx_svc_mention_company'),
            models.Index(fields=['status', 'confidence'], name='idx_svc_mention_review'),
        ]

    def __str__(self):
        return f"{self.provider_id} {self.role} @ company {self.company_id}"


class ServiceProviderRelease(models.Model):
    """A post on the firm's own news page or blog. Not a NewsRelease: that
    table needs an issuer and feeds financing flags, Jev typing, summaries,
    embeddings and the weekly report, none of which a lab's blog belongs in.
    Read by Socrates (mcp_servers/services_tools.py)."""
    BODY_STATUS = [
        ('feed', 'Text from the feed'),
        ('fetched', 'Fetched from the page'),
        ('failed', 'Page did not load'),
        ('empty', 'No text on the page'),
        ('binary', 'Not text'),
    ]
    SOURCES = [('feed', 'RSS or Atom feed'), ('listing', 'News page links'), ('crawler', 'News crawler')]

    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='releases')
    title = models.CharField(max_length=500)
    url = models.URLField(max_length=500)
    release_date = models.DateField(null=True, blank=True)
    summary = models.TextField(blank=True, default='', help_text="The feed's own excerpt, when it has one")
    full_text = models.TextField(blank=True, default='')
    body_status = models.CharField(max_length=10, choices=BODY_STATUS, blank=True, default='')
    source = models.CharField(max_length=10, choices=SOURCES, default='feed')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_provider_releases'
        ordering = ['-release_date', '-id']
        constraints = [models.UniqueConstraint(fields=['provider', 'url'], name='uniq_svc_release_url')]
        indexes = [models.Index(fields=['provider', '-release_date'], name='idx_svc_release_provider')]

    def __str__(self):
        return f"{self.provider_id}: {self.title[:60]}"


class ServiceOnboardingRun(models.Model):
    """One superuser onboarding of a firm from its website URL: the
    checklist the admin page shows, and what the run cost."""
    STATUS = [
        ('queued', 'Queued'),
        ('running', 'Running'),
        ('done', 'Done'),
        ('stopped', 'Stopped'),     # an expected end: unsafe URL, domain already on file
        ('failed', 'Failed'),
    ]
    url = models.URLField(max_length=500)
    kind = models.CharField(max_length=10, choices=KINDS + [('auto', 'Decide from the site')], default='auto')
    publish = models.BooleanField(default=True, help_text="Off = save the profile as a draft")
    provider = models.ForeignKey(ServiceProvider, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='onboarding_runs')
    status = models.CharField(max_length=10, choices=STATUS, default='queued')
    # {step: {"status": "done|stopped|failed|skipped", "summary": str, "at": iso}}
    steps = models.JSONField(default=dict, blank=True)
    # The model's answer as returned, for audit and for re-saving without a
    # second Claude call.
    extracted = models.JSONField(default=dict, blank=True)
    pages_read = models.JSONField(default=list, blank=True)
    used_browser = models.BooleanField(default=False)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=8, decimal_places=4, default=0)
    error = models.CharField(max_length=500, blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'service_onboarding_runs'
        ordering = ['-created_at']

    def mark(self, step: str, status: str, summary: str = ''):
        steps = dict(self.steps or {})
        steps[step] = {'status': status, 'summary': (summary or '')[:500],
                       'at': timezone.now().isoformat(timespec='seconds')}
        self.steps = steps
        fields = ['steps']
        if status in ('stopped', 'failed'):
            self.status = status
            self.error = (summary or '')[:500]
            self.finished_at = timezone.now()
            fields += ['status', 'error', 'finished_at']
        self.save(update_fields=fields)

    def step_done(self, step: str) -> bool:
        return (self.steps or {}).get(step, {}).get('status') in ('done', 'skipped')


class ServiceProviderMember(models.Model):
    """A user who manages a firm's profile, added when an admin approves
    their claim (ServiceClaimRequest). Members edit the profile's basics on
    /account/service-listing; categories, aliases and mentions stay the
    admin's."""
    ROLES = [('owner', 'Owner'), ('editor', 'Editor')]
    VERIFIED_VIA = [('domain_email', "Work email on the firm's domain"), ('admin', 'Checked by an admin')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='service_memberships')
    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='members')
    role = models.CharField(max_length=10, choices=ROLES, default='owner')
    verified_via = models.CharField(max_length=20, choices=VERIFIED_VIA, default='admin')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'service_provider_members'
        constraints = [models.UniqueConstraint(fields=['user', 'provider'], name='uniq_svc_member')]

    def __str__(self):
        return f"{self.user_id} -> {self.provider_id}"


class ServiceClaimRequest(models.Model):
    """A firm claiming its profile, or asking for it to be removed. The
    requester confirms the work email by a link sent to it, then an admin
    approves on /admin/service-providers (the CompanyAccessRequest pattern
    with the email step added): a claim adds a member, a removal sets the
    profile to opted_out. Only the token's SHA-256 is stored."""
    INTENTS = [('claim', 'Claim the profile'), ('remove', 'Remove the profile')]
    STATUS = [
        ('awaiting_email', 'Waiting for the email link'),
        ('pending', 'Waiting for review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ]
    OPEN = ('awaiting_email', 'pending')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='service_claims')
    provider = models.ForeignKey(ServiceProvider, on_delete=models.CASCADE, related_name='claims')
    intent = models.CharField(max_length=10, choices=INTENTS, default='claim')
    work_email = models.EmailField()
    job_title = models.CharField(max_length=120)
    message = models.CharField(max_length=1000, blank=True, default='')
    token_hash = models.CharField(max_length=64, db_index=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default='awaiting_email')
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name='+')
    review_notes = models.CharField(max_length=500, blank=True, default='')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'service_claim_requests'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(
            fields=['user', 'provider'], condition=models.Q(status__in=('awaiting_email', 'pending')),
            name='uniq_open_svc_claim_per_user')]
        indexes = [models.Index(fields=['status', '-created_at'], name='idx_svc_claim_status')]

    def __str__(self):
        return f"{self.intent} {self.provider_id} by {self.user_id} ({self.status})"

    @property
    def email_domain(self) -> str:
        return self.work_email.rsplit('@', 1)[-1].lower() if '@' in self.work_email else ''

    @property
    def domain_matches(self) -> bool:
        # Either side may be a subdomain of the other: staff at bmo.com for a
        # firm whose site is capitalmarkets.bmo.com, or ca.alsglobal.com
        # mail for alsglobal.com.
        d, firm = self.email_domain, (self.provider.domain or '').lower()
        return bool(d and firm and '.' in d and (d == firm or d.endswith('.' + firm) or firm.endswith('.' + d)))
