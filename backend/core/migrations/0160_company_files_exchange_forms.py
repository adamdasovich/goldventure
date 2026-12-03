from django.db import migrations, models

# The release-text guards for exchange documents went by Company.exchange ==
# 'asx' (news_bodies.DATELINE_SKIP_EXCHANGES), and five issuers that file an
# exchange's forms are stored under their Canadian listing. Stored headlines
# the ASX / RNS form rules name, 2026-12-03: AuMEGA 167 of 429, Mithril 111
# of 285, Resouro 32 of 92, Orosur 21 of 174 (AIM); Southern Cross Gold's
# list is its ASX announcements (IRM), read without the forms.
DUAL_LISTED = {143: 'Orosur', 188: 'Mithril', 210: 'Resouro', 318: 'AuMEGA', 402: 'Southern Cross'}


def mark(apps, schema_editor):
    Company = apps.get_model('core', 'Company')
    for company_id, name in DUAL_LISTED.items():
        Company.objects.filter(id=company_id, name__icontains=name).update(files_exchange_forms=True)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0159_drop_company_news'),
    ]

    operations = [
        migrations.AddField(
            model_name='company',
            name='files_exchange_forms',
            field=models.BooleanField(
                db_default=False, default=False,
                help_text=("Its announcements include an exchange's forms and periodic documents (ASX, AIM), "
                           "whose titles repeat and whose dates are not a dateline. Tick for a dual-listed "
                           "issuer stored under its Canadian exchange; a company stored as ASX counts already."),
            ),
        ),
        migrations.RunPython(mark, migrations.RunPython.noop),
    ]
