"""
Subscriber CSV exports: the download log and the superuser suspension switch.

The design is docs/DATA_EXPORTS.md §2.5. Every export request writes an
ExportLog row, served or refused, because the limits count from it (a cache
flush cannot reset a durable count), the abuse rules read it, and the admin
view shows refusals beside the downloads.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class ExportLog(models.Model):
    """One export request: a server CSV, or the ping a browser-side tool export sends."""

    STATUS_CHOICES = [
        # Admitted and streaming; finish() settles it to ok or error, and
        # limits.settle_stale() closes one whose process died mid-stream.
        ('running', 'Running'),
        ('ok', 'Served'),
        ('throttled', 'Refused: too many a minute'),
        ('busy', 'Refused: another export running'),
        ('capped', 'Refused: daily or monthly maximum'),
        ('blocked', 'Refused: exports suspended'),
        ('error', 'Failed'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='export_logs')
    # 'companies', 'financings:structures' (a non-default view), 'tool:peer-comparison'.
    export_key = models.CharField(max_length=60)
    filters = models.JSONField(default=dict, blank=True)
    # True when any filter differs from the export's default: the
    # whole-database rule counts unfiltered pulls only.
    filtered = models.BooleanField(default=False)
    full_text = models.BooleanField(default=False)
    rows = models.IntegerField(default=0)
    bytes = models.BigIntegerField(default=0)
    duration_ms = models.IntegerField(default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='ok')
    detail = models.CharField(max_length=200, blank=True, default='')
    # Admin-only (docs/DATA_EXPORTS.md §1.4): read by the shared-IP rule and
    # the dashboard, never returned to the user.
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True, default='')
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'export_logs'
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['user', '-started_at'], name='exportlog_user_idx'),
            models.Index(fields=['export_key', '-started_at'], name='exportlog_key_idx'),
            models.Index(fields=['ip', '-started_at'], name='exportlog_ip_idx'),
        ]

    def __str__(self):
        return f'{self.user_id} {self.export_key} {self.status} {self.started_at:%Y-%m-%d %H:%M}'


class ExportSuspension(models.Model):
    """A superuser's stop on one user's exports. Lifting it is deleting the row."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name='export_suspension')
    until = models.DateTimeField(null=True, blank=True, help_text='Blank: until lifted.')
    reason = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'export_suspensions'

    def __str__(self):
        return f'{self.user_id} until {self.until or "lifted"}'

    def is_active(self, now=None):
        return self.until is None or self.until > (now or timezone.now())
