"""The financing lifecycle: announce -> upsize -> close.

Every write to a Financing that the review forms make goes through here, in
one transaction, so the round, its structures, its amendment trail and the
news flag that caused the change cannot disagree with each other. The views
parse and authorise; this module decides what a valid change is.

A round keeps ONE id for its whole life. An upsize rewrites the amount in
place; a closing rewrites the terms in place and flips is_closed. The
previous "create a new closed row and soft-delete the announced one" path
lost the announced terms and orphaned the flag that pointed at the deleted
row, which is why /open-financings grew stale duplicates.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable, Optional

from django.db import transaction
from django.utils import timezone

from .models import Financing, FinancingAmendment, FinancingStructure, NewsReleaseFlag

logger = logging.getLogger(__name__)

# Structure amounts must add up to the headline amount. Press releases round
# to the dollar and the form rounds to the cent; give it a dollar.
SUM_TOLERANCE = Decimal('1.00')

STRUCTURE_KINDS = frozenset(k for k, _ in FinancingStructure.KINDS)

# Fields a caller may set on the round itself (structures are separate).
FINANCING_FIELDS = (
    'financing_type', 'is_life', 'announced_date', 'closing_date',
    'amount_raised_usd', 'use_of_proceeds', 'lead_agent',
    'press_release_url', 'notes',
    # Only meaningful for non-equity types, where there is no structure to
    # derive them from. sync_legacy_columns overwrites them otherwise.
    'price_per_share', 'shares_issued', 'has_warrants',
    'warrant_strike_price', 'warrant_expiry_date',
)


class FinancingError(ValueError):
    """A change that must not be saved. `errors` maps field -> message."""

    def __init__(self, errors):
        if isinstance(errors, str):
            errors = {'non_field_errors': errors}
        self.errors = errors
        super().__init__('; '.join(f'{k}: {v}' for k, v in errors.items()))


def _dec(value, name):
    if value in (None, ''):
        return None
    try:
        return Decimal(str(value).replace(',', ''))
    except (InvalidOperation, ValueError):
        raise FinancingError({name: 'must be a number'})


def _date(value, name):
    """Accept a date, a datetime, or 'YYYY-MM-DD'; None/'' -> None."""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        raise FinancingError({name: 'must be a date (YYYY-MM-DD)'})


DATE_FIELDS = ('announced_date', 'closing_date', 'warrant_expiry_date')
DECIMAL_FIELDS = ('amount_raised_usd', 'price_per_share', 'warrant_strike_price')


def coerce_fields(fields: dict) -> dict:
    """Normalise a raw request dict: dates to date, amounts to Decimal,
    text to str, and drop keys this module does not write."""
    out = {}
    for name in FINANCING_FIELDS:
        if name not in fields:
            continue
        value = fields[name]
        if name in DATE_FIELDS:
            value = _date(value, name)
        elif name in DECIMAL_FIELDS:
            value = _dec(value, name)
        elif name == 'shares_issued':
            value = int(str(value).replace(',', '')) if value not in (None, '') else None
        elif name in ('is_life', 'has_warrants'):
            value = bool(value) and str(value).lower() not in ('false', '0', '')
        elif value is None:
            value = ''
        out[name] = value
    return out


@dataclass
class StructureInput:
    kind: str
    amount: Decimal
    price: Optional[Decimal] = None
    securities_count: Optional[int] = None
    warrants_per_unit: Optional[Decimal] = None
    warrant_strike_price: Optional[Decimal] = None
    warrant_expiry_date: Optional[date] = None
    sort_order: int = 0

    @classmethod
    def from_dict(cls, raw: dict, index: int) -> 'StructureInput':
        kind = raw.get('kind')
        prefix = f'structures[{index}]'
        if kind not in STRUCTURE_KINDS:
            raise FinancingError({f'{prefix}.kind': f'unknown structure kind {kind!r}'})
        amount = _dec(raw.get('amount'), f'{prefix}.amount')
        if amount is None:
            raise FinancingError({f'{prefix}.amount': 'is required'})
        price = _dec(raw.get('price'), f'{prefix}.price')
        count = raw.get('securities_count')
        if count in ('', None):
            count = None
        else:
            try:
                count = int(str(count).replace(',', ''))
            except ValueError:
                raise FinancingError({f'{prefix}.securities_count': 'must be a whole number'})
        # Derive the count from amount and price when the form did not send
        # one; a priced structure with no count is an incomplete record.
        if count is None and price:
            count = int(amount / price)
        return cls(
            kind=kind,
            amount=amount,
            price=price,
            securities_count=count,
            warrants_per_unit=_dec(raw.get('warrants_per_unit'), f'{prefix}.warrants_per_unit'),
            warrant_strike_price=_dec(raw.get('warrant_strike_price'), f'{prefix}.warrant_strike_price'),
            warrant_expiry_date=_date(raw.get('warrant_expiry_date'), f'{prefix}.warrant_expiry_date'),
            sort_order=int(raw.get('sort_order') or index),
        )

    @property
    def is_units(self):
        return self.kind in FinancingStructure.UNIT_KINDS


def parse_structures(raw: Optional[Iterable[dict]]) -> list[StructureInput]:
    return [StructureInput.from_dict(r, i) for i, r in enumerate(raw or [])]


def validate(financing_type: str, structures: list[StructureInput],
             total_amount: Decimal, is_life: bool,
             announced_date=None, closing_date=None) -> None:
    """Raise FinancingError unless this combination may be saved."""
    errors = {}
    valid_types = {k for k, _ in Financing.FINANCING_TYPES}
    if financing_type not in valid_types:
        errors['financing_type'] = f'expected one of {sorted(valid_types)}'
    if total_amount is None or total_amount <= 0:
        errors['amount_raised_usd'] = 'must be greater than zero'

    is_equity = financing_type in Financing.EQUITY_TYPES
    if is_life and not is_equity:
        errors['is_life'] = 'LIFE applies to equity offerings only'

    if is_equity:
        if not structures:
            errors['structures'] = 'an equity financing needs at least one offering structure'
    elif structures:
        errors['structures'] = f'{financing_type} financings do not carry offering structures'

    seen = set()
    for i, s in enumerate(structures):
        prefix = f'structures[{i}]'
        if s.kind in seen:
            errors[f'{prefix}.kind'] = 'each structure may appear once'
        seen.add(s.kind)
        if s.amount <= 0:
            errors[f'{prefix}.amount'] = 'must be greater than zero'
        if s.price is not None and s.price <= 0:
            errors[f'{prefix}.price'] = 'must be greater than zero'
        if s.is_units:
            if not s.warrants_per_unit or s.warrants_per_unit <= 0:
                errors[f'{prefix}.warrants_per_unit'] = 'units need a warrant ratio'
            if not s.warrant_strike_price or s.warrant_strike_price <= 0:
                errors[f'{prefix}.warrant_strike_price'] = 'units need a warrant exercise price'
        else:
            if s.warrants_per_unit or s.warrant_strike_price or s.warrant_expiry_date:
                errors[f'{prefix}.warrants_per_unit'] = 'shares carry no warrant terms; choose a units structure'

    if structures and total_amount is not None:
        total = sum(s.amount for s in structures)
        if abs(total - total_amount) > SUM_TOLERANCE:
            errors['amount_raised_usd'] = (
                f'structure amounts add to {total:,.2f}, not the {total_amount:,.2f} entered'
            )

    if announced_date and closing_date and closing_date < announced_date:
        errors['closing_date'] = 'cannot be before the announced date'

    if errors:
        raise FinancingError(errors)


def _write_structures(financing: Financing, structures: list[StructureInput]) -> None:
    """Replace the round's structures with `structures` and refresh the flat columns."""
    financing.structures.all().delete()
    for i, s in enumerate(structures):
        # A priced structure always gets a count, whichever path built it.
        count = s.securities_count
        if count is None and s.price:
            count = int(s.amount / s.price)
        FinancingStructure.objects.create(
            financing=financing,
            kind=s.kind,
            amount=s.amount,
            price=s.price,
            securities_count=count,
            warrants_per_unit=s.warrants_per_unit if s.is_units else None,
            warrant_strike_price=s.warrant_strike_price if s.is_units else None,
            warrant_expiry_date=s.warrant_expiry_date if s.is_units else None,
            sort_order=s.sort_order if s.sort_order is not None else i,
        )
    financing.sync_legacy_columns(save=True)


def structures_as_inputs(financing: Financing) -> list[StructureInput]:
    """The round's stored structures as inputs, for re-validation."""
    return [
        StructureInput(
            kind=s.kind, amount=s.amount, price=s.price,
            securities_count=s.securities_count,
            warrants_per_unit=s.warrants_per_unit,
            warrant_strike_price=s.warrant_strike_price,
            warrant_expiry_date=s.warrant_expiry_date,
            sort_order=s.sort_order,
        )
        for s in financing.structures.order_by('sort_order', 'id')
    ]


def refit_structures(structures: list[StructureInput], amount: Decimal) -> list[StructureInput]:
    """Make the structures agree with a new headline amount when the caller
    sent no structures of its own (the edit modals, a PATCH of the amount).

    One structure follows the total, its count re-derived from its price.
    Several cannot be split by guessing, so the caller must send them; the
    error says so instead of the bare sum mismatch.
    """
    if len(structures) == 1:
        s = structures[0]
        s.amount = amount
        if s.price:
            s.securities_count = int(amount / s.price)
    elif len(structures) > 1:
        total = sum(s.amount for s in structures)
        if abs(total - amount) > SUM_TOLERANCE:
            raise FinancingError({
                'structures': (
                    f'this round sells {len(structures)} structures adding to {total:,.2f}; '
                    f'to change the total to {amount:,.2f} send each structure\'s new amount'
                ),
            })
    return structures


def _link_flag(flag: Optional[NewsReleaseFlag], financing: Financing, user, note: str) -> None:
    """Point the flag and the round at each other. Idempotent.

    The flag may already be reviewed (an upsize flag for a round created
    from an earlier flag, say); its status becomes reviewed_financing
    regardless, because a financing was produced from it.
    """
    if flag is None:
        return
    flag.mark_as_financing(reviewer=user, financing_record=financing, notes=note)
    if financing.source_news_flag_id is None:
        financing.source_news_flag = flag
        financing.save(update_fields=['source_news_flag'])
    date_from_linked_announcement(financing)


# The stages of a flag that can date a round's announcement: its own
# announcement, an upsize or first tranche of it, or a flag nobody has read.
# A 'final_closing' flag dated before the round's closing is the closing
# release under another date (WHY #63's dateline against its posting day),
# not an announcement.
ANNOUNCING_STAGES = frozenset({'announcement', 'upsize', 'tranche_closing', None})
# A linked flag further back than this is not taken as the announcement.
ANNOUNCEMENT_LOOKBACK_DAYS = 120


def date_from_linked_announcement(financing: Financing) -> Optional[dict]:
    """A round recorded from its closing release (the historical path of
    `close`) is dated by its closing: announced_date = closing_date and
    original_amount = amount_raised_usd. When a flag of an earlier release
    of the offering is linked to it, by `_link_flag`, the review page or the
    nightly `supersede_recorded_flags`, move announced_date back to that
    release, and the first amount to the announcement's total when the flag
    was read as the announcement and the round has no amendment. 63 rounds
    carried the closing day on 2026-12-10 (set by hand that day). Only a
    round still at that default is touched: a date anyone set stays.
    The round's own source flag (the release it was recorded from) never
    dates it. Returns the changes made, or None. Never raises (it runs
    inside a link; a database error rolls back its own savepoint only)."""
    try:
        with transaction.atomic():
            return _date_from_linked_announcement(financing)
    except Exception:  # noqa: BLE001 - a link must not fail on this
        logger.exception('date_from_linked_announcement failed for financing %s',
                         getattr(financing, 'id', None))
        return None


def _date_from_linked_announcement(financing: Optional[Financing]) -> Optional[dict]:
    if financing is None or not financing.is_closed or not financing.closing_date:
        return None
    if financing.announced_date and financing.announced_date != financing.closing_date:
        return None
    candidates = []
    for flag in (NewsReleaseFlag.objects.filter(created_financing=financing)
                 .select_related('news_release').order_by('news_release__release_date', 'id')):
        if flag.id == financing.source_news_flag_id:
            continue
        day = flag.news_release.release_date
        if not day or day >= financing.closing_date:
            continue
        if (financing.closing_date - day).days > ANNOUNCEMENT_LOOKBACK_DAYS:
            continue
        terms = flag.extracted_terms or {}
        if terms.get('stage') not in ANNOUNCING_STAGES:
            continue
        candidates.append((day, flag, terms))
    if not candidates:
        return None
    # The earliest day; on that day the announcement before an upsize
    # (Kirkland Lake announced and upsized on 2025-09-22).
    day, flag, terms = min(candidates, key=lambda c: (c[0], c[2].get('stage') != 'announcement', c[1].id))
    changes = {'announced_date': day}
    fields = ['announced_date', 'notes', 'updated_at']
    total = None
    if (terms.get('stage') == 'announcement' and (terms.get('currency') or 'CAD') == 'CAD'
            and financing.original_amount == financing.amount_raised_usd
            and not financing.amendments.exists()):
        try:
            total = Decimal(str(terms.get('total_amount'))) if terms.get('total_amount') else None
        except (InvalidOperation, ValueError):
            total = None
        if total is not None and total > 0:
            changes['original_amount'] = total
            fields.insert(1, 'original_amount')
    financing.announced_date = day
    if 'original_amount' in changes:
        financing.original_amount = total
    added = (f'Announced date set to {day.isoformat()} from flag {flag.id} (release of {day.isoformat()}), '
             'linked to the round after it was recorded from its closing'
             + (f'; first amount ${total:,.2f} from that announcement.' if 'original_amount' in changes else '.'))
    financing.notes = ((financing.notes or '').rstrip() + ' ' + added).strip()
    financing.save(update_fields=fields)
    logger.info('Financing %s announced date %s from flag %s%s', financing.id, day, flag.id,
                f', first amount {total}' if 'original_amount' in changes else '')
    return changes


def _bust_hero_cache():
    # The homepage "open financings" teaser is cached; every path here
    # changes the open set or its amounts.
    from django.core.cache import cache
    cache.delete('hero_section_data')


def refuse_future_closing(closing_date, name: str = 'closing_date') -> None:
    """A closing (final or tranche) is recorded from the release that
    reports it, so its date cannot be after today (Toronto). An
    announcement's "expected to close on or before" date is the open
    round's closing_date, never a closing. American Eagle's South32 top-up
    (#600) was recorded closed on 2026-11-16 from its announcement, dated
    the expected 2026-12-04, and sat on /closed-financings for 12 days."""
    from core.trading_calendar import today_et
    if closing_date and closing_date > today_et():
        raise FinancingError({name: (
            f'{closing_date.isoformat()} is after today: a round is recorded as closed '
            'from the release that reports the closing. If this release announces the '
            'round, record the announcement with this as its expected closing date.'
        )})


def _lock(financing: Financing) -> None:
    """Row-lock the round for the rest of the transaction and reload it, so
    the is_open check that follows reads the committed row. Two reviewers
    closing the same round at once both passed the check on their own
    stale copies and the round was closed twice (audit 2026-10-24)."""
    Financing.objects.select_for_update().get(pk=financing.pk)
    financing.refresh_from_db()


def _money(value) -> Optional[str]:
    # Two decimals whether the Decimal came from the DB or from the request.
    return None if value is None else f'{Decimal(value):.2f}'


def snapshot(financing: Financing) -> dict:
    """The announced terms, for announced-vs-closed comparison."""
    return {
        'amount': _money(financing.amount_raised_usd),
        'amount_closed_to_date': _money(financing.amount_closed_to_date),
        'announced_date': financing.announced_date.isoformat() if financing.announced_date else None,
        'closing_date': financing.closing_date.isoformat() if financing.closing_date else None,
        'is_life': financing.is_life,
        'structures': [
            {
                'kind': s.kind,
                'amount': _money(s.amount),
                'price': str(s.price) if s.price is not None else None,
                'securities_count': s.securities_count,
                'warrants_per_unit': str(s.warrants_per_unit) if s.warrants_per_unit is not None else None,
                'warrant_strike_price': str(s.warrant_strike_price) if s.warrant_strike_price is not None else None,
                'warrant_expiry_date': s.warrant_expiry_date.isoformat() if s.warrant_expiry_date else None,
            }
            for s in financing.structures.all()
        ],
    }


# ---------------------------------------------------------------------------
# announce
# ---------------------------------------------------------------------------

@transaction.atomic
def announce(company, fields: dict, structures: list[StructureInput], user,
             source_flag: Optional[NewsReleaseFlag] = None,
             status: str = 'announced') -> Financing:
    """Create a round from a first announcement (or, with status='closed',
    a historical round that was never tracked while open)."""
    fields = coerce_fields(fields)
    amount = fields.get('amount_raised_usd')
    if not fields.get('announced_date'):
        raise FinancingError({'announced_date': 'is required'})
    validate(
        fields.get('financing_type'), structures, amount,
        bool(fields.get('is_life')),
        fields.get('announced_date'), fields.get('closing_date'),
    )
    financing = Financing(
        company=company,
        status=status,
        original_amount=amount,
        source_news_flag=source_flag,
    )
    for name in FINANCING_FIELDS:
        if name in fields:
            setattr(financing, name, fields[name])
    financing.amount_raised_usd = amount
    if status == 'closed':
        financing.is_closed = True
        financing.closed_at = timezone.now()
        financing.closed_by = user
        if not financing.closing_date:
            financing.closing_date = financing.announced_date
    financing.save()
    _write_structures(financing, structures)
    _link_flag(source_flag, financing, user,
               'Financing created from news flag' if status != 'closed'
               else f'Closed financing created directly from flag (Amount: ${amount:,.2f})')
    _bust_hero_cache()
    return financing


# ---------------------------------------------------------------------------
# upsize
# ---------------------------------------------------------------------------

@transaction.atomic
def record_upsize(financing: Financing, new_amount, effective_date, user,
                  structure_amounts: Optional[dict] = None,
                  source_flag: Optional[NewsReleaseFlag] = None,
                  press_release_url: str = '', notes: str = '') -> FinancingAmendment:
    """Change ONLY the amount of an open round; every other term is kept.

    With one structure its amount follows the total. With several, the
    caller must say how the new total splits (`structure_amounts`, kind ->
    amount): the release says which paper grew, and guessing would put the
    wrong price against the wrong dollars. Securities counts are re-derived
    from each structure's unchanged price.
    """
    _lock(financing)
    if not financing.is_open:
        raise FinancingError({'financing': 'only an open financing can be upsized'})
    new_amount = _dec(new_amount, 'new_amount')
    if new_amount is None or new_amount <= 0:
        raise FinancingError({'new_amount': 'must be greater than zero'})
    previous = financing.amount_raised_usd
    if new_amount == previous:
        raise FinancingError({'new_amount': 'is the same as the current amount'})
    effective_date = _date(effective_date, 'effective_date')
    if not effective_date:
        raise FinancingError({'effective_date': 'is required'})

    structures = list(financing.structures.all())
    if len(structures) == 1:
        split = {structures[0].kind: new_amount}
    elif structures:
        split = {k: _dec(v, f'structure_amounts[{k}]') for k, v in (structure_amounts or {}).items()}
        missing = [s.kind for s in structures if s.kind not in split]
        if missing:
            raise FinancingError({
                'structure_amounts': f'this round has several structures; give the new amount for {missing}',
            })
        total = sum(split.values())
        if abs(total - new_amount) > SUM_TOLERANCE:
            raise FinancingError({
                'structure_amounts': f'structure amounts add to {total:,.2f}, not {new_amount:,.2f}',
            })
    else:
        split = {}

    for s in structures:
        s.amount = split[s.kind]
        if s.price:
            s.securities_count = int(s.amount / s.price)
        s.save(update_fields=['amount', 'securities_count', 'updated_at'])

    if financing.original_amount is None:
        financing.original_amount = previous
    financing.amount_raised_usd = new_amount
    financing.save(update_fields=['amount_raised_usd', 'original_amount', 'updated_at'])
    financing.sync_legacy_columns(save=True)

    amendment = FinancingAmendment.objects.create(
        financing=financing,
        kind='upsize' if new_amount > previous else 'downsize',
        previous_amount=previous,
        new_amount=new_amount,
        effective_date=effective_date,
        source_news_flag=source_flag,
        press_release_url=press_release_url or '',
        notes=notes or '',
        created_by=user,
    )
    _link_flag(source_flag, financing, user,
               f'{amendment.get_kind_display()} recorded on financing #{financing.id}: '
               f'${previous:,.2f} -> ${new_amount:,.2f}')
    _bust_hero_cache()
    return amendment


# ---------------------------------------------------------------------------
# tranche
# ---------------------------------------------------------------------------

@transaction.atomic
def record_tranche(financing: Financing, amount, effective_date, user,
                   tranche_number: Optional[int] = None,
                   source_flag: Optional[NewsReleaseFlag] = None,
                   press_release_url: str = '', notes: str = '') -> FinancingAmendment:
    """Record a partial closing. The round STAYS OPEN.

    A round that closes in tranches announces "first tranche of $X" and,
    weeks later, "final tranche" or "second and final closing". Only the
    final one closes the round (lifecycle.close); each earlier one is
    recorded here, adding to amount_closed_to_date and moving the status to
    'closing' so the open list can say "closed $X of $Y so far".
    """
    _lock(financing)
    if not financing.is_open:
        raise FinancingError({'financing': 'only an open financing can close a tranche'})
    amount = _dec(amount, 'amount')
    if amount is None or amount <= 0:
        raise FinancingError({'amount': 'must be greater than zero'})
    effective_date = _date(effective_date, 'effective_date')
    if not effective_date:
        raise FinancingError({'effective_date': 'is required'})
    refuse_future_closing(effective_date, 'effective_date')

    before = financing.amount_closed_to_date or Decimal('0')
    financing.amount_closed_to_date = before + amount
    financing.status = 'closing'
    if financing.original_amount is None:
        financing.original_amount = financing.amount_raised_usd
    financing.save(update_fields=['amount_closed_to_date', 'status', 'original_amount', 'updated_at'])

    label = f'Tranche {tranche_number}' if tranche_number else 'Tranche'
    amendment = FinancingAmendment.objects.create(
        financing=financing,
        kind='tranche',
        previous_amount=before,
        new_amount=financing.amount_closed_to_date,
        effective_date=effective_date,
        source_news_flag=source_flag,
        press_release_url=press_release_url or '',
        notes=(f'{label}: ${amount:,.2f}. ' + (notes or '')).strip(),
        created_by=user,
    )
    _link_flag(source_flag, financing, user,
               f'{label} of ${amount:,.2f} recorded on financing #{financing.id} '
               f'(${financing.amount_closed_to_date:,.2f} closed to date, round still open)')
    _bust_hero_cache()
    return amendment


# ---------------------------------------------------------------------------
# close
# ---------------------------------------------------------------------------

def merge_notes(existing, added) -> str:
    """The round's notes with the closing note added to them, never in their
    place.

    The closing form opens its notes box on a line of its own ("Created from
    news flag: ..."), not on the round's notes, and close() wrote that over
    them: a round announced with its terms, exchange rate and agents in the
    notes lost them when it closed (four rounds recorded by script on
    2026-12-03). The closing note stays on the 'close' amendment by itself.

    A blank closing note keeps the round's notes. A note that already holds
    the round's notes (a caller that read them and sent them back with its
    addition) is taken as it is, and one the notes already hold is not
    written twice.
    """
    existing = (existing or '').strip()
    added = (added or '').strip()
    if not added or added in existing:
        return existing
    if not existing or existing in added:
        return added
    return f'{existing}\n\n{added}'


@transaction.atomic
def close(financing: Optional[Financing], company, fields: dict,
          structures: Optional[list[StructureInput]], user,
          source_flag: Optional[NewsReleaseFlag] = None,
          supersede_ids: Iterable[int] = ()) -> tuple[Financing, Optional[FinancingAmendment], dict]:
    """Close a round.

    `financing` given: close THAT round in place. Any field in `fields` (and
    `structures`, if not None) overwrites the announced terms, because the
    closing release is the record of what was actually sold; the announced
    terms are kept on the 'close' amendment and returned as `comparison`.
    `notes` is the exception: a closing note is added to the round's notes
    (merge_notes), which hold what no column does.

    `financing` None: the round was never tracked while open; create it
    already closed (the "historical" case).

    `supersede_ids`: other open rounds of the same company that this
    closing makes redundant (a re-announcement, a second flag for the same
    round). They are soft-deleted with a 'supersede' amendment saying which
    round replaced them. Nothing is deleted that the caller did not name.
    """
    fields = coerce_fields(fields)
    closing_date = fields.get('closing_date')
    if not closing_date:
        raise FinancingError({'closing_date': 'is required'})
    refuse_future_closing(closing_date)

    comparison = {'announced': None, 'closed': None}
    amendment = None

    if financing is not None:
        _lock(financing)
        if financing.company_id != company.id:
            raise FinancingError({'closes_financing_id': 'belongs to another company'})
        if not financing.is_open:
            raise FinancingError({'closes_financing_id': 'that financing is already closed'})
        before = snapshot(financing)
        previous = financing.amount_raised_usd
        if financing.original_amount is None:
            financing.original_amount = previous

        round_notes = financing.notes
        for name in FINANCING_FIELDS:
            if name in fields:
                setattr(financing, name, fields[name])
        if 'notes' in fields:
            financing.notes = merge_notes(round_notes, fields['notes'])
        amount = fields.get('amount_raised_usd') or previous
        financing.amount_raised_usd = amount
        if financing.amount_closed_to_date is not None:
            # The final closing closes the rest: what has closed is now the
            # whole amount. Kept at the earlier tranches' sum, the data
            # export's "Closed To Date" read short on 32 closed rounds
            # (2026-12-03); the announced snapshot above keeps the sum.
            financing.amount_closed_to_date = amount

        if structures is None:
            structures = refit_structures(structures_as_inputs(financing), amount)
        validate(
            financing.financing_type, structures, amount, financing.is_life,
            financing.announced_date, financing.closing_date,
        )
        financing.status = 'closed'
        financing.is_closed = True
        financing.closed_at = timezone.now()
        financing.closed_by = user
        financing.save()
        _write_structures(financing, structures)

        amendment = FinancingAmendment.objects.create(
            financing=financing,
            kind='close',
            previous_amount=previous,
            new_amount=amount,
            effective_date=closing_date,
            source_news_flag=source_flag,
            press_release_url=fields.get('press_release_url') or financing.press_release_url or '',
            notes=fields.get('notes') or '',
            created_by=user,
        )
        comparison = {'announced': before, 'closed': snapshot(financing)}
        _link_flag(source_flag, financing, user,
                   f'Financing #{financing.id} closed from flag '
                   f'(announced ${previous:,.2f}, closed ${amount:,.2f})')
    else:
        if structures is None:
            structures = []
        fields = dict(fields)
        # coerce_fields leaves an explicit None under the key, so setdefault
        # would not fill it; a closed row with no announcement date is dated
        # by its closing.
        if not fields.get('announced_date'):
            fields['announced_date'] = closing_date
        financing = announce(company, fields, structures, user, source_flag, status='closed')
        comparison = {'announced': None, 'closed': snapshot(financing)}

    superseded = []
    for other in Financing.objects.filter(
        id__in=list(supersede_ids), company=company, is_closed=False, is_deleted=False,
    ).exclude(id=financing.id):
        FinancingAmendment.objects.create(
            financing=other,
            kind='supersede',
            previous_amount=other.amount_raised_usd,
            new_amount=None,
            effective_date=closing_date,
            source_news_flag=source_flag,
            notes=f'Superseded by financing #{financing.id}',
            created_by=user,
        )
        other.soft_delete(user)
        superseded.append(other.id)
    if superseded:
        logger.info('Financing %s superseded %s for %s', financing.id, superseded, company.name)
    comparison['superseded_ids'] = superseded

    _bust_hero_cache()
    return financing, amendment, comparison
