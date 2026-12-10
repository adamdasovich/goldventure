from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0182_monthlyfinancingreport'),
    ]

    operations = [
        migrations.AddField(
            model_name='financing',
            name='receipts_in_escrow',
            field=models.BooleanField(
                default=False, db_default=False,
                help_text='Subscription receipts still in escrow: not yet shares. Clear it when they convert.',
            ),
        ),
    ]
