"""Phrase of the Week (the Socrates Personality Layer doc, section 7).

One entry a Friday: a practice found in at least three releases from three
companies in the past 7 days, its figures from saved queries
(core/phrase_of_the_week.py), a fictional example the editor writes, and a
fixed closing line. Nothing publishes it but the editor.
"""
from django.conf import settings
from django.db import models


class PhraseOfTheWeek(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('published', 'Published'),
        ('withdrawn', 'Withdrawn'),
    ]

    # The Friday the week ends on (Toronto); the past 7 days are Saturday to it.
    week_ending = models.DateField(unique=True)
    # A key of core.phrase_of_the_week.PRACTICES.
    practice = models.CharField(max_length=40)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='draft')
    # {key: {value, display, rows: [...]}}, as the saved queries last gave them.
    figures = models.JSONField(default=dict, blank=True)
    # A hash of the figures' values: Publish sends back the one the editor
    # read, and a re-run that changes any figure is refused until read again.
    figures_hash = models.CharField(max_length=64, blank=True, default='')
    figures_at = models.DateTimeField(null=True, blank=True)
    # The editor's fictional example, printed after "An example, fictional:".
    example = models.TextField(blank=True, default='')
    # The entry as published (title, paragraphs with their figures), frozen
    # so a later change to a template does not rewrite a published week.
    rendered = models.JSONField(default=dict, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='phrases_published',
    )
    x_post_id = models.CharField(max_length=40, blank=True, default='')
    x_posted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'phrase_of_the_week'
        ordering = ['-week_ending']

    def __str__(self):
        return f'{self.week_ending} {self.practice} ({self.status})'


class PhraseCorrection(models.Model):
    """Printed under the entry with its date (the doc: within one business
    day of a valid complaint)."""
    entry = models.ForeignKey(PhraseOfTheWeek, on_delete=models.CASCADE, related_name='corrections')
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+',
    )

    class Meta:
        db_table = 'phrase_of_the_week_corrections'
        ordering = ['created_at', 'id']
