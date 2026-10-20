"""LinkedIn company-page posting is gone (the owner cancelled the account on
2026-10-20): the credential table and the two post columns on the weekly
report. The X columns stay."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0117_drop_investor_models'),
    ]

    operations = [
        migrations.DeleteModel(name='LinkedInCredential'),
        migrations.RemoveField(model_name='weeklyindustryreport', name='linkedin_post_id'),
        migrations.RemoveField(model_name='weeklyindustryreport', name='linkedin_posted_at'),
    ]
