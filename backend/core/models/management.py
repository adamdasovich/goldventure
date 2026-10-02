"""
Management-tab pipeline state.

The people themselves live in CompanyPerson (core/models/news.py), which the
onboarding scraper has written since 2025. This table is the per-company
schedule and memory of core/tasks_management.py: which pages held the team,
a hash of their text so an unchanged site costs no Claude call, and when to
look again. Management changes rarely, so each company is revisited about
monthly rather than on every nightly run.
"""

from django.db import models

from .users import Company


class ManagementScrapeState(models.Model):
    """One row per company: where its team page is and when to read it again."""

    # The outcome of the last read. Written by reads only; an admin's on/off
    # switch is `enabled`, which no read writes.
    STATUS_CHOICES = [
        ('pending', 'Not yet checked'),
        ('ok', 'Team read'),
        ('held', 'Team change seen once, applied when the next read agrees'),
        ('partial', 'A known team page did not load; read again before the rest'),
        ('no_page', 'No team page found'),
        ('no_people', 'Team page found, nobody read from it'),
        ('unreachable', 'Website unreachable'),
        ('failed', 'Extraction failed'),
    ]
    # What Claude's answer for content_hash's text was. Kept apart from
    # `status`, which a read that fails to load overwrites.
    OUTCOME_CHOICES = [
        ('', 'None stored'),
        ('ok', 'A team'),
        ('no_people', 'Nobody'),
        ('repeatable', 'A failure the same text would repeat'),
    ]

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name='management_scrape_state'
    )
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending', db_index=True)
    enabled = models.BooleanField(
        default=True, db_index=True,
        help_text='Off: never read, by the nightly run, onboarding or the command. '
                  'Admin-owned; no read writes it.',
    )
    team_url_override = models.URLField(
        max_length=1000, blank=True, default='',
        help_text='Read this page instead of discovering one, for a site whose team page '
                  'the discovery misses. Its on-site team links are still followed.',
    )
    # The pages the last successful read took people from, and the company
    # website they were found from: a changed website makes them another
    # site's, and the next read discovers afresh.
    team_urls = models.JSONField(default=list, blank=True)
    team_urls_website = models.CharField(max_length=1000, blank=True, default='')
    # sha256 of the letters of the page text Claude last read to a settled
    # answer, salted with the extraction version, and what that answer was.
    # Equal on the next visit means nothing changed and no call is made.
    content_hash = models.CharField(max_length=64, blank=True, default='')
    content_outcome = models.CharField(max_length=12, choices=OUTCOME_CHOICES, blank=True, default='')
    # A team change one read showed and a later one must confirm (status
    # 'held'): {'add': {name key: first-seen ISO time}, 'remove': {...}}
    # (core.tasks_management.pending_map also reads the list form stored
    # until 2026-10-02).
    pending_change = models.JSONField(default=dict, blank=True)
    people_found = models.PositiveIntegerField(default=0)

    last_crawl_at = models.DateTimeField(null=True, blank=True)
    last_extracted_at = models.DateTimeField(null=True, blank=True)
    next_crawl_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_result = models.CharField(max_length=300, blank=True, default='')
    consecutive_failures = models.PositiveSmallIntegerField(default=0)

    # News trigger (2026-10-01). A release announcing a management change
    # brings the company due on the next nightly run, then keeps it on a
    # short recheck until watch_until: the site's team page usually changes
    # days after the announcement, not the same day.
    trigger_release = models.ForeignKey(
        'core.NewsRelease', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='The newest release that brought this company due (core.tasks_management.sweep_management_news)',
    )
    watch_until = models.DateTimeField(
        null=True, blank=True,
        help_text='Until then the team page is re-read every couple of days; cleared once '
                  'a read shows someone joining or leaving',
    )

    # The last full answer was cut off at max_tokens (a team too large to
    # answer with bios): reads ask without bios at once until one names fewer
    # than tasks_management.BRIEF_RECHECK_PEOPLE people.
    read_without_bios = models.BooleanField(default=False)

    # The last Claude call, for cost tracking.
    model = models.CharField(max_length=60, blank=True, default='')
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)

    notes = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'management_scrape_states'
        verbose_name = 'Management scrape state'

    def __str__(self):
        return f"{self.company_id} management: {self.status}"
