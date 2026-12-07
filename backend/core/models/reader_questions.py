"""
What readers ask Socrates, kept so the owner can act on it (2026-12-07).

Measured that day on the 118 reader questions on file: 29 company names a
tool could not resolve since October (13 companies not on file, three that
were on file under another spelling or a ticker with ".TO"), nobody told;
20 questions that were only a company name or ticker; one reader's dialogue
of 90 offered for publication.

Three groups of rows:

- Company requests (core/company_requests.py): a name a Socrates tool could
  not resolve. ``CompanyRequest`` is what the owner acts on (onboard it, say
  it is a company on file under another spelling, or decline it);
  ``CompanyRequestSpelling`` holds every spelling asked, one key each, and is
  what the look-up reads once the owner has said which company it is;
  ``CompanyLookupMiss`` is each failed look-up; ``CompanyRequestWatcher`` is a
  reader who asked to be told when the company is added.
- Reader needs (core/reader_needs.py): ``ReaderCase`` is one reader question
  with what the reader wanted and whether they got it; ``ReaderNeed`` is a
  kind of want that persists across weeks; ``ReaderProposal`` is one change
  proposed for a need in one week; ``ReaderNeedsRun`` is what a run cost.

Nothing here is shown to readers except their own watcher row.
"""

from django.conf import settings
from django.db import models


class CompanyRequest(models.Model):
    STATUS_CHOICES = [
        ('new', 'New'),
        ('onboarded', 'Onboarded'),
        ('alias', 'A company on file under another spelling'),
        ('declined', 'Not for us'),
    ]

    # The spelling first asked, for display; the keys are on the spellings.
    label = models.CharField(max_length=200)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='new', db_index=True)
    # Set once the request is settled as a company on file ('onboarded',
    # 'alias'): rag_utils.resolve_company then answers every spelling with it.
    company = models.ForeignKey('core.Company', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='+')
    # A hint for the owner, never applied by itself: the closest name on
    # file. Measured 2026-12-07: "Lucas Mining" is Luca Mining, but the
    # closest name to "Aris Mining" is Karus Mining and to "Aguia Resources"
    # Aurania Resources.
    hint_company = models.ForeignKey('core.Company', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    hint_kind = models.CharField(max_length=20, blank=True, default='')
    first_asked_at = models.DateTimeField()
    last_asked_at = models.DateTimeField(db_index=True)
    # The one mail about a new name; repeats raise the count and mail nothing.
    notified_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')
    note = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'company_requests'
        ordering = ['-last_asked_at']

    def __str__(self):
        return f"{self.label} ({self.status})"


class CompanyRequestSpelling(models.Model):
    request = models.ForeignKey(CompanyRequest, on_delete=models.CASCADE, related_name='spellings')
    # company_requests.name_key(label): one request per key.
    key = models.CharField(max_length=160, unique=True)
    label = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'company_request_spellings'

    def __str__(self):
        return self.label


class CompanyLookupMiss(models.Model):
    request = models.ForeignKey(CompanyRequest, on_delete=models.CASCADE, related_name='events')
    asked_as = models.CharField(max_length=200)
    tool = models.CharField(max_length=60, blank=True, default='')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                             on_delete=models.SET_NULL, related_name='+')
    # A superuser's or staff member's own question: recorded, not counted as
    # a reader and never mailed.
    by_staff = models.BooleanField(default=False)
    question = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'company_lookup_misses'
        ordering = ['-created_at']


class CompanyRequestWatcher(models.Model):
    """A reader's "Email me when {company} is added": asked for under the
    answer that could not find it, one note when the request is settled as a
    company on file, with their question as a link that types it in."""
    OUTCOME_CHOICES = [('sent', 'Sent'), ('failed', 'Send failed'), ('skipped', 'Not sent')]

    request = models.ForeignKey(CompanyRequest, on_delete=models.CASCADE, related_name='watchers')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='company_request_watches')
    question = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=10, blank=True, default='', choices=OUTCOME_CHOICES)

    class Meta:
        db_table = 'company_request_watchers'
        constraints = [
            models.UniqueConstraint(fields=['request', 'user'], name='company_request_one_watch_a_reader'),
        ]


class ReaderNeed(models.Model):
    KIND_CHOICES = [
        ('coverage', 'A company or document not on file'),
        ('data', 'Data the platform does not collect'),
        ('tool', 'No tool answers it in one call'),
        ('screen', 'A screen the screener cannot run'),
        ('answer', 'The answer fell short'),
        ('navigation', 'A page has it and the reader did not find it'),
        ('content', 'An explanation or guide'),
        ('scope', 'Outside what the platform covers'),
        ('other', 'Other'),
    ]
    STATUS_CHOICES = [('open', 'Open'), ('declined', 'Declined')]

    phrase = models.CharField(max_length=200)
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default='other')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='open', db_index=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    # Distinct readers with an unserved question when it was declined: it is
    # proposed again only once that number has doubled.
    declined_readers = models.PositiveIntegerField(default=0)
    # First seen on a done line of BACKLOG.md carrying "need:<id>": from then
    # on its questions are counted as "since shipped".
    shipped_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'reader_needs'
        ordering = ['-updated_at']

    def __str__(self):
        return self.phrase

    @property
    def tag(self) -> str:
        return f'need:{self.pk}'


class ReaderCase(models.Model):
    SERVED_CHOICES = [('yes', 'Got it'), ('partly', 'Partly'), ('no', 'Did not get it')]

    # The reader's question (a SocratesTurn with role 'user').
    turn = models.OneToOneField('core.SocratesTurn', on_delete=models.CASCADE, related_name='reader_case')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    asked_at = models.DateTimeField(db_index=True)
    # 'typed', 'chip' or 'next' (reader_questions.origin_of): a chip is the
    # site's suggestion, so it counts for less than a typed question.
    origin = models.CharField(max_length=8, blank=True, default='typed')
    # What the stored turn says by itself (reader_questions.facts_of).
    facts = models.JSONField(default=dict, blank=True)
    # The model's reading (reader_needs.label_case): what the reader wanted
    # in a neutral phrase with nothing personal in it, and whether they got it.
    want = models.CharField(max_length=200, blank=True, default='')
    intent = models.CharField(max_length=20, blank=True, default='')
    served = models.CharField(max_length=8, choices=SERVED_CHOICES, blank=True, default='')
    reason = models.CharField(max_length=24, blank=True, default='')
    disputes_data = models.BooleanField(default=False)
    language = models.CharField(max_length=8, blank=True, default='')
    need = models.ForeignKey(ReaderNeed, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='cases')
    model = models.CharField(max_length=60, blank=True, default='')
    version = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'reader_cases'
        ordering = ['-asked_at']
        indexes = [models.Index(fields=['need', 'asked_at'])]


class ReaderProposal(models.Model):
    EFFORT_CHOICES = [('S', 'Small'), ('M', 'Medium'), ('L', 'Large')]

    # The Monday (Toronto) of the week it was proposed in.
    week = models.DateField(db_index=True)
    need = models.ForeignKey(ReaderNeed, on_delete=models.CASCADE, related_name='proposals')
    title = models.CharField(max_length=160)
    what_exists = models.TextField(blank=True, default='')
    smallest_change = models.TextField(blank=True, default='')
    effort = models.CharField(max_length=1, choices=EFFORT_CHOICES, default='M')
    # Counted by code from the cases the model cited, never by the model.
    case_ids = models.JSONField(default=list, blank=True)
    questions = models.PositiveIntegerField(default=0)
    readers = models.PositiveIntegerField(default=0)
    backlog_line = models.TextField(blank=True, default='')
    on_backlog = models.CharField(max_length=300, blank=True, default='',
                                  help_text="A line of BACKLOG.md that already covers it, as the model read it.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'reader_proposals'
        ordering = ['-week', '-readers']
        constraints = [
            models.UniqueConstraint(fields=['week', 'need'], name='reader_proposal_one_a_need_a_week'),
        ]


class ReaderNeedsRun(models.Model):
    KIND_CHOICES = [('cases', 'Cases'), ('weekly', 'Weekly proposals'), ('import', 'Trial import')]

    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    started_at = models.DateTimeField(auto_now_add=True)
    cases = models.PositiveIntegerField(default=0)
    calls = models.PositiveIntegerField(default=0)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=8, decimal_places=4, default=0)
    model = models.CharField(max_length=60, blank=True, default='')
    note = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        db_table = 'reader_needs_runs'
        ordering = ['-started_at']
