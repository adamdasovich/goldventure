"""
Write the service directory's categories and seed firms (core/service_catalog.py).

    python manage.py seed_service_directory            # dry run: what would change
    python manage.py seed_service_directory --apply

Idempotent: a category is matched by slug, a firm by name, an alias by
(firm, alias). Nothing is deleted and no firm's own edits are overwritten;
seed firms get no website (see service_catalog's docstring).
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models.services import ServiceCategory, ServiceProvider, ServiceProviderAlias
from core.service_catalog import CATEGORY_TREE, SEED_FIRMS


class Command(BaseCommand):
    help = 'Seed the service directory categories and the most-named firms'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write (default: dry run)')

    def handle(self, *args, **opts):
        apply = opts['apply']
        stats = {'categories_new': 0, 'firms_new': 0, 'aliases_new': 0, 'links_new': 0}
        with transaction.atomic():
            order = 0
            for slug, name, kind, children in CATEGORY_TREE:
                order += 10
                top = self._category(slug, name, kind, None, order, apply, stats)
                for n, (child_slug, child_name) in enumerate(children, 1):
                    self._category(child_slug, child_name, kind, top, order + n, apply, stats)

            for name, kind, cats, aliases in SEED_FIRMS:
                firm = ServiceProvider.objects.filter(name=name, is_deleted=False).first()
                if firm is None:
                    stats['firms_new'] += 1
                    self.stdout.write(f'  + firm {name} ({kind})')
                    if not apply:
                        stats['aliases_new'] += len(aliases)
                        stats['links_new'] += len(cats)
                        continue
                    firm = ServiceProvider.objects.create(name=name, kind=kind, source='seed', status='unclaimed')
                if apply:
                    have = set(firm.categories.values_list('slug', flat=True))
                    add = [c for c in ServiceCategory.objects.filter(slug__in=cats) if c.slug not in have]
                    if add:
                        firm.categories.add(*add)
                        stats['links_new'] += len(add)
                for alias, cs in aliases:
                    if not apply:
                        if not ServiceProviderAlias.objects.filter(provider=firm, alias=alias).exists():
                            stats['aliases_new'] += 1
                        continue
                    _, made = ServiceProviderAlias.objects.get_or_create(provider=firm, alias=alias,
                                                                         defaults={'case_sensitive': cs})
                    stats['aliases_new'] += int(made)
            if not apply:
                transaction.set_rollback(True)
        verb = 'Wrote' if apply else 'Would write'
        self.stdout.write(self.style.SUCCESS(
            f"{verb}: {stats['categories_new']} categories, {stats['firms_new']} firms, "
            f"{stats['aliases_new']} aliases, {stats['links_new']} category links"))
        if not apply:
            self.stdout.write('Dry run. Re-run with --apply to write.')

    def _category(self, slug, name, kind, parent, order, apply, stats):
        cat = ServiceCategory.objects.filter(slug=slug).first()
        if cat is None:
            stats['categories_new'] += 1
            if not apply:
                return None
            return ServiceCategory.objects.create(slug=slug, name=name, kind=kind, parent=parent, sort_order=order)
        if apply and (cat.name != name or cat.parent_id != (parent.id if parent else None) or cat.kind != kind):
            cat.name, cat.parent, cat.kind, cat.sort_order = name, parent, kind, order
            cat.save()
        return cat
