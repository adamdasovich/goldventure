import re
"""
News Release Storage
Handles storing crawled news releases into the database
"""

import os
import django
from datetime import datetime
from typing import List, Dict
from asgiref.sync import sync_to_async

# Setup Django when imported by a bare script; a second setup() inside a
# Django process re-binds its logging (see news_scraper.run_scrape_job).
from django.apps import apps
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
if not apps.ready:
    django.setup()

from core.models import NewsRelease, Company, Project
from core.news_classification import classify_release_type, is_material_release_type
from core.project_linking import match_project
from core.jev import company_label
from core.release_type_decisions import classify_created_release
from django.db import transaction


def _title_key(title: str) -> str:
    return re.sub(r'[^a-z0-9]', '', (title or '').lower())


def same_release_other_title(company, title: str, release_date):
    """A release of `company` on `release_date` whose title is `title` with
    a label glued on, or the reverse: the same headline under a new URL.

    Scottie Resources' redesign (2026-10) moved every release from
    /news/2026/<slug>/ to /news/<id> and printed the category chip inside
    the row's link, so the crawl of 2026-10-16 stored eight twins
    ("MilestoneScottie Resources Announces...") beside the rows already on
    file. The URL check cannot see that; this does: one normalised title
    ending with the other, the shorter at least 25 characters long.
    """
    key = _title_key(title)
    if len(key) < 25:
        return None
    for other in NewsRelease.objects.filter(company=company, release_date=release_date).only('id', 'title'):
        other_key = _title_key(other.title)
        if len(other_key) < 25 or other_key == key:
            continue
        if key.endswith(other_key) or other_key.endswith(key):
            return other
    return None


def store_news_releases(company_name: str, news_releases: List[Dict], overwrite_duplicates: bool = False) -> Dict:
    """
    Store discovered news releases in the database

    Args:
        company_name: Name of the company
        news_releases: List of news release dictionaries from crawler
        overwrite_duplicates: If True, update existing news releases. If False, skip duplicates.

    Returns:
        Dictionary with statistics: created, updated, skipped
    """
    stats = {
        'created': 0,
        'updated': 0,
        'skipped': 0,
        'errors': []
    }

    # Get or create company
    try:
        company = Company.objects.get(name=company_name)
    except Company.DoesNotExist:
        stats['errors'].append(f"Company '{company_name}' not found in database")
        return stats

    # One query for the whole batch; a company's projects do not change
    # between its releases.
    company_projects = list(
        Project.objects.filter(company=company, is_active=True).values_list('id', 'name')
    )

    # As the scrape tasks do: what is out of character for this company is
    # held, not stored (core/news_guard.py).
    from core.news_guard import guard as guard_news
    passed = guard_news(company, news_releases)
    stats['skipped'] += len(news_releases) - len(passed)
    news_releases = passed

    for news_item in news_releases:
        try:
            url = news_item['url']
            title = news_item['title']
            date_str = news_item.get('date')

            # The platform is English: a French twin is not stored.
            from core.news_language import is_not_english_title
            if is_not_english_title(title):
                stats['skipped'] += 1
                continue

            # Parse date
            if date_str:
                try:
                    release_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                except ValueError:
                    # If date parsing fails, skip this news release
                    stats['errors'].append(f"Invalid date format for {title}: {date_str}")
                    stats['skipped'] += 1
                    continue
            else:
                # No date available, skip
                stats['errors'].append(f"No date available for {title}")
                stats['skipped'] += 1
                continue

            # Check if news release already exists (by URL or title+date)
            existing = NewsRelease.objects.filter(
                company=company,
                url=url
            ).first()

            if not existing:
                # Check by title and date as well
                existing = NewsRelease.objects.filter(
                    company=company,
                    title=title,
                    release_date=release_date
                ).first()
            if not existing:
                existing = same_release_other_title(company, title, release_date)

            if existing:
                if overwrite_duplicates:
                    # Update existing. A summariser verdict judged the old
                    # URL's page (core/news_bodies.set_release_url).
                    from core.news_summaries import BODY_REJECTED_MARKS
                    if url != existing.url and existing.summary_model in BODY_REJECTED_MARKS:
                        existing.summary_model = ''
                    existing.title = title
                    existing.url = url
                    existing.release_date = release_date
                    existing.save()
                    stats['updated'] += 1
                else:
                    # Skip duplicate
                    stats['skipped'] += 1
            else:
                # Link the release to the project its title names, if any.
                # Summary-only matches are picked up later by
                # `manage.py link_release_projects` once summaries exist.
                # Classified the same way as the Celery scrape paths. This
                # stored every release as 'other' / not material, and nothing
                # ever classified it later.
                release_type = classify_release_type(title, company.name)
                # company_name keeps a company-named project ("Omai Gold
                # Project" at Omai Gold Mines) off every release naming the
                # company; see project_linking rule 3.
                project_id = match_project(company_projects, title,
                                           company_name=company.name, release_type=release_type)
                release = NewsRelease.objects.create(
                    company=company,
                    project_id=project_id,
                    title=title,
                    url=url,
                    release_date=release_date,
                    release_type=release_type,
                    summary='',  # To be filled later
                    full_text='',  # To be extracted later
                    is_material=is_material_release_type(release_type),
                )
                stats['created'] += 1
                from core.tasks_news_bodies import enqueue_body_fetch
                enqueue_body_fetch(release.id)
                # Then retyped by Jev like a release the scrape tasks create,
                # so the same headline gets the same type whichever path
                # stored it. This path flags nothing, so the financing
                # answers in the same call go unused.
                classify_created_release(release, company_label(company), release_type)

        except Exception as e:
            stats['errors'].append(f"Error processing {news_item.get('title', 'Unknown')}: {str(e)}")

    return stats


def store_news_releases_bulk(company_news_map: Dict[str, List[Dict]]) -> Dict:
    """
    Store news releases for multiple companies at once

    Args:
        company_news_map: Dictionary mapping company names to lists of news releases

    Returns:
        Dictionary with statistics per company
    """
    results = {}

    for company_name, news_releases in company_news_map.items():
        results[company_name] = store_news_releases(company_name, news_releases)

    return results


def get_existing_news_releases(company_name: str, months: int = 6) -> List[Dict]:
    """
    Get existing news releases from database for a company

    Args:
        company_name: Name of the company
        months: Number of months to look back

    Returns:
        List of news release dictionaries
    """
    try:
        company = Company.objects.get(name=company_name)
    except Company.DoesNotExist:
        return []

    from datetime import timedelta
    cutoff_date = datetime.now().date() - timedelta(days=months * 30)

    news_releases = NewsRelease.objects.filter(
        company=company,
        release_date__gte=cutoff_date
    ).order_by('-release_date')

    return [
        {
            'id': nr.id,
            'title': nr.title,
            'url': nr.url,
            'date': nr.release_date.isoformat(),
            'release_type': nr.release_type,
            'is_material': nr.is_material,
            'summary': nr.summary,
        }
        for nr in news_releases
    ]
