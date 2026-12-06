# The editor's corrected wording of a question for the public page
# (SocratesTurn.public_question, 2026-12-06). Additive; db_default so an
# old worker's INSERT between migrate and the reload still works.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0170_financing_terms_mark'),
    ]

    operations = [
        migrations.AddField(
            model_name='socratesturn',
            name='public_question',
            field=models.TextField(blank=True, db_default='', default=''),
        ),
    ]
