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

    STATUS_CHOICES = [
        ('pending', 'Not yet checked'),
        ('ok', 'Team read'),
        ('no_page', 'No team page found'),
        ('no_people', 'Team page found, nobody read from it'),
        ('unreachable', 'Website unreachable'),
        ('failed', 'Extraction failed'),
        ('disabled', 'Disabled'),
    ]

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name='management_scrape_state'
    )
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending', db_index=True)
    team_url_override = models.URLField(
        max_length=1000, blank=True, default='',
        help_text='Read this page instead of discovering one, for a site whose team page '
                  'the discovery misses. Its on-site team links are still followed.',
    )
    # The pages the last successful read took people from.
    team_urls = models.JSONField(default=list, blank=True)
    # sha256 of the rendered page text Claude last read. Equal on the next
    # visit means nothing changed: the people are re-marked as seen and no
    # call is made.
    content_hash = models.CharField(max_length=64, blank=True, default='')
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
