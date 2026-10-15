"""A 'correction' index event: a constituent's price history was replaced
(it had carried another listing's prints) and the divisor absorbed the
switch. Choices only; no data changes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0114_company_share_count_provenance'),
    ]

    operations = [
        migrations.AlterField(
            model_name='indexevent',
            name='kind',
            field=models.CharField(choices=[
                ('base', 'Base'),
                ('proposal', 'Reconstitution proposal'),
                ('reconstitution', 'Reconstitution applied'),
                ('deletion', 'Deletion between reviews'),
                ('share_change', 'Share count adjusted for a split'),
                ('restatement', 'Published level restated'),
                ('accept', 'Admin accepted a frozen price or a share count'),
                ('hold', 'Day held or carried'),
                ('correction', 'Price history replaced; the switch absorbed by the divisor'),
            ], max_length=20),
        ),
    ]
