"""
Management command to automatically onboard a company by scraping its website.
Uses Crawl4AI to extract company information and populate the database.

Usage:
    python manage.py onboard_company https://www.companywebsite.com
    python manage.py onboard_company https://www.companywebsite.com --dry-run
    python manage.py onboard_company --batch companies.txt
"""

import asyncio
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from asgiref.sync import sync_to_async
from core.models import (
    Company, Project, CompanyDocument,
    ScrapingJob, FailedCompanyDiscovery, User,
    DocumentProcessingJob
)


class Command(BaseCommand):
    help = 'Automatically onboard a company by scraping its website'

    def add_arguments(self, parser):
        parser.add_argument(
            'url',
            nargs='?',
            type=str,
            help='Company website URL to scrape'
        )
        parser.add_argument(
            '--batch',
            type=str,
            help='Path to file with list of URLs (one per line)'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Scrape and show data without saving to database'
        )
        parser.add_argument(
            '--update',
            action='store_true',
            help='Update existing company if found (by ticker or name)'
        )
        parser.add_argument(
            '--sections',
            type=str,
            default='all',
            help='Sections to scrape: all, homepage, about, team, investors, projects, news, contact (comma-separated)'
        )
        parser.add_argument(
            '--user-id',
            type=int,
            help='User ID to associate with this scraping job'
        )

    def handle(self, *args, **options):
        url = options.get('url')
        batch_file = options.get('batch')
        dry_run = options.get('dry_run')

        if not url and not batch_file:
            raise CommandError('Please provide a URL or --batch file')

        if batch_file:
            urls = self._load_batch_file(batch_file)
            self.stdout.write(f"Processing {len(urls)} companies from batch file...")
            for i, url in enumerate(urls, 1):
                self.stdout.write(f"\n[{i}/{len(urls)}] Processing: {url}")
                try:
                    asyncio.run(self._process_company(url, options))
                except Exception as e:
                    self.stderr.write(self.style.ERROR(f"Failed: {str(e)}"))
        else:
            asyncio.run(self._process_company(url, options))

    def _load_batch_file(self, filepath):
        """Load URLs from a batch file."""
        urls = []
        with open(filepath, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#'):
                    urls.append(line)
        return urls

    # The command used to carry its own copies of the commodity, name-filter
    # and stage guessers. They had drifted from the view's: 'Gold Creek
    # Project' came out rare earths ('ree' matched inside "Creek"), any
    # unrecognised name came out gold, and 'mine' / 'mill' / 'pea' matched
    # inside "Mineral Creek", "Miller" and "Peak". Projects now go through
    # core.views.onboarding._save_projects like every other onboarding path.

    async def _process_company(self, url: str, options: dict):
        """Process a single company URL."""
        from mcp_servers.company_scraper import scrape_company_website

        dry_run = options.get('dry_run')
        update_existing = options.get('update')
        sections_str = options.get('sections', 'all')
        user_id = options.get('user_id')

        # Parse sections
        if sections_str == 'all':
            sections = None
        else:
            sections = [s.strip() for s in sections_str.split(',')]

        # Create scraping job record
        job = None
        if not dry_run:
            @sync_to_async
            def create_job():
                return ScrapingJob.objects.create(
                    company_name_input=url,
                    website_url=url,
                    status='running',
                    started_at=timezone.now(),
                    sections_to_process=sections or ['all'],
                    initiated_by_id=user_id
                )
            job = await create_job()

        # Initialized before the try: if the scrape itself raises (timeout,
        # DNS — the common failures), the except block's record_failure()
        # referenced a never-bound `data`, and the NameError replaced the real
        # error while FailedCompanyDiscovery was never written.
        data = {}

        try:
            self.stdout.write(f"\nScraping: {url}")
            self.stdout.write("-" * 60)

            # Run the scraper
            result = await scrape_company_website(url, sections=sections)

            data = result['data']
            errors = result['errors']

            # Display extracted data
            self._display_extracted_data(data)

            if errors:
                self.stdout.write(self.style.WARNING(f"\nWarnings/Errors: {len(errors)}"))
                for error in errors:
                    self.stdout.write(f"  - {error}")

            if dry_run:
                self.stdout.write(self.style.SUCCESS("\n[DRY RUN] No data saved to database"))
                return

            # Save to database (wrapped for async context)
            @sync_to_async
            def save_data():
                return self._save_company_data(data, url, update_existing)
            company = await save_data()

            if company:
                # Update job with success
                if job:
                    @sync_to_async
                    def update_job_success():
                        job.company = company
                        job.status = 'success'
                        job.completed_at = timezone.now()
                        job.data_extracted = data
                        job.documents_found = len(data.get('documents', []))
                        job.people_found = len(data.get('people', []))
                        job.news_found = len(data.get('news', []))
                        job.sections_completed = sections or ['all']
                        job.error_messages = errors
                        job.save()
                    await update_job_success()

                self.stdout.write(self.style.SUCCESS(
                    f"\nCompany created/updated: {company.name} (ID: {company.id})"
                ))
                self.stdout.write(f"Completeness score: {company.data_completeness_score}%")

                # The releases come from the onboarding news scrape, which
                # stores them and embeds a new company's news. The command's
                # own news list went to CompanyNews alone, retired 2026-11-26.
                if company.website:
                    @sync_to_async
                    def queue_news_and_profile():
                        from core.tasks import scrape_company_news_task, store_company_profile_in_rag_task
                        news_task = scrape_company_news_task.delay(company.id)
                        profile_task = store_company_profile_in_rag_task.delay(company.id)
                        return news_task.id, profile_task.id

                    news_task_id, profile_task_id = await queue_news_and_profile()
                    self.stdout.write(self.style.SUCCESS(
                        f"  Queued news scrape: {news_task_id}"
                    ))
                    self.stdout.write(self.style.SUCCESS(
                        f"  Queued profile RAG task: {profile_task_id}"
                    ))
            else:
                raise Exception("Failed to create company record")

        except Exception as e:
            self.stderr.write(self.style.ERROR(f"\nError: {str(e)}"))

            if job:
                @sync_to_async
                def update_job_failed():
                    job.status = 'failed'
                    job.completed_at = timezone.now()
                    job.error_messages = [str(e)]
                    job.error_traceback = str(e)
                    job.save()
                await update_job_failed()

            # Record failed discovery
            if not dry_run:
                @sync_to_async
                def record_failure():
                    FailedCompanyDiscovery.objects.update_or_create(
                        website_url=url,
                        defaults={
                            'company_name': data.get('company', {}).get('name', url),
                            'failure_reason': str(e),
                        }
                    )
                await record_failure()

            raise

    def _display_extracted_data(self, data: dict):
        """Display extracted data in a readable format."""
        company = data.get('company', {})

        self.stdout.write(self.style.SUCCESS("\nExtracted Company Data:"))
        self.stdout.write(f"  Name: {company.get('name', 'N/A')}")
        self.stdout.write(f"  Ticker: {company.get('ticker_symbol', 'N/A')} ({company.get('exchange', 'N/A')})")
        self.stdout.write(f"  Tagline: {company.get('tagline', 'N/A')[:60]}...")
        self.stdout.write(f"  Description: {company.get('description', 'N/A')[:100]}...")
        self.stdout.write(f"  Logo URL: {company.get('logo_url', 'N/A')}")

        if company.get('ir_contact_email'):
            self.stdout.write(f"  IR Email: {company.get('ir_contact_email')}")

        # Social media
        social_platforms = ['linkedin_url', 'twitter_url', 'facebook_url', 'youtube_url']
        social_found = [p for p in social_platforms if company.get(p)]
        if social_found:
            self.stdout.write(f"  Social Media: {', '.join(p.replace('_url', '') for p in social_found)}")

        # People
        people = data.get('people', [])
        self.stdout.write(f"\nPeople Found: {len(people)}")
        for person in people[:5]:
            self.stdout.write(f"  - {person.get('full_name')}: {person.get('title', 'N/A')}")
        if len(people) > 5:
            self.stdout.write(f"  ... and {len(people) - 5} more")

        # Documents
        documents = data.get('documents', [])
        self.stdout.write(f"\nDocuments Found: {len(documents)}")
        doc_types = {}
        for doc in documents:
            doc_type = doc.get('document_type', 'other')
            doc_types[doc_type] = doc_types.get(doc_type, 0) + 1
        for doc_type, count in doc_types.items():
            self.stdout.write(f"  - {doc_type}: {count}")

        # News
        news = data.get('news', [])
        self.stdout.write(f"\nNews Items Found: {len(news)}")

        # Projects
        projects = data.get('projects', [])
        self.stdout.write(f"\nProjects Found: {len(projects)}")
        for project in projects[:3]:
            self.stdout.write(f"  - {project.get('name')}")

    def _save_company_data(self, data: dict, source_url: str, update_existing: bool) -> Company:
        """Save extracted data to database models."""
        company_data = data.get('company', {})

        if not company_data.get('name'):
            raise Exception("No company name extracted - cannot create record")

        # Check for existing company
        existing_company = None
        if company_data.get('ticker_symbol'):
            existing_company = Company.objects.filter(
                ticker_symbol__iexact=company_data['ticker_symbol']
            ).first()

        if not existing_company:
            existing_company = Company.find_by_exact_name(company_data['name'])

        if existing_company and not update_existing:
            self.stdout.write(self.style.WARNING(
                f"Company already exists: {existing_company.name} (ID: {existing_company.id}). Use --update to update."
            ))
            return existing_company

        # Prepare company fields
        company_fields = {
            'name': company_data.get('name'),
            'legal_name': company_data.get('legal_name', company_data.get('name')),
            'ticker_symbol': company_data.get('ticker_symbol', ''),
            'description': company_data.get('description', '')[:2000] if company_data.get('description') else '',
            'tagline': company_data.get('tagline', ''),
            # Skip data URLs for logo (base64 encoded, too long for URLField)
            'logo_url': company_data.get('logo_url', '') if not company_data.get('logo_url', '').startswith('data:') else '',
            'website': source_url,
            'source_website_url': source_url,
            'auto_populated': True,
            'last_scraped_at': timezone.now(),
            # Contact info
            'ir_contact_email': company_data.get('ir_contact_email', ''),
            'general_email': company_data.get('general_email', ''),
            'media_email': company_data.get('media_email', ''),
            'general_phone': company_data.get('general_phone', ''),
            'street_address': company_data.get('street_address', ''),
            # Social media
            'linkedin_url': company_data.get('linkedin_url', ''),
            'twitter_url': company_data.get('twitter_url', ''),
            'facebook_url': company_data.get('facebook_url', ''),
            'youtube_url': company_data.get('youtube_url', ''),
        }

        # Map exchange to choices
        exchange_map = {
            'TSX': 'tsx',
            'TSXV': 'tsxv',
            'TSX-V': 'tsxv',
            'CSE': 'cse',
            'OTC': 'otc',
            'ASX': 'asx',
            'AIM': 'aim',
            'NYSE': 'nyse',
            'NYSE AMERICAN': 'nyse_american',
            'NYSE-AMERICAN': 'nyse_american',
            'NYSE MKT': 'nyse_american',
            'NASDAQ': 'nasdaq',
        }
        if company_data.get('exchange'):
            exchange_upper = company_data['exchange'].upper()
            company_fields['exchange'] = exchange_map.get(exchange_upper, 'other')

        # Market data
        if company_data.get('market_cap_usd'):
            company_fields['market_cap_usd'] = company_data['market_cap_usd']
        if company_data.get('shares_outstanding'):
            company_fields['shares_outstanding'] = company_data['shares_outstanding']

        # Set status based on ticker/exchange
        if company_fields.get('ticker_symbol') and company_fields.get('exchange'):
            company_fields['status'] = 'public'
        else:
            company_fields['status'] = 'private'

        # Create or update company
        if existing_company:
            for field, value in company_fields.items():
                if value:  # Only update non-empty values
                    setattr(existing_company, field, value)
            existing_company.save()
            company = existing_company
        else:
            company = Company.objects.create(**company_fields)

        # Calculate completeness score
        company.calculate_completeness_score()
        company.save()

        # Save people through the onboarding view's saver, which never writes
        # over a person the Management-tab extractor has verified, and queue
        # the extractor's read as the view does.
        from core.views.onboarding import _queue_management_read, _save_people
        _save_people(company, data.get('people', []))
        _queue_management_read(company)

        # Save documents and create processing jobs for key document types
        documents_data = data.get('documents', [])
        processing_job_types = ['ni43101', 'pea', 'presentation', 'fact_sheet']
        doc_jobs_created = 0

        for doc_data in documents_data:
            doc_source_url = doc_data.get('source_url', '')
            doc_type = doc_data.get('document_type', 'other')

            # Skip documents with URLs that are too long (max 200 chars)
            if len(doc_source_url) > 200:
                self.stdout.write(self.style.WARNING(f"  Skipping document with URL too long: {doc_source_url[:60]}..."))
                continue

            CompanyDocument.objects.update_or_create(
                company=company,
                source_url=doc_source_url,
                defaults={
                    'document_type': doc_type,
                    'title': (doc_data.get('title', 'Untitled') or 'Untitled')[:500],  # Truncate title
                    'year': doc_data.get('year'),
                    'extracted_at': timezone.now(),
                }
            )

            # Create document processing job for key document types (if PDF)
            if doc_type in processing_job_types and doc_source_url and '.pdf' in doc_source_url.lower():
                existing_job = DocumentProcessingJob.objects.filter(url=doc_source_url).first()
                if not existing_job:
                    DocumentProcessingJob.objects.create(
                        url=doc_source_url,
                        document_type=doc_type,
                        company_name=company.name,
                        status='pending',
                    )
                    doc_jobs_created += 1

        if doc_jobs_created > 0:
            self.stdout.write(self.style.SUCCESS(f"  Created {doc_jobs_created} document processing jobs"))

        # Save projects through the onboarding view's saver: scraped
        # commodity first, the shared matching rule, blank rather than
        # guessed values. See the note where the old helpers were.
        from core.views.onboarding import _save_projects
        _save_projects(company, data.get('projects', []))

        return company
