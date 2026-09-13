"""Credentials for posting to social platforms that use expiring OAuth tokens."""
from django.db import models
from django.utils import timezone


class LinkedInCredential(models.Model):
    """The one LinkedIn token used to post as the company page.

    LinkedIn issues 60-day access tokens through a member login, and only
    approved partners get refresh tokens. So the token lives in the database,
    written by the OAuth callback, rather than in .env where nobody would
    notice it silently expiring. One row is enough: there is one page.
    """

    access_token = models.TextField()
    refresh_token = models.TextField(blank=True, default='')
    expires_at = models.DateTimeField()
    refresh_expires_at = models.DateTimeField(null=True, blank=True)
    scope = models.CharField(max_length=300, blank=True, default='')
    # urn:li:organization:{id} the token is allowed to post as.
    organization_urn = models.CharField(max_length=80)
    # Name of the member who authorised, for the status command.
    authorized_by = models.CharField(max_length=200, blank=True, default='')
    # The site image uploaded once as the article thumbnail, reused since.
    thumbnail_image_urn = models.CharField(max_length=120, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'linkedin_credentials'

    def __str__(self):
        return f"LinkedIn token for {self.organization_urn} (expires {self.expires_at:%Y-%m-%d})"

    @property
    def seconds_left(self) -> float:
        return (self.expires_at - timezone.now()).total_seconds()

    @property
    def is_expired(self) -> bool:
        return self.seconds_left <= 0

    @property
    def can_refresh(self) -> bool:
        return bool(self.refresh_token) and (
            self.refresh_expires_at is None or self.refresh_expires_at > timezone.now()
        )

    @classmethod
    def current(cls):
        return cls.objects.order_by('-created_at').first()
