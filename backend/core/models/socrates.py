"""
Ask Socrates: saved conversations ("Dialogues").

Until 2026-10-10 the assistant kept nothing server-side but daily counters
(UserAIUsage): history lived in the browser tab and died with it. A Dialogue
is one conversation; a Turn is one message in it, with the structured
sources and the Socratic follow-up the answer carried, so the page can
re-render an old conversation exactly as it was, Evidence panel included.

Two flags leave the owner's control deliberately:

- ``listed_in_agora`` (owner's switch, default off since 2026-10-24; it was
  on): the question texts of a listed dialogue may appear, anonymised, in
  the "Others asked Socrates" feed on the empty page. Never the answers,
  never the user.
- ``is_public`` (the superuser only since 2026-11-22, on
  /admin/socrates-answers, and only with the owner's ``publish_consent``
  or when the publisher is the owner): the whole dialogue is published at
  /ask-socrates/q/<public_slug>, a canonical page with the sources. The
  owner's identity is not shown there either.

The rules of publishing (who may, what is refused, which turns the public
page shows, what withdrawing consent does) are in core/socrates_publishing.py.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class SocratesDialogue(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='socrates_dialogues',
    )
    company = models.ForeignKey(
        'core.Company', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='socrates_dialogues',
        help_text="Set when the conversation was scoped to one company (@company or the company page).",
    )
    title = models.CharField(max_length=200, blank=True, default='',
                             help_text="The first question, trimmed; the owner may rename it.")
    listed_in_agora = models.BooleanField(
        default=False, help_text="Questions (never answers) may appear anonymised in the Agora feed.",
    )
    # The owner's say-so (PATCH on the dialogue) before staff may publish it;
    # until 2026-10-24 staff could publish any user's private dialogue.
    publish_consent = models.BooleanField(
        default=False, help_text="The owner allows staff to publish this dialogue.",
    )
    is_public = models.BooleanField(default=False, help_text="Published at /ask-socrates/q/<slug>.")
    # '' until published; unique only among published slugs (the constraint
    # below), so the optional-string rule (blank=True, default='') holds.
    public_slug = models.SlugField(max_length=140, blank=True, default='')
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+',
    )
    # The public page's heading when the editor wants other words than the
    # first question as it was typed ("tell me about x", a typo). The owner's
    # own title, which their dialogue list shows, is left alone.
    public_title = models.CharField(
        max_length=200, blank=True, default='',
        help_text="Heading of the public page; blank uses the title.",
    )
    # The editor read it in the publishing queue (/admin/socrates-answers)
    # and passed on it: it leaves "To review" until put back.
    publish_passed_at = models.DateTimeField(
        null=True, blank=True, help_text="The editor passed on publishing it.",
    )
    # The editor's "Post on X" for a published answer (2026-12-02): the
    # post's id, so it is posted once (X bills each post with a link).
    # db_default: an old worker's INSERT between `migrate` and the reload
    # names no such column (the 0143 trap in BACKLOG.md).
    x_post_id = models.CharField(max_length=40, blank=True, default='', db_default='')
    x_posted_at = models.DateTimeField(null=True, blank=True)
    # Cross-Examine My Thesis (2026-12-05, core/socrates_thesis.py): the
    # owner's "Show my reasons if published". Off, the public page shows a
    # thesis turn's facts and not the reader's own reasons. db_default for
    # the same reason as x_post_id.
    thesis_reasons_public = models.BooleanField(
        default=False, db_default=False,
        help_text="The owner allows the public page to show the reasons of a thesis.",
    )
    # The editor's "Ask to publish" (2026-12-07, /admin/socrates-questions):
    # a request the owner of the dialogue sees in the app, on the dialogue
    # itself, the next time they open Ask Socrates. No email is sent. Allow
    # switches ``publish_consent`` on, which puts the dialogue in the
    # editor's queue; "No thanks" stamps the second field and the request is
    # not shown or made again. Nullable, so an old worker's INSERT between
    # `migrate` and the reload still lands.
    publish_requested_at = models.DateTimeField(null=True, blank=True)
    publish_request_declined_at = models.DateTimeField(null=True, blank=True)
    # "Ask this every Saturday": the dialogue's first question is asked again
    # early Saturday and the answer goes into the Saturday briefing email.
    # Counts against the owner's daily question cap like any other question.
    recurring_weekly = models.BooleanField(default=False)
    recurring_last_run_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'socrates_dialogue'
        ordering = ['-updated_at']
        indexes = [
            models.Index(fields=['user', '-updated_at']),
            models.Index(fields=['is_public', '-published_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['public_slug'],
                condition=~Q(public_slug=''),
                name='socrates_dialogue_public_slug_unique',
            ),
        ]

    def __str__(self):
        return self.title or f"Dialogue {self.pk}"


class SocratesTurn(models.Model):
    ROLE_CHOICES = [('user', 'User'), ('assistant', 'Assistant')]

    dialogue = models.ForeignKey(SocratesDialogue, on_delete=models.CASCADE, related_name='turns')
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    content = models.TextField()
    # 'cross_examine' on the user turn that pressed the button; '' otherwise.
    mode = models.CharField(max_length=20, blank=True, default='')
    # Assistant turns only: the Evidence panel rows and the follow-up chip.
    sources = models.JSONField(default=list, blank=True)
    follow_up = models.CharField(max_length=300, blank=True, default='')
    # The editor's corrected wording of a reader's question for the public
    # page (a typo in the first bubble; 2026-12-06, migration 0171). Blank:
    # the question as typed. The reader's own dialogue is never changed.
    # db_default: an old worker's INSERT between `migrate` and the reload
    # names no such column (the 0143 trap).
    public_question = models.TextField(blank=True, default='', db_default='')
    tools_called = models.JSONField(default=list, blank=True)
    # Per-answer metrics (core/socrates_quality.py): wall time of the whole
    # tool loop, tool rounds, tokens, one log entry per tool call
    # ({tool, seconds, found, error}), and whether the answer said the
    # platform has nothing.
    duration_ms = models.IntegerField(null=True, blank=True)
    rounds = models.PositiveSmallIntegerField(null=True, blank=True)
    input_tokens = models.IntegerField(null=True, blank=True)
    output_tokens = models.IntegerField(null=True, blank=True)
    tool_log = models.JSONField(default=list, blank=True)
    # Show me the receipts (claude_integration/receipts.py, 2026-12-04):
    # {'items': [...], 'uncited': n}. Each item is a marker's place in
    # `content` (a character offset) and what it points at; `uncited` is the
    # spans that hold a figure and carry no citation. Null on every turn
    # answered before it, and when receipts are switched off. Nullable so an
    # old worker's INSERT between `migrate` and the reload still lands.
    receipts = models.JSONField(null=True, blank=True)
    negative = models.BooleanField(default=False)
    # Jev's reading of an answer (core.socrates_quality.jev_answer_labels,
    # 2026-12-08): outcome (answered / partly / nothing / declined) and its
    # confidence, a view on a stock, a disputed figure. Filled after the
    # turn is saved; when it answers, `negative` follows its outcome.
    jev_labels = models.JSONField(null=True, blank=True)
    # The reader left before the stream finished: content is what was
    # streamed, not the whole answer (2026-10-24; such turns were dropped).
    partial = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'socrates_turn'
        ordering = ['id']
        indexes = [models.Index(fields=['dialogue', 'id'])]

    def __str__(self):
        return f"{self.role}: {self.content[:60]}"


class SocratesSpend(models.Model):
    """
    What one Socrates answer cost (2026-11-07), from the API's own usage
    figures summed over every request of the answer: uncached input, cache
    writes (5-minute and 1-hour), cache reads, output, and the server-side
    web searches and fetches. Written by OptimizedClaudeClient for every
    answer, saved dialogue or not, finished or not (a reader who leaves
    mid-stream has still been billed). Priced in core/socrates_costs.py.

    ``web_level`` is what the cost governor allowed for this answer (full,
    reduced, off); ``web_used`` is whether a web tool actually ran. The
    web budget counts the whole cost of the answers with ``web_used``.
    """
    OUTCOME_CHOICES = [('ok', 'Answered'), ('error', 'Failed'), ('closed', 'Reader left')]
    WEB_LEVEL_CHOICES = [('full', 'Full'), ('reduced', 'Reduced'), ('off', 'Off')]

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                             on_delete=models.SET_NULL, related_name='+')
    tier = models.CharField(max_length=20, blank=True, default='')
    # 'chat' (a reader's question), 'recurring' (the Saturday re-ask) or
    # 'preset_check' (the owner's test of the site's chips, which the web
    # budget does not count: core/socrates_costs.PRESET_SOURCE).
    source = models.CharField(max_length=20, blank=True, default='chat')
    company_id = models.IntegerField(null=True, blank=True)
    question = models.CharField(max_length=300, blank=True, default='')
    model = models.CharField(max_length=60, blank=True, default='')
    outcome = models.CharField(max_length=10, choices=OUTCOME_CHOICES, default='ok')
    calls = models.PositiveSmallIntegerField(default=0)
    uncached_input_tokens = models.PositiveIntegerField(default=0)
    cache_write_5m_tokens = models.PositiveIntegerField(default=0)
    cache_write_1h_tokens = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    web_searches = models.PositiveSmallIntegerField(default=0)
    web_fetches = models.PositiveSmallIntegerField(default=0)
    web_level = models.CharField(max_length=10, choices=WEB_LEVEL_CHOICES, default='off')
    web_used = models.BooleanField(default=False)
    token_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    search_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    # False when the model is not in the price table: cost_usd is then 0.
    priced = models.BooleanField(default=True)
    duration_ms = models.IntegerField(null=True, blank=True)
    tools_called = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = 'socrates_spend'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['web_used', 'created_at'])]

    def __str__(self):
        return f"${self.cost_usd} {self.created_at:%Y-%m-%d %H:%M} {self.question[:40]}"


class SocratesCostSettings(models.Model):
    """
    The owner's controls over Socrates' web tools (2026-11-07), one row
    (pk=1), edited on /admin/socrates-costs and read on every question, so a
    change applies to the next answer with no .env edit or reload.
    SOCRATES_WEB_TOOLS in .env stays the master switch above it.

    Budgets are in USD and cover the answers that used the web. From
    ``step_down_pct`` of either budget, answers get ``reduced_searches`` /
    ``reduced_fetches``; at 100% the web tools are off until the Toronto day
    (or month) turns over. Each crossing mails the superusers once.
    """
    ACCESS_CHOICES = [
        ('off', 'Off'),
        ('staff', 'Staff only'),
        ('paid', 'Paying subscribers and staff'),
        ('everyone', 'Everyone signed in'),
    ]

    web_access = models.CharField(max_length=10, choices=ACCESS_CHOICES, default='everyone')
    max_searches = models.PositiveSmallIntegerField(default=3)
    max_fetches = models.PositiveSmallIntegerField(default=3)
    reduced_searches = models.PositiveSmallIntegerField(default=1)
    reduced_fetches = models.PositiveSmallIntegerField(default=1)
    daily_budget_usd = models.DecimalField(max_digits=8, decimal_places=2, default=3)
    monthly_budget_usd = models.DecimalField(max_digits=8, decimal_places=2, default=40)
    step_down_pct = models.PositiveSmallIntegerField(default=80)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')

    class Meta:
        db_table = 'socrates_cost_settings'
        verbose_name = 'Socrates cost settings'
        verbose_name_plural = 'Socrates cost settings'

    @classmethod
    def load(cls) -> 'SocratesCostSettings':
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f"web {self.web_access}, ${self.daily_budget_usd}/day, ${self.monthly_budget_usd}/month"


class SocratesReminder(models.Model):
    """
    One email a reader asked for at the day's cap: "Email me when I can ask
    again" (core/socrates_cap.py, 2026-11-27). ``due_date`` is the Toronto
    day their questions are back; the note goes out that morning, once, and
    carries ``question``: the one they could not ask (typed and refused, or
    the follow-up Socrates proposed under the last answer), as a link that
    types it into the box of ``dialogue`` and never sends it.

    One row per reader and day: asking again the same day replaces the
    question. ``outcome`` is '' until the morning run has looked at the row,
    then 'sent', 'back' (the reader had already asked that day, so nothing
    was mailed), 'expired' (the run found it two or more days late) or
    'failed'.
    """
    OUTCOME_CHOICES = [('sent', 'Sent'), ('back', 'Reader was already back'),
                       ('expired', 'Found too late'), ('failed', 'Send failed')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='socrates_reminders')
    due_date = models.DateField(db_index=True)
    question = models.CharField(max_length=500, blank=True, default='')
    dialogue = models.ForeignKey(SocratesDialogue, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name='+')
    company = models.ForeignKey('core.Company', null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=10, blank=True, default='', choices=OUTCOME_CHOICES)

    class Meta:
        db_table = 'socrates_reminders'
        constraints = [
            models.UniqueConstraint(fields=['user', 'due_date'], name='socrates_reminder_one_a_day'),
        ]

    def __str__(self):
        return f"reminder for user {self.user_id} on {self.due_date} ({self.outcome or 'pending'})"
