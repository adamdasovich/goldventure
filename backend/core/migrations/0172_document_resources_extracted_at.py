from django.db import migrations, models


class Migration(migrations.Migration):
    """Document.resources_extracted_at: when `extract_resources` last read a technical report (null: never)."""

    dependencies = [
        ('core', '0171_socrates_public_question'),
    ]

    operations = [
        migrations.AddField(
            model_name='document',
            name='resources_extracted_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
