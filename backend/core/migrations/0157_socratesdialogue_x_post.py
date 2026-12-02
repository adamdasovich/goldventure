from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0156_user_last_seen_and_unlimited_interest'),
    ]

    operations = [
        migrations.AddField(
            model_name='socratesdialogue',
            name='x_post_id',
            field=models.CharField(blank=True, db_default='', default='', max_length=40),
        ),
        migrations.AddField(
            model_name='socratesdialogue',
            name='x_posted_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
