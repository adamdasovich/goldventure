"""Investor, InvestorPosition and InvestorCommunication are gone: one row
(a 2025-11-30 test user), nothing wrote them, their dependents were empty,
and the tool that read them (financial_list_investors) was retired on
2026-10-14. Participants in a placement, if ever wanted, are a
financing-keyed model, not this one."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0116_indexconstituent_split_markers'),
    ]

    operations = [
        migrations.DeleteModel(name='InvestorCommunication'),
        migrations.DeleteModel(name='InvestorPosition'),
        migrations.DeleteModel(name='Investor'),
    ]
