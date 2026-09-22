# Weekly industry report email becomes opt-out.
#
# The flag defaulted to False and nothing ever set it, so the Friday report
# had zero email recipients. Registered users are an existing business
# relationship, so implied consent covers a default-on send under CASL; the
# hard requirements are the one-click unsubscribe and the sender's postal
# address, both of which the email now carries. This flips the default for
# new accounts and turns the flag on for every active account that exists.
#
# Reversing sets the default back to False and leaves user rows untouched —
# an opt-out someone has made must not be undone by a rollback.

from django.db import migrations, models


def enable_for_existing_users(apps, schema_editor):
    User = apps.get_model('core', 'User')
    User.objects.filter(is_active=True).update(
        email_weekly_industry_report_enabled=True,
    )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0080_guide'),
    ]

    operations = [
        migrations.AlterField(
            model_name='user',
            name='email_weekly_industry_report_enabled',
            field=models.BooleanField(default=True),
        ),
        migrations.RunPython(enable_for_existing_users, noop),
    ]
