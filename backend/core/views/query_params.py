"""Query-string parsing shared by view modules."""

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
