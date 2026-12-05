"""Socrates and the Press Release: "The Release and the Record" (the
Socrates Personality Layer doc, section 4). core/release_record.py builds
the card; a row here is a card a member opened (private) or the editor
published, frozen as published.
"""
from django.conf import settings
from django.db import models


class ReleaseRecord(models.Model):
    STATUS_CHOICES = [
        ('private', 'Private'),
        ('published', 'Published'),
        ('withdrawn', 'Withdrawn'),
    ]

    release = models.OneToOneField('NewsRelease', on_delete=models.CASCADE, related_name='record_card')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='private')
    # The card as last built (private) or as published (frozen).
    card = models.JSONField(default=dict, blank=True)
    card_hash = models.CharField(max_length=64, blank=True, default='')
    built_at = models.DateTimeField(null=True, blank=True)
    # Members who opened it: how many times, the first, and when last.
    requests = models.PositiveIntegerField(default=0)
    first_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    last_requested_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'release_records'
        ordering = ['-last_requested_at']

    def __str__(self):
        return f'R{self.release_id} ({self.status})'


class ReleaseRecordCorrection(models.Model):
    """Printed under the published card with the date (the doc's risk
    review: a corrections line)."""
    record = models.ForeignKey(ReleaseRecord, on_delete=models.CASCADE, related_name='corrections')
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    class Meta:
        db_table = 'release_record_corrections'
        ordering = ['created_at', 'id']
