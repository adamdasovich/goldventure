"""Serializers for insider activity (SEDI filings via TMX Money)."""

from rest_framework import serializers

from core.models import InsiderCoverageState, InsiderFetchRun, InsiderFiling


class InsiderFilingSerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source='get_category_display', read_only=True)
    is_acquisition = serializers.BooleanField(read_only=True)

    class Meta:
        model = InsiderFiling
        fields = [
            'id', 'company', 'tmx_transaction_id', 'insider_name', 'insider_number',
            'relationship', 'ownership_type', 'transaction_date', 'filing_date',
            'transaction_type', 'category', 'category_label', 'security_designation',
            'underlying_security', 'amount', 'unit_price', 'price_currency',
            'market_value', 'balance_after', 'is_amendment', 'is_acquisition',
        ]
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # A filed unit price over 1,000x the company's price is a typo (the
        # share count typed as the price: 2,000,000 @ C$2,000,000): the row
        # stays as filed, its value is not shown (2026-11-29). Marked by
        # InsiderFiling.objects.with_price_ok(); unmarked rows keep it.
        data['price_implausible'] = getattr(instance, 'price_ok', True) is False
        if data['price_implausible']:
            data['market_value'] = None
        return data


class InsiderCoverageStateSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_slug = serializers.CharField(source='company.slug', read_only=True)
    ticker_symbol = serializers.CharField(source='company.ticker_symbol', read_only=True)
    exchange = serializers.CharField(source='company.exchange', read_only=True)
    exchange_label = serializers.CharField(source='company.get_exchange_display', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = InsiderCoverageState
        fields = [
            'id', 'company', 'company_name', 'company_slug', 'ticker_symbol', 'exchange',
            'exchange_label', 'status', 'status_label', 'tmx_symbol', 'symbol_override',
            'fetch_attempts', 'consecutive_empty', 'last_fetch_at', 'next_fetch_at',
            'last_window_months', 'filings_count', 'latest_transaction_date',
            'latest_filing_date', 'last_result', 'last_error', 'notes',
        ]
        read_only_fields = [f for f in fields if f not in ('status', 'symbol_override', 'notes')]


class InsiderFetchRunSerializer(serializers.ModelSerializer):
    duration_seconds = serializers.IntegerField(read_only=True)

    class Meta:
        model = InsiderFetchRun
        fields = [
            'id', 'started_at', 'finished_at', 'duration_seconds', 'status', 'dry_run',
            'companies_selected', 'companies_fetched', 'requests_made', 'filings_new',
            'filings_updated', 'companies_covered', 'companies_no_data',
            'companies_no_symbol', 'errors', 'stats', 'error_message',
        ]
        read_only_fields = fields
