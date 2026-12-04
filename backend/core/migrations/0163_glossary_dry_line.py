"""GlossaryTerm.dry_line, and the three terms the personality layer's glossary
lines need a base entry for (2026-12-04, the Socrates Personality Layer doc,
section 5): Fully Funded, Up To (Placement) and Strategic Investor. The other
three (Inferred Resource, Flow-Through Shares, Warrant) are on file.

`dry_line` keeps a database default: a worker still on the old code inserts
a term without naming the column. The sentence itself is written in
frontend/lib/glossaryTermExtras.ts and copied here by `import_guides`.
"""
from django.db import migrations, models

NEW_TERMS = [
    {
        "term": "Fully Funded",
        "definition": ("A statement that a company holds the cash to complete a named program or study at its "
                       "stated budget. It covers that program, at that budget, on that date."),
        "category": "finance",
        "keywords": "fully funded, funded program, treasury, budget",
    },
    {
        "term": "Up To (Placement)",
        "definition": ("The most a placement may raise. The closing amount can be lower, and an upsize can raise "
                       "the ceiling. The closing release has the number."),
        "category": "finance",
        "keywords": "up to, private placement, maximum offering, upsize, gross proceeds",
    },
    {
        "term": "Strategic Investor",
        "definition": ("A company or fund, often a producer, that takes a stake in a junior, usually with the "
                       "right to keep its percentage in later rounds."),
        "category": "finance",
        "keywords": "strategic investor, strategic investment, participation right, pro rata right",
    },
]


def seed(apps, schema_editor):
    GlossaryTerm = apps.get_model("core", "GlossaryTerm")
    for row in NEW_TERMS:
        GlossaryTerm.objects.get_or_create(
            term=row["term"],
            defaults={"definition": row["definition"], "category": row["category"],
                      "keywords": row["keywords"], "related_links": []},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0162_index_year_review"),
    ]

    operations = [
        migrations.AddField(
            model_name="glossaryterm",
            name="dry_line",
            field=models.TextField(blank=True, db_default="", default=""),
        ),
        # Left in place on a reverse: a term may have been edited since.
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
