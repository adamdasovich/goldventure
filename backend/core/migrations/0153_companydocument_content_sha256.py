from django.db import migrations, models


class Migration(migrations.Migration):
    """The deck refresh (core/company_decks.py): the hash of the file last
    read at a CompanyDocument's address, and when it was read."""

    dependencies = [
        ('core', '0152_financingstructure_series_iii'),
    ]

    operations = [
        migrations.AddField(
            model_name='companydocument',
            name='content_sha256',
            field=models.CharField(blank=True, default='', help_text='SHA-256 of the file last read at this address',
                                   max_length=64),
        ),
        migrations.AddField(
            model_name='companydocument',
            name='checked_at',
            field=models.DateTimeField(blank=True, help_text='When the deck refresh last read this address',
                                       null=True),
        ),
    ]
