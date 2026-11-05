"""
Stream an export as CSV, and report what was sent when the response closes.

`CsvStream` is handed to StreamingHttpResponse. Django registers its
`close()` as a resource closer, so `on_finish` runs exactly once whether the
download completed, failed part-way, was abandoned by the client, or was
closed before the first byte (a generator that never started has no
`finally` to run, which is why this is a class and not a bare generator).
The ExportLog row and the user's concurrency lock are settled there.

Rows are joined into ~64 KB chunks: one write per row is a syscall per row.
"""

import csv
import logging
import re
import time
from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

logger = logging.getLogger(__name__)

BOM = '﻿'  # keeps Excel from mangling non-ASCII names on open
FLUSH_CHARS = 64 * 1024
# Text Excel would run as a formula (OWASP's CSV injection list: a leading
# =, +, -, @, tab or carriage return) gets a leading apostrophe, which Excel
# reads as "this is text". Numbers reach cell() as numbers, and a string that
# is just a number ("-5.20") cannot be a formula, so neither is touched.
FORMULA_START = ('=', '+', '-', '@', '\t', '\r')
PLAIN_NUMBER = re.compile(r'[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?')


class _Echo:
    def write(self, value):
        return value


def cell(value):
    """One value as the file shows it: blank for unknown, yes / blank for
    booleans, ISO dates, plain decimals (never an exponent), and text that
    could be read as a formula defused."""
    if value is None or value is False:
        return ''
    if value is True:
        return 'yes'
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime('%Y-%m-%d %H:%M')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, 'f')
    if isinstance(value, float):
        text = format(value, 'f').rstrip('0').rstrip('.')
        return text or '0'
    if isinstance(value, str) and value.startswith(FORMULA_START) and not PLAIN_NUMBER.fullmatch(value):
        return "'" + value
    return value


class CsvStream:
    def __init__(self, header, rows, on_finish, started=None):
        self.header = header
        self.rows = rows
        self.on_finish = on_finish
        self.rows_out = 0
        self.bytes_out = 0
        # None (never started), 'ok', 'abandoned' or 'error'.
        self.outcome = None
        self.error = ''
        # time.monotonic() when the request began building, so the logged
        # duration covers the queries a builder runs before the first row
        # (E1's joins are most of its time), not the streaming alone.
        self.started = started if started is not None else time.monotonic()
        self._gen = None
        self._finished = False

    def __iter__(self):
        self._gen = self._generate()
        return self._gen

    def _generate(self):
        writer = csv.writer(_Echo())
        parts = [BOM + writer.writerow(self.header)]
        pending = len(parts[0])
        try:
            for row in self.rows:
                line = writer.writerow([cell(v) for v in row])
                self.rows_out += 1
                parts.append(line)
                pending += len(line)
                if pending >= FLUSH_CHARS:
                    yield self._take(parts)
                    parts, pending = [], 0
            if parts:
                yield self._take(parts)
            self.outcome = 'ok'
        except GeneratorExit:
            self.outcome = 'abandoned'
            raise
        except Exception as exc:
            self.outcome = 'error'
            self.error = repr(exc)[:200]
            logger.exception('Export stream failed after %s rows', self.rows_out)
            raise
        finally:
            self._finish()

    def _take(self, parts):
        # Encoded here once: the byte count needs the bytes, and handing
        # Django a str would have it encode the same 64 KB again.
        chunk = ''.join(parts).encode('utf-8')
        self.bytes_out += len(chunk)
        return chunk

    @property
    def duration_ms(self):
        return int((time.monotonic() - self.started) * 1000)

    def close(self):
        if self._gen is not None:
            self._gen.close()
        self._finish()

    def _finish(self):
        if self._finished:
            return
        self._finished = True
        try:
            self.on_finish(self)
        except Exception:
            logger.exception('Export finish hook failed')
