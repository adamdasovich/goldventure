from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0102_management_read_name_key'),
    ]

    operations = [
        migrations.AddField(
            model_name='managementscrapestate',
            name='read_without_bios',
            field=models.BooleanField(default=False),
        ),
    ]
