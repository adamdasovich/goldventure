"""
The Core Shack: the paid featured-company placement on the homepage.

Named for the room at PDAC where juniors lay out their drill core for
investors: a company showing its rocks, not a company the site vouches for.
One issuer at a time, one week at a time, labelled as paid, and built mostly
from the platform's own live data (price, last financing, insider filings,
latest release, flagship project) with the company's paid copy limited to a
headline and one pitch line. The data rows cannot be removed by the buyer.

A feature is a row here; the dossier around it is assembled at request time
by core/views/core_shack.py (cached ten minutes), so the card never shows a
stale price or a release the company would rather it did not.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

HEADLINE_MAX = 60
PITCH_MAX = 160
CTA_LABEL_MAX = 24
FILINGS_NOTE_MAX = 280

# Every stat the card can show in its three live chips. The admin picks
# three; the dossier builder fills them from the platform.
STAT_CHOICES = [
    ('market_cap', 'Market cap'),
    ('price', 'Share price'),
    ('last_financing', 'Last financing'),
    ('insider_net_90d', 'Insider net, 90 days'),
    ('flagship_stage', 'Flagship project stage'),
    ('releases_90d', 'Releases, 90 days'),
    ('shares_outstanding', 'Shares outstanding'),
]
DEFAULT_STATS = ['market_cap', 'last_financing', 'insider_net_90d']


class CoreShackFeature(models.Model):
    company = models.ForeignKey(
        'core.Company', on_delete=models.CASCADE, related_name='core_shack_features',
    )
    # The paid copy. Everything else on the card is the platform's data.
    headline = models.CharField(max_length=HEADLINE_MAX)
    pitch = models.CharField(max_length=PITCH_MAX)
    # The primary button always goes to the company's profile page (the
    # reader reaches the website from there). This optional second link is
    # for a deck or a presentation: the company's own site, a platform path,
    # or a document hosted here; validated in the view.
    cta_label = models.CharField(max_length=CTA_LABEL_MAX, blank=True, default='More from the company')
    cta_url = models.CharField(max_length=500, blank=True, default='')

    start_date = models.DateField()
    end_date = models.DateField()
    is_active = models.BooleanField(default=True, help_text="Off = never shown, whatever the dates.")

    # Who paid. 'company_plan' weeks come out of the annual company plan's
    # allowance (core/advertising.py plan_weeks, checked in the view);
    # 'unpaid' is a test or a demonstration (every run before 2026-11-10).
    PAID_BY = [
        ('invoice', 'Invoiced'),
        ('company_plan', 'Annual company plan'),
        ('unpaid', 'Unpaid (test or demonstration)'),
    ]
    paid_by = models.CharField(max_length=20, choices=PAID_BY, default='invoice')

    # Disclosure. The text is rendered under the card as written.
    disclosure_text = models.CharField(
        max_length=200, blank=True, default='',
        help_text="Empty = 'Paid placement. {Company} paid for this position.'",
    )

    # Optional.
    image_url = models.CharField(max_length=500, blank=True, default='',
                                 help_text="Project photo, 16:9. Uploaded through the admin or an https URL.")
    video_url = models.URLField(max_length=500, blank=True, default='')
    stats = models.JSONField(default=list, blank=True,
                             help_text="Three keys from STAT_CHOICES; empty = the default three.")
    event_label = models.CharField(max_length=120, blank=True, default='')
    event_date = models.DateField(null=True, blank=True)
    event_url = models.URLField(max_length=500, blank=True, default='')
    flagship_project = models.ForeignKey(
        'core.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text="Overrides the company's is_flagship project on the card.",
    )
    filings_note = models.CharField(max_length=FILINGS_NOTE_MAX, blank=True, default='',
                                    help_text="'What to look at in our filings', pointing at a document on the platform.")
    filings_url = models.CharField(max_length=500, blank=True, default='')

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_shack_feature'
        ordering = ['-start_date', '-id']
        indexes = [models.Index(fields=['is_active', 'start_date', 'end_date'])]

    def __str__(self):
        return f"{self.company.name}: {self.start_date} to {self.end_date}"

    @property
    def status(self) -> str:
        today = timezone.localdate()
        if not self.is_active:
            return 'off'
        if self.end_date < today:
            return 'past'
        if self.start_date > today:
            return 'scheduled'
        return 'live'

    @classmethod
    def current(cls, today=None):
        """The feature on show today: the newest-starting active one whose
        window covers the day. Overlaps resolve to the latest start."""
        today = today or timezone.localdate()
        return (cls.objects.filter(is_active=True, start_date__lte=today, end_date__gte=today)
                .select_related('company', 'flagship_project')
                .order_by('-start_date', '-id').first())
