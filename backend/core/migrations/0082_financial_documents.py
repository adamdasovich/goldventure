# Financial-document pipeline: catalogue, per-company hunt state, section
# index and run metrics. See core/models/financials.py.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0081_weekly_report_email_default_on'),
    ]

    operations = [
        migrations.AlterField(
            model_name='documentprocessingjob',
            name='document_type',
            field=models.CharField(
                choices=[
                    ('ni43101', 'NI 43-101 Technical Report'),
                    ('pea', 'Preliminary Economic Assessment'),
                    ('news_release', 'News Release'),
                    ('financial_statement', 'Financial Statement'),
                    ('mda', 'MD&A'),
                    ('annual_report', 'Annual Report'),
                    ('presentation', 'Presentation'),
                    ('fact_sheet', 'Fact Sheet'),
                    ('other', 'Other'),
                ],
                default='ni43101',
                max_length=30,
            ),
        ),
        migrations.CreateModel(
            name='FinancialPipelineRun',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('started_at', models.DateTimeField(auto_now_add=True)),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
                ('status', models.CharField(choices=[('running', 'Running'), ('completed', 'Completed'), ('stopped_resources', 'Stopped: resource pressure'), ('failed', 'Failed')], default='running', max_length=20)),
                ('dry_run', models.BooleanField(default=False)),
                ('companies_selected', models.PositiveIntegerField(default=0)),
                ('companies_crawled', models.PositiveIntegerField(default=0)),
                ('companies_skipped_resources', models.PositiveIntegerField(default=0)),
                ('pages_fetched', models.PositiveIntegerField(default=0)),
                ('candidates_seen', models.PositiveIntegerField(default=0)),
                ('documents_new', models.PositiveIntegerField(default=0)),
                ('documents_queued', models.PositiveIntegerField(default=0)),
                ('documents_archived', models.PositiveIntegerField(default=0)),
                ('mem_available_min_mb', models.IntegerField(blank=True, null=True)),
                ('mem_available_max_mb', models.IntegerField(blank=True, null=True)),
                ('load1_max', models.FloatField(blank=True, null=True)),
                ('memory_psi_max', models.FloatField(blank=True, null=True)),
                ('resource_waits_seconds', models.PositiveIntegerField(default=0)),
                ('stats', models.JSONField(blank=True, default=dict)),
                ('error_message', models.TextField(blank=True, default='')),
            ],
            options={
                'db_table': 'financial_pipeline_runs',
                'ordering': ['-started_at'],
            },
        ),
        migrations.CreateModel(
            name='FinancialHuntState',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('hunt_status', models.CharField(choices=[('pending', 'Pending'), ('active', 'Active'), ('no_page', 'No Financials Page'), ('sedar_only', 'SEDAR-only'), ('exhausted', 'Exhausted'), ('disabled', 'Disabled')], db_index=True, default='pending', max_length=12)),
                ('financials_url', models.URLField(blank=True, default='', max_length=2000)),
                ('fiscal_year_end_month', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('fiscal_year_end_day', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('latest_period_end', models.DateField(blank=True, null=True)),
                ('awaiting_period_end', models.DateField(blank=True, null=True)),
                ('awaiting_deadline', models.DateField(blank=True, null=True)),
                ('crawl_attempts', models.PositiveIntegerField(default=0)),
                ('misses_since_deadline', models.PositiveSmallIntegerField(default=0)),
                ('last_crawl_at', models.DateTimeField(blank=True, null=True)),
                ('next_crawl_at', models.DateTimeField(blank=True, db_index=True, null=True)),
                ('last_result', models.CharField(blank=True, default='', max_length=300)),
                ('documents_found', models.PositiveIntegerField(default=0)),
                ('notes', models.TextField(blank=True, default='')),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('company', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='financial_hunt_state', to='core.company')),
            ],
            options={
                'db_table': 'financial_hunt_states',
            },
        ),
        migrations.AddIndex(
            model_name='financialhuntstate',
            index=models.Index(fields=['hunt_status', 'next_crawl_at'], name='finhunt_status_next_idx'),
        ),
        migrations.CreateModel(
            name='FinancialDocument',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('doc_kind', models.CharField(choices=[('annual_fs', 'Annual Financial Statements'), ('interim_fs', 'Interim Financial Statements'), ('annual_mda', 'Annual MD&A'), ('interim_mda', 'Interim MD&A'), ('annual_report', 'Annual Report'), ('aif', 'Annual Information Form'), ('other_financial', 'Other Financial Document')], db_index=True, max_length=20)),
                ('fiscal_year', models.IntegerField(blank=True, db_index=True, null=True)),
                ('fiscal_quarter', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('period_end', models.DateField(blank=True, db_index=True, null=True)),
                ('period_end_inferred', models.BooleanField(default=False)),
                ('includes_mda', models.BooleanField(default=False)),
                ('source_url', models.URLField(max_length=2000)),
                ('canonical_url', models.URLField(max_length=2000, unique=True)),
                ('source_page', models.URLField(blank=True, default='', max_length=2000)),
                ('link_text', models.CharField(blank=True, default='', max_length=300)),
                ('context_text', models.CharField(blank=True, default='', max_length=500)),
                ('file_size_mb', models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True)),
                ('status', models.CharField(choices=[('discovered', 'Discovered'), ('queued', 'Queued'), ('processed', 'Processed'), ('failed', 'Failed'), ('rejected', 'Rejected'), ('archived', 'Archived')], db_index=True, default='discovered', max_length=12)),
                ('classification_score', models.IntegerField(default=0)),
                ('classification_reasons', models.JSONField(blank=True, default=list)),
                ('error_message', models.TextField(blank=True, default='')),
                ('sections_indexed', models.JSONField(blank=True, default=list)),
                ('chunks_count', models.IntegerField(default=0)),
                ('discovered_at', models.DateTimeField(auto_now_add=True)),
                ('queued_at', models.DateTimeField(blank=True, null=True)),
                ('processed_at', models.DateTimeField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='financial_documents', to='core.company')),
                ('document', models.OneToOneField(blank=True, help_text='The processed Document (chunks live under it)', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='financial_document', to='core.document')),
                ('processing_job', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='financial_documents', to='core.documentprocessingjob')),
            ],
            options={
                'db_table': 'financial_documents',
                'ordering': ['-period_end', '-discovered_at'],
            },
        ),
        migrations.AddIndex(
            model_name='financialdocument',
            index=models.Index(fields=['company', '-period_end'], name='findoc_company_period_idx'),
        ),
        migrations.AddIndex(
            model_name='financialdocument',
            index=models.Index(fields=['company', 'doc_kind', 'fiscal_year'], name='findoc_company_kind_year_idx'),
        ),
        migrations.AddIndex(
            model_name='financialdocument',
            index=models.Index(fields=['status', '-discovered_at'], name='findoc_status_idx'),
        ),
        migrations.CreateModel(
            name='FinancialDocumentSection',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('section_type', models.CharField(choices=[('auditor_report', "Auditor's Report / Notice of No Review"), ('balance_sheet', 'Statement of Financial Position'), ('income_statement', 'Statement of Loss / Comprehensive Loss'), ('equity_changes', 'Statement of Changes in Equity'), ('cash_flow', 'Statement of Cash Flows'), ('notes', 'Notes to the Financial Statements'), ('mda_overview', 'MD&A: Overview / Description of Business'), ('mda_highlights', 'MD&A: Highlights / Significant Events'), ('mda_exploration', 'MD&A: Exploration and Projects'), ('mda_results', 'MD&A: Results of Operations'), ('mda_liquidity', 'MD&A: Liquidity and Capital Resources'), ('mda_related_party', 'MD&A: Related Party Transactions'), ('mda_share_data', 'MD&A: Outstanding Share Data'), ('mda_risks', 'MD&A: Risk Factors'), ('mda_outlook', 'MD&A: Outlook / Subsequent Events'), ('mda_other', 'MD&A: Other'), ('front_matter', 'Cover / Table of Contents'), ('unclassified', 'Unclassified')], db_index=True, max_length=24)),
                ('heading', models.CharField(blank=True, default='', max_length=300)),
                ('first_chunk_index', models.IntegerField()),
                ('last_chunk_index', models.IntegerField()),
                ('order', models.PositiveSmallIntegerField(default=0)),
                ('financial_document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sections', to='core.financialdocument')),
            ],
            options={
                'db_table': 'financial_document_sections',
                'ordering': ['financial_document', 'order'],
            },
        ),
        migrations.AddIndex(
            model_name='financialdocumentsection',
            index=models.Index(fields=['financial_document', 'section_type'], name='finsec_doc_type_idx'),
        ),
    ]
