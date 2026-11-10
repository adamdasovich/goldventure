"""
The audience figures the /advertise media kit quotes, one row per month.

Frozen once a month (core/advertising.py) so the page quotes the same
numbers all month and a buyer can be shown how they were measured. GA4 has
been polluted by crawler farms three times; the snapshot excludes the known
sources, and the page says so.
"""

from django.conf import settings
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


class AdvertisingRates(models.Model):
    """
    The rate card /advertise quotes, one row (pk=1), edited on
    /admin/advertise. The terms and what each buys are fixed in
    core/advertising.py (CORE_SHACK_RATES, whose prices are also the
    defaults); ``core_shack`` holds the prices by term, and a term missing
    from it falls back to the default.
    """
    core_shack = models.JSONField(default=dict, blank=True)
    make_good_impressions = models.PositiveIntegerField(default=150)
    list_rate_engaged_sessions = models.PositiveIntegerField(default=3000)
    directory_founding = models.PositiveIntegerField(default=300)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')

    class Meta:
        db_table = 'advertising_rates'
        verbose_name = 'Advertising rates'
        verbose_name_plural = 'Advertising rates'

    @classmethod
    def load(cls) -> 'AdvertisingRates':
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return 'Advertising rates'
