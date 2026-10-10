# Written by hand 2026-10-10 (review of 4bb921c): public_slug goes from a
# nullable unique column to the optional-string convention (blank, default
# '') with uniqueness only among published slugs. The RunPython clears the
# NULLs the first version wrote on create() before the column turns NOT NULL.

from django.db import migrations, models
from django.db.models import Q


def null_slugs_to_blank(apps, schema_editor):
    SocratesDialogue = apps.get_model('core', 'SocratesDialogue')
    SocratesDialogue.objects.filter(public_slug__isnull=True).update(public_slug='')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0105_socrates_dialogues'),
    ]

    operations = [
        migrations.RunPython(null_slugs_to_blank, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='socratesdialogue',
            name='public_slug',
            field=models.SlugField(blank=True, default='', max_length=140),
        ),
        migrations.AddConstraint(
            model_name='socratesdialogue',
            constraint=models.UniqueConstraint(
                condition=~Q(public_slug=''),
                fields=('public_slug',),
                name='socrates_dialogue_public_slug_unique',
            ),
        ),
    ]
