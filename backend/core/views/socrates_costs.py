"""
Admin: what Socrates costs, and the controls on its web tools (2026-11-07).

GET  /api/admin/socrates-costs/            the numbers (core/socrates_costs.cost_summary),
                                           the controls, and Anthropic's own bill
                                           (core/anthropic_usage.reconcile; ?refresh=1
                                           skips its hour-long cache)
PATCH /api/admin/socrates-costs/settings/  change the controls; the next question uses them
"""

from decimal import Decimal, InvalidOperation

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.permissions import IsSuperUser

USES_RANGE = (0, 5)
DAILY_RANGE = (Decimal('0.10'), Decimal('100'))
MONTHLY_RANGE = (Decimal('1'), Decimal('1000'))
STEP_RANGE = (50, 99)


class SocratesCostsViewSet(viewsets.ViewSet):
    permission_classes = [IsSuperUser]

    def list(self, request):
        from core.anthropic_usage import reconcile
        from core.models import SocratesCostSettings
        from core.socrates_costs import cost_summary, settings_dict

        data = {'summary': cost_summary(), 'settings': settings_dict(SocratesCostSettings.load())}
        refresh = request.query_params.get('refresh') in ('1', 'true')
        try:
            data['anthropic'] = reconcile(refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            data['anthropic'] = {'available': False, 'error': f'{exc.__class__.__name__}'}
        return Response(data)

    @action(detail=False, methods=['patch'], url_path='settings')
    def update_settings(self, request):
        from core.models import SocratesCostSettings
        from core.socrates_costs import cost_summary, settings_dict

        cfg = SocratesCostSettings.load()
        body = request.data or {}
        errors = {}
        changes = {}

        if 'web_access' in body:
            valid = {v for v, _ in SocratesCostSettings.ACCESS_CHOICES}
            if body['web_access'] not in valid:
                errors['web_access'] = f"One of {', '.join(sorted(valid))}."
            else:
                changes['web_access'] = body['web_access']

        for field in ('max_searches', 'max_fetches', 'reduced_searches', 'reduced_fetches'):
            if field in body:
                try:
                    value = int(body[field])
                except (TypeError, ValueError):
                    errors[field] = 'A whole number.'
                    continue
                if not USES_RANGE[0] <= value <= USES_RANGE[1]:
                    errors[field] = f'Between {USES_RANGE[0]} and {USES_RANGE[1]}.'
                else:
                    changes[field] = value

        for field, (lo, hi) in (('daily_budget_usd', DAILY_RANGE), ('monthly_budget_usd', MONTHLY_RANGE)):
            if field in body:
                try:
                    value = Decimal(str(body[field])).quantize(Decimal('0.01'))
                except (InvalidOperation, ValueError, TypeError):
                    errors[field] = 'An amount in dollars.'
                    continue
                if not lo <= value <= hi:
                    errors[field] = f'Between ${lo} and ${hi}.'
                else:
                    changes[field] = value

        if 'step_down_pct' in body:
            try:
                value = int(body['step_down_pct'])
            except (TypeError, ValueError):
                errors['step_down_pct'] = 'A whole number.'
            else:
                if not STEP_RANGE[0] <= value <= STEP_RANGE[1]:
                    errors['step_down_pct'] = f'Between {STEP_RANGE[0]} and {STEP_RANGE[1]}.'
                else:
                    changes['step_down_pct'] = value

        merged = {f: changes.get(f, getattr(cfg, f)) for f in (
            'max_searches', 'max_fetches', 'reduced_searches', 'reduced_fetches',
            'daily_budget_usd', 'monthly_budget_usd')}
        if not errors:
            if merged['reduced_searches'] > merged['max_searches']:
                errors['reduced_searches'] = 'No more than the normal number of searches.'
            if merged['reduced_fetches'] > merged['max_fetches']:
                errors['reduced_fetches'] = 'No more than the normal number of fetches.'
            if merged['daily_budget_usd'] > merged['monthly_budget_usd']:
                errors['daily_budget_usd'] = 'No more than the monthly budget.'
        if errors:
            return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)

        for field, value in changes.items():
            setattr(cfg, field, value)
        cfg.updated_by = request.user
        cfg.save()
        return Response({'settings': settings_dict(cfg), 'summary': cost_summary()})
