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
- ``is_public`` (staff only, and only with the owner's ``publish_consent``
  or when the publisher is the owner): the whole dialogue is published at
  /ask-socrates/q/<public_slug>, a canonical page with the sources. The
  owner's identity is not shown there either.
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
    negative = models.BooleanField(default=False)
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
