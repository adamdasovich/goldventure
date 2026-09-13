"""Show LinkedIn posting status, or print the URL that authorises it.

    python manage.py linkedin_auth            # status
    python manage.py linkedin_auth --url      # print the authorisation URL to open
"""
from django.core.management.base import BaseCommand

from core.models import LinkedInCredential
from core.social import linkedin_client


class Command(BaseCommand):
    help = "LinkedIn posting status; --url prints the one-time authorisation link."

    def add_arguments(self, parser):
        parser.add_argument("--url", action="store_true", help="print the authorisation URL")

    def handle(self, *args, **opts):
        if not linkedin_client.is_configured():
            self.stdout.write(self.style.ERROR(
                "LINKEDIN_CLIENT_ID, LINKEDIN_CLIENT_SECRET and LINKEDIN_ORGANIZATION_ID are not all set"))
            return
        self.stdout.write(f"organization: {linkedin_client.organization_urn()}")
        self.stdout.write(f"redirect uri: {linkedin_client.redirect_uri()}")

        cred = LinkedInCredential.current()
        if cred is None:
            self.stdout.write("token: none (not yet authorised)")
        else:
            days = cred.seconds_left / 86400
            state = "EXPIRED" if cred.is_expired else f"{days:.0f} days left"
            self.stdout.write(f"token: expires {cred.expires_at:%Y-%m-%d} ({state})")
            self.stdout.write(f"authorised by: {cred.authorized_by or 'unknown'}")
            self.stdout.write(f"refresh token: {'yes, until ' + cred.refresh_expires_at.strftime('%Y-%m-%d') if cred.can_refresh else 'no'}")
            self.stdout.write(f"thumbnail uploaded: {'yes' if cred.thumbnail_image_urn else 'not yet'}")

        if opts["url"]:
            self.stdout.write("")
            self.stdout.write("Open this URL in a browser while signed in to LinkedIn as a page admin:")
            self.stdout.write(linkedin_client.authorization_url())
            self.stdout.write("(valid for 15 minutes)")
