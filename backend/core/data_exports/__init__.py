"""
Subscriber CSV exports (docs/DATA_EXPORTS.md).

    catalog.py  the ten exports: filters, columns, row builders
    filters.py  the filter declarations and the query-string parser
    limits.py   the gate (suspension, burst, daily / monthly / full-text
                maximums, one at a time), ExportLog rows, abuse alerts
    stream.py   the streaming CSV writer that settles the log row on close

Views: core/views/exports.py.
"""
