# Review flags on the financial-document catalogue: machine-readable quirk
# markers set by the hunt and the finalize task (core/financial_quirks.py).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0082_financial_documents'),
    ]

    operations = [
        migrations.AddField(
            model_name='financialdocument',
            name='needs_review',
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name='financialdocument',
            name='review_flags',
            field=models.JSONField(blank=True, default=list),
        ),
    ]
