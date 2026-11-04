"""
The filters an export declares, and the parser that turns a query string into
validated values.

The catalog endpoint sends the same declarations to the page, which renders
its form from them, so the form and the parameters the server accepts cannot
drift apart. Absent parameters take the declared default; `filtered` says
whether anything narrows the export below its defaults (the whole-database
alert counts unfiltered pulls). A cleared filter ("*": every value, no date
limit) widens it, so it does not count.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

MAX_COMPANIES = 200
MAX_TEXT = 100
# A number filter is a money amount, a market cap or an id: past a
# quadrillion or six decimals it can only be noise, and 1e999999 overflowed
# Postgres numeric inside the ORM, mid-stream.
MAX_NUMBER = Decimal('1e15')
MIN_EXPONENT = -6

TRUE = ('1', 'true', 'yes', 'on')
FALSE = ('0', 'false', 'no', 'off')


class FilterError(ValueError):
    """A parameter the export cannot take; the message is shown to the user."""


@dataclass(frozen=True)
class Filter:
    name: str
    label: str
    # multi | choice | bool | date | number | companies | text
    kind: str
    options: tuple = ()
    # A value, or a callable for one computed per request (a date window).
    default: object = None
    help: str = ''
    # False for choices that reshape the file rather than narrow it (the row
    # granularity, a weekly roll-up, full text): changing one does not make
    # the export "filtered" for the whole-database alert or the filename.
    narrows: bool = True
    # The export has no meaning without it (the financing of a staff export).
    required: bool = False

    def default_value(self):
        value = self.default() if callable(self.default) else self.default
        return tuple(value) if isinstance(value, list) else value

    def as_json(self):
        out = {'name': self.name, 'label': self.label, 'kind': self.kind,
               'default': to_json_value(self.default_value()), 'help': self.help}
        if self.options:
            out['options'] = [{'value': v, 'label': lbl} for v, lbl in self.options]
        return out

    def parse(self, raw):
        allowed = {v for v, _ in self.options}
        if self.kind == 'multi':
            # '*' is "every value": how the page clears a filter whose
            # default is not empty (insider categories default to open market).
            if raw.strip() == '*':
                return None
            parts = sorted({p.strip() for p in raw.split(',') if p.strip()})
            bad = [p for p in parts if p not in allowed]
            if bad:
                raise FilterError(f'{self.label}: unknown value {bad[0]!r}')
            return tuple(parts) or None
        if self.kind == 'choice':
            if raw not in allowed:
                raise FilterError(f'{self.label}: unknown value {raw!r}')
            return raw
        if self.kind == 'bool':
            low = raw.strip().lower()
            if low in TRUE:
                return True
            if low in FALSE:
                return False
            raise FilterError(f'{self.label}: expected yes or no')
        if self.kind == 'date':
            if raw.strip() == '*':  # a cleared date whose default is a window: no limit
                return None
            try:
                return date.fromisoformat(raw.strip())
            except ValueError:
                raise FilterError(f'{self.label}: expected a date as YYYY-MM-DD')
        if self.kind == 'number':
            try:
                value = Decimal(raw.strip())
            except InvalidOperation:
                raise FilterError(f'{self.label}: expected a number')
            if not value.is_finite():
                raise FilterError(f'{self.label}: expected a number')
            if abs(value) >= MAX_NUMBER or value.as_tuple().exponent < MIN_EXPONENT:
                raise FilterError(f'{self.label}: out of range')
            return value
        if self.kind == 'companies':
            try:
                ids = sorted({int(p) for p in raw.split(',') if p.strip()})
            except ValueError:
                raise FilterError(f'{self.label}: expected company ids')
            if len(ids) > MAX_COMPANIES:
                raise FilterError(f'{self.label}: at most {MAX_COMPANIES} companies')
            return tuple(ids) or None
        if self.kind == 'text':
            return raw.strip()[:MAX_TEXT] or None
        raise FilterError(f'{self.label}: unsupported filter')


def parse(filters, query):
    """(values, filtered) for every declared filter."""
    values, filtered = {}, False
    for f in filters:
        raw = query.get(f.name)
        if f.required and (raw is None or raw == ''):
            raise FilterError(f'{f.label}: required')
        default = f.default_value()
        value = default if raw is None or raw == '' else f.parse(raw)
        values[f.name] = value
        if f.narrows and value != default and value is not None:
            filtered = True
    return values, filtered


def to_json_value(value):
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, tuple):
        return list(value)
    return value


def to_json(values):
    """Values as stored on ExportLog.filters and sent back in the history."""
    return {k: to_json_value(v) for k, v in values.items() if v is not None}
