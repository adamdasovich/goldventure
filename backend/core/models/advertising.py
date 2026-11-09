"""
The audience figures the /advertise media kit quotes, one row per month.

Frozen once a month (core/advertising.py) so the page quotes the same
numbers all month and a buyer can be shown how they were measured. GA4 has
been polluted by crawler farms three times; the snapshot excludes the known
sources, and the page says so.
"""

from django.db import models


class AudienceSnapshot(models.Model):
    period_start = models.DateField()
    period_end = models.DateField(unique=True)
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'audience_snapshots'
        ordering = ['-period_end']

    def __str__(self):
        return f"Audience {self.period_start} to {self.period_end}"
