"""Query-string parsing shared by view modules."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from rest_framework.exceptions import ValidationError


def int_param(params, name, default=None, lo=None, hi=None):
    """An integer query parameter, or a 400 — never a 500 from int()."""
    raw = params.get(name)
    if raw in (None, ''):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValidationError({name: 'must be an integer'})
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def decimal_param(params, name, default=None, lo=None, hi=None):
    """A decimal query parameter, or a 400.

    2026-10-24: price and size filters went straight into ``asking_price__gte``
    and ``Decimal(str(x))``; a non-numeric value raised inside the ORM and
    returned a 500.
    """
    raw = params.get(name)
    if raw in (None, ''):
        return default
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({name: 'must be a number'})
    if not value.is_finite():
        raise ValidationError({name: 'must be a number'})
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def date_param(params, name, default=None):
    """An ISO ``YYYY-MM-DD`` query parameter as a ``date``, or a 400.

    Django's DateField lookup raises its own ValidationError for a malformed
    string, which DRF does not translate — so ``?date_from=yesterday`` was a
    500 until 2026-10-24.
    """
    raw = params.get(name)
    if raw in (None, ''):
        return default
    if isinstance(raw, date):
        return raw
    try:
        return datetime.strptime(str(raw).strip(), '%Y-%m-%d').date()
    except (TypeError, ValueError):
        raise ValidationError({name: 'must be a date (YYYY-MM-DD)'})


def int_list_param(params, name, limit=10):
    """``?name=1,2,3`` as a sorted, de-duplicated list of ints capped at
    ``limit`` entries — the normalised form that also keys the cache."""
    raw = params.get(name)
    if raw in (None, ''):
        return []
    values = set()
    for piece in str(raw).split(','):
        piece = piece.strip()
        if not piece:
            continue
        try:
            values.add(int(piece))
        except (TypeError, ValueError):
            raise ValidationError({name: 'must be a comma-separated list of integers'})
    return sorted(values)[:limit]
