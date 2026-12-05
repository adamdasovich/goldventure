from django.db import migrations, models


class Migration(migrations.Migration):
    """Cross-Examine My Thesis (core/socrates_thesis.py): the owner's "Show
    my reasons if published". A boolean with a database default, so an old
    worker's INSERT between `migrate` and the reload still succeeds."""

    dependencies = [
        ('core', '0166_newsrelease_adjective_assay'),
    ]

    operations = [
        migrations.AddField(
            model_name='socratesdialogue',
            name='thesis_reasons_public',
            field=models.BooleanField(
                db_default=False, default=False,
                help_text='The owner allows the public page to show the reasons of a thesis.',
            ),
        ),
    ]
