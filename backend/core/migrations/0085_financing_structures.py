"""Financing structures, amendments, LIFE flag and original amount.

Schema is additive. The data step gives every existing financing one
structure derived from its flat columns, records the announced amount, and
folds the retired 'flow_through' type (and the never-valid 'convertible')
back into the types the model actually offers. The flat columns are kept and
keep being maintained (Financing.sync_legacy_columns), so nothing that reads
them changes behaviour.
"""
import re
from decimal import Decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


WARRANTS_PER_UNIT_RE = re.compile(r'Warrants per unit:\s*([0-9.]+)', re.I)

EQUITY_TYPES = ('private_placement', 'bought_deal', 'rights_offering')


def build_structures(apps, schema_editor):
    Financing = apps.get_model('core', 'Financing')
    FinancingStructure = apps.get_model('core', 'FinancingStructure')

    for f in Financing.objects.all().iterator():
        update = ['original_amount']
        f.original_amount = f.amount_raised_usd

        if f.financing_type == 'flow_through':
            # Was a type; is a structure. The sale itself was a placement.
            f.financing_type = 'private_placement'
            update.append('financing_type')
            kind = 'ft_units' if f.has_warrants else 'ft_shares'
        elif f.financing_type == 'convertible':
            # Never a model choice; the form that wrote it classed debentures as debt.
            f.financing_type = 'debt'
            update.append('financing_type')
            kind = None
        elif f.financing_type in EQUITY_TYPES:
            kind = 'wc_units' if f.has_warrants else 'wc_shares'
        else:
            kind = None

        f.save(update_fields=update)

        if kind is None or f.amount_raised_usd is None:
            continue

        warrants_per_unit = None
        if kind.endswith('units'):
            m = WARRANTS_PER_UNIT_RE.search(f.notes or '')
            warrants_per_unit = Decimal(m.group(1)) if m else Decimal('1')

        FinancingStructure.objects.create(
            financing=f,
            kind=kind,
            amount=f.amount_raised_usd,
            price=f.price_per_share,
            securities_count=f.shares_issued,
            warrants_per_unit=warrants_per_unit,
            warrant_strike_price=f.warrant_strike_price if kind.endswith('units') else None,
            warrant_expiry_date=f.warrant_expiry_date if kind.endswith('units') else None,
            sort_order=0,
        )


def noop(apps, schema_editor):
    # The flat columns were never touched, so dropping the tables (the
    # schema reverse) restores the pre-0085 state. Type renames stay.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0084_newsreleaseflag_jev'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='financing',
            name='is_life',
            field=models.BooleanField(
                default=False,
                help_text='Sold under the Listed Issuer Financing Exemption (LIFE)',
            ),
        ),
        migrations.AddField(
            model_name='financing',
            name='original_amount',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=15, null=True,
                help_text='Amount first announced, before any upsize or closing adjustment',
            ),
        ),
        migrations.AlterField(
            model_name='financing',
            name='financing_type',
            field=models.CharField(
                choices=[
                    ('private_placement', 'Private Placement'),
                    ('bought_deal', 'Bought Deal'),
                    ('rights_offering', 'Rights Offering'),
                    ('warrant_exercise', 'Warrant Exercise'),
                    ('debt', 'Debt Financing'),
                    ('royalty_stream', 'Royalty/Stream'),
                    ('other', 'Other'),
                ],
                max_length=30,
            ),
        ),
        migrations.CreateModel(
            name='FinancingStructure',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(
                    choices=[
                        ('wc_shares', 'Working Capital Shares'),
                        ('wc_units', 'Working Capital Units'),
                        ('ft_shares', 'Flow-Through Shares'),
                        ('ft_units', 'Flow-Through Units'),
                        ('ft_shares_s2', 'Flow-Through Shares - Series II'),
                        ('ft_units_s2', 'Flow-Through Units - Series II'),
                    ],
                    max_length=20,
                )),
                ('amount', models.DecimalField(
                    decimal_places=2, max_digits=15,
                    help_text='Gross proceeds from this structure, same currency as the financing',
                )),
                ('price', models.DecimalField(blank=True, decimal_places=4, max_digits=10, null=True)),
                ('securities_count', models.BigIntegerField(
                    blank=True, null=True, help_text='Shares or units issued under this structure',
                )),
                ('warrants_per_unit', models.DecimalField(
                    blank=True, decimal_places=2, max_digits=4, null=True,
                    help_text='0.5 for a half warrant, 1 for a full warrant',
                )),
                ('warrant_strike_price', models.DecimalField(blank=True, decimal_places=4, max_digits=10, null=True)),
                ('warrant_expiry_date', models.DateField(blank=True, null=True)),
                ('sort_order', models.PositiveSmallIntegerField(default=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('financing', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='structures', to='core.financing',
                )),
            ],
            options={
                'db_table': 'financing_structures',
                'ordering': ['sort_order', 'id'],
            },
        ),
        migrations.AddConstraint(
            model_name='financingstructure',
            constraint=models.UniqueConstraint(
                fields=('financing', 'kind'), name='uniq_financing_structure_kind',
            ),
        ),
        migrations.CreateModel(
            name='FinancingAmendment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(
                    choices=[
                        ('upsize', 'Upsize'),
                        ('downsize', 'Downsize'),
                        ('reprice', 'Repricing'),
                        ('close', 'Closing'),
                        ('extend', 'Extension'),
                        ('supersede', 'Superseded'),
                    ],
                    max_length=12,
                )),
                ('previous_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=15, null=True)),
                ('new_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=15, null=True)),
                ('effective_date', models.DateField(help_text='Date of the release that announced the change')),
                ('press_release_url', models.URLField(blank=True, max_length=500)),
                ('notes', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='financing_amendments', to=settings.AUTH_USER_MODEL,
                )),
                ('financing', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='amendments', to='core.financing',
                )),
                ('source_news_flag', models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='amendments', to='core.newsreleaseflag',
                )),
            ],
            options={
                'db_table': 'financing_amendments',
                'ordering': ['effective_date', 'id'],
            },
        ),
        migrations.RunPython(build_structures, noop),
    ]
