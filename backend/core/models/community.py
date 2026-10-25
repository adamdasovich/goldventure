from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from .users import User, Company




# ============================================================================
# ANALYTICS & REPORTING
# ============================================================================




# ============================================================================
# ANALYTICS & REPORTING
# ============================================================================

class CompanyMetrics(models.Model):
    """Quarterly/Annual metrics snapshot"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='metrics')
    period_end_date = models.DateField()

    # Financial
    cash_usd = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    working_capital_usd = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    burn_rate_monthly_usd = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    runway_months = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)

    # Operations
    meters_drilled_period = models.IntegerField(null=True, blank=True)

    # Valuation metrics
    ev_per_resource_oz = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'company_metrics'
        ordering = ['-period_end_date']
        unique_together = ['company', 'period_end_date']


# ============================================================================
# WATCHLISTS & ALERTS
# ============================================================================




# ============================================================================
# WATCHLISTS & ALERTS
# ============================================================================

class Watchlist(models.Model):
    """User watchlists for tracking companies"""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='watchlists')
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    companies = models.ManyToManyField(Company, related_name='in_watchlists')

    is_default = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'watchlists'
        ordering = ['name']




class Alert(models.Model):
    """Price alerts, news alerts, etc."""
    ALERT_TYPES = [
        ('price_above', 'Price Above'),
        ('price_below', 'Price Below'),
        ('volume_spike', 'Volume Spike'),
        ('news_release', 'News Release'),
        ('financing', 'New Financing'),
        ('resource_update', 'Resource Update'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='alerts')
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='alerts')

    alert_type = models.CharField(max_length=30, choices=ALERT_TYPES)
    threshold_value = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)

    is_active = models.BooleanField(default=True)
    last_triggered = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'alerts'




# ============================================================================
# REAL-TIME FORUM MODELS
# ============================================================================

class ForumDiscussion(models.Model):
    """Discussion thread for a company"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='forum_discussions')
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='created_discussions')

    # Status
    is_active = models.BooleanField(default=True)
    is_archived = models.BooleanField(default=False)
    is_pinned = models.BooleanField(default=False)

    # Stats
    message_count = models.IntegerField(default=0)
    participant_count = models.IntegerField(default=0)
    view_count = models.IntegerField(default=0)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_message_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'forum_discussions'
        ordering = ['-is_pinned', '-updated_at']
        indexes = [
            models.Index(fields=['company', 'is_active', '-updated_at']),
            models.Index(fields=['company', 'is_archived']),
            models.Index(fields=['-is_pinned', '-updated_at']),
        ]

    def __str__(self):
        return f"{self.company.name}: {self.title}"




class ForumMessage(models.Model):
    """Individual message in a discussion"""
    discussion = models.ForeignKey(ForumDiscussion, on_delete=models.CASCADE, related_name='messages')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='forum_messages')
    content = models.TextField()

    # Threading support
    reply_to = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='replies')

    # Edit tracking
    is_edited = models.BooleanField(default=False)
    edited_at = models.DateTimeField(null=True, blank=True)

    # Soft delete
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='deleted_messages')

    # Moderation
    is_pinned = models.BooleanField(default=False)
    is_highlighted = models.BooleanField(default=False)
    is_flagged = models.BooleanField(default=False)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'forum_messages'
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['discussion', 'created_at']),
            models.Index(fields=['discussion', 'is_pinned', '-created_at']),
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['discussion', 'is_deleted', 'created_at']),
        ]

    def __str__(self):
        content_preview = self.content[:50] + '...' if len(self.content) > 50 else self.content
        return f"{self.user.username}: {content_preview}"




class GuestSpeakerSession(models.Model):
    """Scheduled Q&A session with guest speakers"""
    SESSION_STATUS = [
        ('scheduled', 'Scheduled'),
        ('live', 'Live Now'),
        ('ended', 'Ended'),
        ('cancelled', 'Cancelled'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='guest_sessions')
    discussion = models.ForeignKey(ForumDiscussion, on_delete=models.CASCADE, related_name='guest_sessions')
    title = models.CharField(max_length=255)
    description = models.TextField()

    # Scheduling
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    actual_start = models.DateTimeField(null=True, blank=True)
    actual_end = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=SESSION_STATUS, default='scheduled')

    # Settings
    is_moderated = models.BooleanField(default=True)
    allow_anonymous_questions = models.BooleanField(default=False)
    max_participants = models.IntegerField(null=True, blank=True)

    # Stats
    total_questions = models.IntegerField(default=0)
    total_participants = models.IntegerField(default=0)

    # Archive
    is_archived = models.BooleanField(default=False)
    archive_url = models.URLField(blank=True)
    transcript_url = models.URLField(blank=True)
    transcript_content = models.TextField(blank=True)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'guest_speaker_sessions'
        ordering = ['-scheduled_start']
        indexes = [
            models.Index(fields=['company', 'scheduled_start']),
            models.Index(fields=['status', 'scheduled_start']),
            models.Index(fields=['company', 'status', '-scheduled_start']),
        ]

    def __str__(self):
        return f"{self.title} - {self.get_status_display()}"




class SessionSpeaker(models.Model):
    """Guest speakers for a session"""
    session = models.ForeignKey(GuestSpeakerSession, on_delete=models.CASCADE, related_name='speakers')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='speaker_sessions')

    # Speaker details
    role = models.CharField(max_length=100, blank=True)  # e.g., "CEO", "CFO", "Geologist"
    bio = models.TextField(blank=True)

    # Status
    is_primary = models.BooleanField(default=False)
    confirmed = models.BooleanField(default=False)

    # Stats
    questions_answered = models.IntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'session_speakers'
        unique_together = [['session', 'user']]
        indexes = [
            models.Index(fields=['session', 'is_primary']),
        ]

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} - {self.role}"




class SessionModerator(models.Model):
    """Moderators for a guest speaker session"""
    session = models.ForeignKey(GuestSpeakerSession, on_delete=models.CASCADE, related_name='moderators')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='moderated_sessions')

    # Permissions
    can_approve_questions = models.BooleanField(default=True)
    can_reject_questions = models.BooleanField(default=True)
    can_delete_messages = models.BooleanField(default=True)
    can_control_session = models.BooleanField(default=False)  # Start/end session

    # Stats
    questions_approved = models.IntegerField(default=0)
    questions_rejected = models.IntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'session_moderators'
        unique_together = [['session', 'user']]

    def __str__(self):
        return f"{self.user.username} - Moderator for {self.session.title}"




class SessionQuestion(models.Model):
    """Questions asked during guest speaker sessions"""
    QUESTION_STATUS = [
        ('pending', 'Pending Review'),
        ('approved', 'Approved'),
        ('answered', 'Answered'),
        ('rejected', 'Rejected'),
    ]

    session = models.ForeignKey(GuestSpeakerSession, on_delete=models.CASCADE, related_name='questions')
    message = models.ForeignKey(ForumMessage, on_delete=models.CASCADE, related_name='session_question')
    asked_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='asked_questions')

    # Status
    status = models.CharField(max_length=20, choices=QUESTION_STATUS, default='pending')
    priority = models.IntegerField(default=0)  # Higher = more important

    # Moderation
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_questions'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)

    # Engagement
    upvote_count = models.IntegerField(default=0)

    # Answer tracking
    answered_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='answered_questions'
    )
    answered_at = models.DateTimeField(null=True, blank=True)
    answer_message = models.ForeignKey(
        ForumMessage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='answer_to_question'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'session_questions'
        ordering = ['-priority', '-upvote_count', 'created_at']
        indexes = [
            models.Index(fields=['session', 'status', '-priority']),
            models.Index(fields=['session', '-upvote_count']),
            models.Index(fields=['asked_by', '-created_at']),
        ]

    def __str__(self):
        content = self.message.content[:50] + '...' if len(self.message.content) > 50 else self.message.content
        return f"Q: {content} ({self.get_status_display()})"




class QuestionUpvote(models.Model):
    """Track which users upvoted which questions"""
    question = models.ForeignKey(SessionQuestion, on_delete=models.CASCADE, related_name='upvotes')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='question_upvotes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'question_upvotes'
        unique_together = [['question', 'user']]
        indexes = [
            models.Index(fields=['question', 'user']),
        ]

    def __str__(self):
        return f"{self.user.username} upvoted question {self.question.id}"




class UserPresence(models.Model):
    """Track user online/offline status in discussions"""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='presences')
    discussion = models.ForeignKey(ForumDiscussion, on_delete=models.CASCADE, related_name='user_presences')

    # Status
    is_online = models.BooleanField(default=False)
    is_typing = models.BooleanField(default=False)

    # Connection tracking
    connection_id = models.CharField(max_length=255, blank=True)  # WebSocket connection ID

    # Timestamps
    last_seen = models.DateTimeField(auto_now=True)
    connected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'user_presence'
        unique_together = [['user', 'discussion']]
        indexes = [
            models.Index(fields=['discussion', 'is_online']),
            models.Index(fields=['user', 'discussion']),
            models.Index(fields=['discussion', 'is_typing']),
        ]

    def __str__(self):
        status = "Online" if self.is_online else "Offline"
        typing = " (typing)" if self.is_typing else ""
        return f"{self.user.username} - {status}{typing}"




class SessionNotification(models.Model):
    """User notifications for guest speaker sessions"""
    NOTIFICATION_TYPE = [
        ('session_reminder_24h', '24 Hour Reminder'),
        ('session_reminder_1h', '1 Hour Reminder'),
        ('session_starting', 'Session Starting'),
        ('session_live', 'Session Live Now'),
        ('session_ended', 'Session Ended'),
        ('question_approved', 'Question Approved'),
        ('question_answered', 'Question Answered'),
        ('speaker_response', 'Speaker Responded'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='session_notifications')
    session = models.ForeignKey(GuestSpeakerSession, on_delete=models.CASCADE, related_name='notifications')
    notification_type = models.CharField(max_length=30, choices=NOTIFICATION_TYPE)

    # Content
    title = models.CharField(max_length=255)
    message = models.TextField()
    action_url = models.URLField(blank=True)

    # Status
    is_read = models.BooleanField(default=False)
    is_sent = models.BooleanField(default=False)

    # Related objects
    related_question = models.ForeignKey(
        SessionQuestion,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notifications'
    )

    # Timestamps
    scheduled_for = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'session_notifications'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'is_read', '-created_at']),
            models.Index(fields=['session', 'notification_type']),
            models.Index(fields=['is_sent', 'scheduled_for']),
        ]

    def __str__(self):
        return f"{self.user.username}: {self.title}"




class SessionParticipant(models.Model):
    """Track participants in guest speaker sessions"""
    session = models.ForeignKey(GuestSpeakerSession, on_delete=models.CASCADE, related_name='participants')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='attended_sessions')

    # Participation tracking
    joined_at = models.DateTimeField(auto_now_add=True)
    left_at = models.DateTimeField(null=True, blank=True)
    is_currently_active = models.BooleanField(default=True)

    # Engagement stats
    messages_sent = models.IntegerField(default=0)
    questions_asked = models.IntegerField(default=0)
    questions_upvoted = models.IntegerField(default=0)

    class Meta:
        db_table = 'session_participants'
        unique_together = [['session', 'user']]
        indexes = [
            models.Index(fields=['session', 'is_currently_active']),
            models.Index(fields=['user', '-joined_at']),
        ]

    def __str__(self):
        return f"{self.user.username} in {self.session.title}"


# ============================================================================
# GUEST SPEAKER EVENT MODELS
# ============================================================================




# ============================================================================
# GUEST SPEAKER EVENT MODELS
# ============================================================================

class SpeakerEvent(models.Model):
    """Scheduled guest speaker event for companies"""
    EVENT_FORMAT = [
        ('video', 'Video Stream'),
        ('text', 'Text Chat'),
    ]
    EVENT_STATUS = [
        ('draft', 'Draft'),
        ('scheduled', 'Scheduled'),
        ('live', 'Live Now'),
        ('ended', 'Ended'),
        ('cancelled', 'Cancelled'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='speaker_events')
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='created_events')

    # Event Details
    title = models.CharField(max_length=255)
    description = models.TextField()
    topic = models.CharField(max_length=255)
    agenda = models.TextField(blank=True)

    # Scheduling
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    timezone = models.CharField(max_length=50, default='UTC')
    duration_minutes = models.IntegerField()

    # Format & Capacity
    format = models.CharField(max_length=10, choices=EVENT_FORMAT, default='text')
    max_participants = models.IntegerField(null=True, blank=True)

    # Status
    status = models.CharField(max_length=20, choices=EVENT_STATUS, default='draft')
    actual_start = models.DateTimeField(null=True, blank=True)
    actual_end = models.DateTimeField(null=True, blank=True)

    # Streaming & Recording
    stream_url = models.URLField(blank=True, help_text="Live stream embed URL (YouTube, Twitch, etc.)")
    is_recorded = models.BooleanField(default=False)
    recording_url = models.URLField(blank=True)
    transcript_url = models.URLField(blank=True)

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Stats (denormalized for performance)
    registered_count = models.IntegerField(default=0)
    attended_count = models.IntegerField(default=0)
    questions_count = models.IntegerField(default=0)

    class Meta:
        ordering = ['-scheduled_start']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['status', 'scheduled_start']),
            models.Index(fields=['-scheduled_start']),
        ]

    def __str__(self):
        return f"{self.title} - {self.company.name}"




class EventSpeaker(models.Model):
    """Speaker assigned to an event"""
    event = models.ForeignKey(SpeakerEvent, on_delete=models.CASCADE, related_name='speakers')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='speaking_events')
    title = models.CharField(max_length=255)  # CEO, CFO, Lead Geologist, etc.
    bio = models.TextField(blank=True)
    is_primary = models.BooleanField(default=False)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['event', 'user']
        indexes = [
            models.Index(fields=['event', 'is_primary']),
        ]

    def __str__(self):
        return f"{self.user.get_full_name()} - {self.event.title}"




class EventRegistration(models.Model):
    """User registration for an event"""
    REGISTRATION_STATUS = [
        ('registered', 'Registered'),
        ('attended', 'Attended'),
        ('no_show', 'No Show'),
        ('cancelled', 'Cancelled'),
    ]

    event = models.ForeignKey(SpeakerEvent, on_delete=models.CASCADE, related_name='registrations')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='event_registrations')
    status = models.CharField(max_length=20, choices=REGISTRATION_STATUS, default='registered')

    # Notifications
    reminder_sent = models.BooleanField(default=False)
    joined_at = models.DateTimeField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)

    registered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['event', 'user']
        indexes = [
            models.Index(fields=['event', 'status']),
            models.Index(fields=['user', '-registered_at']),
        ]

    def __str__(self):
        return f"{self.user.username} -> {self.event.title}"




class EventQuestion(models.Model):
    """Question submitted during event"""
    QUESTION_STATUS = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('answered', 'Answered'),
        ('rejected', 'Rejected'),
    ]

    event = models.ForeignKey(SpeakerEvent, on_delete=models.CASCADE, related_name='questions')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='event_questions')

    content = models.TextField()
    status = models.CharField(max_length=20, choices=QUESTION_STATUS, default='pending')
    answer = models.TextField(blank=True)
    answered_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='answered_event_questions')

    upvotes = models.IntegerField(default=0)
    is_featured = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-upvotes', '-created_at']
        indexes = [
            models.Index(fields=['event', 'status']),
            models.Index(fields=['-upvotes', '-created_at']),
        ]

    def __str__(self):
        return f"Q: {self.content[:50]}..."




class EventQuestionUpvote(models.Model):
    """Track which users upvoted which EVENT questions.

    QuestionUpvote serves SessionQuestion only — passing an EventQuestion to
    it raises ValueError, which is exactly what the upvote endpoint did until
    this model existed.
    """
    question = models.ForeignKey(EventQuestion, on_delete=models.CASCADE, related_name='upvote_records')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='event_question_upvotes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'event_question_upvotes'
        unique_together = [['question', 'user']]
        indexes = [
            models.Index(fields=['question', 'user']),
        ]

    def __str__(self):
        return f"{self.user.username} upvoted event question {self.question.id}"




class EventReaction(models.Model):
    """Participant engagement reactions"""
    REACTION_TYPE = [
        ('applause', 'Applause'),
        ('thumbs_up', 'Thumbs Up'),
        ('fire', 'Fire'),
        ('heart', 'Heart'),
    ]

    event = models.ForeignKey(SpeakerEvent, on_delete=models.CASCADE, related_name='reactions')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='event_reactions')
    reaction_type = models.CharField(max_length=20, choices=REACTION_TYPE)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['event', 'reaction_type']),
            models.Index(fields=['-timestamp']),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.reaction_type}"


# ============================================================================
# FINANCIAL HUB - INVESTOR EDUCATION & QUALIFICATION
# ============================================================================




# ============================================================================
# GLOSSARY MODEL
# ============================================================================

class GlossaryTerm(models.Model):
    """Mining industry glossary terms for SEO and chatbot knowledge"""

    CATEGORY_CHOICES = [
        ('reporting', 'Reporting & Standards'),
        ('geology', 'Geology & Resources'),
        ('finance', 'Finance & Investment'),
        ('regulatory', 'Regulatory & Legal'),
        ('operations', 'Mining Operations'),
        ('general', 'General Terms'),
    ]

    term = models.CharField(max_length=200, unique=True, db_index=True)
    definition = models.TextField()
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='general')
    related_links = models.JSONField(default=list, blank=True, help_text='List of related links with text and url fields')

    # SEO fields
    keywords = models.CharField(max_length=500, blank=True, help_text='Comma-separated keywords for SEO')

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='glossary_terms_created')

    class Meta:
        db_table = 'glossary_terms'
        ordering = ['term']
        verbose_name = 'Glossary Term'
        verbose_name_plural = 'Glossary Terms'

    def __str__(self):
        return self.term

    @property
    def first_letter(self):
        """Get the first letter of the term for alphabetical grouping"""
        return self.term[0].upper() if self.term else ''



class Guide(models.Model):
    """
    Plain-text copy of an educational guide page, for the AI assistant.

    The guides are authored as Next.js pages under frontend/app/guides/ and
    the frontend stays authoritative. `manage.py import_guides` fetches each
    rendered page, strips the chrome, and upserts the article text here so
    the assistant can search, quote and link to it. Nothing edits these rows
    by hand; re-run the importer after publishing or changing a guide.
    """

    slug = models.SlugField(max_length=120, unique=True, db_index=True)
    title = models.CharField(max_length=300)
    url = models.URLField(max_length=300, unique=True)
    description = models.TextField(blank=True, default='')
    # Section headings in page order, so the assistant can name a section
    # and guides_get_section can pull it without a second fetch.
    sections = models.JSONField(default=list, blank=True,
                                help_text='List of {"heading": str, "text": str} in page order')
    body_text = models.TextField(blank=True, default='')
    word_count = models.PositiveIntegerField(default=0)
    # SHA-256 of body_text. The importer skips the embedding pass when it
    # matches, so re-running after a deploy costs nothing for unchanged guides.
    content_hash = models.CharField(max_length=64, blank=True, default='', db_index=True)
    chunk_count = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_imported_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'guides'
        ordering = ['title']
        verbose_name = 'Guide'
        verbose_name_plural = 'Guides'

    def __str__(self):
        return self.title


class GlossaryTermSubmission(models.Model):
    """User-submitted glossary terms pending superuser approval"""

    STATUS_CHOICES = [
        ('pending', 'Pending Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    # Submission data (matches GlossaryTerm fields)
    term = models.CharField(max_length=200, db_index=True)
    definition = models.TextField()
    category = models.CharField(
        max_length=20,
        choices=GlossaryTerm.CATEGORY_CHOICES,
        default='general'
    )
    related_links = models.JSONField(
        default=list,
        blank=True,
        help_text='List of related links with text and url fields'
    )
    keywords = models.CharField(
        max_length=500,
        blank=True,
        help_text='Comma-separated keywords for SEO'
    )

    # Submission metadata
    submitted_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='glossary_submissions'
    )
    submitted_at = models.DateTimeField(auto_now_add=True)

    # Approval workflow
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='glossary_reviews'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)

    # Reference to approved term (if approved)
    approved_term = models.ForeignKey(
        GlossaryTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='source_submission'
    )

    # Audit
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'glossary_term_submissions'
        ordering = ['-submitted_at']
        verbose_name = 'Glossary Term Submission'
        verbose_name_plural = 'Glossary Term Submissions'
        indexes = [
            models.Index(fields=['status', '-submitted_at']),
            models.Index(fields=['submitted_by', '-submitted_at']),
        ]

    def __str__(self):
        return f"{self.term} - {self.get_status_display()}"

    def approve(self, reviewer):
        """Approve submission and create GlossaryTerm.

        Guards: re-approving an already-processed submission, and duplicate
        submissions of the same term, both used to die on GlossaryTerm's
        unique constraint (IntegrityError -> 500) with the second submission
        stuck in pending forever.
        """
        from django.utils import timezone

        if self.status != 'pending':
            return self.approved_term

        existing = GlossaryTerm.objects.filter(term__iexact=self.term).first()
        if existing is not None:
            approved_term = existing
        else:
            # Create the approved glossary term
            approved_term = GlossaryTerm.objects.create(
                term=self.term,
                definition=self.definition,
                category=self.category,
                related_links=self.related_links,
                keywords=self.keywords,
                created_by=self.submitted_by
            )

        # Update submission status
        self.status = 'approved'
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.approved_term = approved_term
        self.save()

        return approved_term

    def reject(self, reviewer, reason=''):
        """Reject submission"""
        from django.utils import timezone

        self.status = 'rejected'
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.rejection_reason = reason
        self.save()




class UserAIUsage(models.Model):
    """
    Track AI chat usage per user for cost control.
    Prevents unlimited API spend by enforcing daily limits.
    """
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='ai_usage'
    )

    # Daily counters (reset at midnight)
    messages_today = models.IntegerField(default=0, help_text="Messages sent today")
    tokens_today = models.IntegerField(default=0, help_text="Total tokens used today (input + output)")
    last_reset_date = models.DateField(auto_now_add=True, help_text="Date of last counter reset")

    # Lifetime stats
    total_messages = models.IntegerField(default=0)
    total_tokens = models.IntegerField(default=0)

    # Limits (can be customized per user)
    daily_message_limit = models.IntegerField(default=50, help_text="Max messages per day (0 = unlimited)")
    daily_token_limit = models.IntegerField(default=300000, help_text="Max tokens per day (0 = unlimited; real API totals are recorded since 2026-09-12)")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'user_ai_usage'
        verbose_name = 'User AI Usage'
        verbose_name_plural = 'User AI Usage'

    def __str__(self):
        return f"{self.user.username}: {self.messages_today} msgs today"

    def reset_if_new_day(self):
        """Reset daily counters if it's a new day (Toronto's day: the droplet
        runs UTC, so date.today() turned over at 8 PM ET; 2026-10-24). The
        reset is one conditional UPDATE, so two requests cannot both apply it."""
        from django.utils import timezone
        today = timezone.localdate()
        if self.last_reset_date < today:
            type(self).objects.filter(pk=self.pk, last_reset_date__lt=today).update(
                messages_today=0, tokens_today=0, last_reset_date=today,
            )
            self.messages_today = 0
            self.tokens_today = 0
            self.last_reset_date = today

    def _limit_error(self):
        if self.daily_message_limit > 0 and self.messages_today >= self.daily_message_limit:
            return f"Daily message limit reached ({self.daily_message_limit} messages). Resets at midnight."
        if self.daily_token_limit > 0 and self.tokens_today >= self.daily_token_limit:
            return f"Daily token limit reached ({self.daily_token_limit:,} tokens). Resets at midnight."
        return None

    def can_send_message(self) -> tuple:
        """Check if user can send a message. Returns (allowed, error_message).

        A read, not a reservation: two requests that both pass it both go
        through. The chat views use try_reserve_message()."""
        self.reset_if_new_day()
        error = self._limit_error()
        return error is None, error

    def try_reserve_message(self) -> tuple:
        """Take one message of today's quota, atomically. Returns
        (reserved, error_message).

        The check-then-act of can_send_message() + record_usage() let N
        parallel requests through on the last message of the day (audit
        2026-10-24). The increment is a conditional UPDATE: it only applies
        where the row is still under its limits. A request that then fails
        before producing anything gives the message back with
        release_message(); record_usage(tokens, reserved=True) adds the
        tokens of one that answered."""
        from django.db.models import F, Q
        self.reset_if_new_day()
        taken = (type(self).objects.filter(pk=self.pk)
                 .filter(Q(daily_message_limit=0) | Q(messages_today__lt=F('daily_message_limit')))
                 .filter(Q(daily_token_limit=0) | Q(tokens_today__lt=F('daily_token_limit')))
                 .update(messages_today=F('messages_today') + 1))
        self.refresh_from_db(fields=['messages_today', 'tokens_today'])
        if taken:
            return True, None
        return False, self._limit_error() or "Daily message limit reached. Resets at midnight."

    def release_message(self):
        """Give back a reservation from try_reserve_message(): the request
        failed before the model produced anything, which stays free."""
        from django.db.models import F, Value
        from django.db.models.functions import Greatest
        type(self).objects.filter(pk=self.pk).update(
            messages_today=Greatest(F('messages_today') - 1, Value(0)),
        )
        self.refresh_from_db(fields=['messages_today'])

    def record_usage(self, tokens_used: int = 0, reserved: bool = False):
        """Record a message and its token usage. With ``reserved`` the
        message was already counted by try_reserve_message() and only the
        tokens and the lifetime counters are added. Every counter moves with
        F() so parallel requests do not overwrite each other."""
        from django.db.models import F
        from django.utils import timezone
        self.reset_if_new_day()
        tokens_used = int(tokens_used or 0)
        changes = {
            'tokens_today': F('tokens_today') + tokens_used,
            'total_messages': F('total_messages') + 1,
            'total_tokens': F('total_tokens') + tokens_used,
            'updated_at': timezone.now(),   # .update() skips auto_now
        }
        if not reserved:
            changes['messages_today'] = F('messages_today') + 1
        type(self).objects.filter(pk=self.pk).update(**changes)
        self.refresh_from_db(fields=['messages_today', 'tokens_today', 'total_messages', 'total_tokens'])


# ============================================================================
# PLATFORM SUBSCRIPTION - User-level subscription tiers
# ============================================================================

class PlatformSubscription(models.Model):
    """
    User-level subscription for platform access tiers.
    Free tier (explorer) is the default - no Stripe needed.
    Paid tiers (prospector, miner) use Stripe subscriptions.
    """
    TIER_CHOICES = [
        ('explorer', 'Explorer (Free)'),
        ('prospector', 'Prospector'),
        ('miner', 'Miner'),
    ]

    SUBSCRIPTION_STATUS = [
        ('active', 'Active'),
        ('trialing', 'Trial Period'),
        ('past_due', 'Past Due'),
        ('canceled', 'Canceled'),
        ('unpaid', 'Unpaid'),
        ('incomplete', 'Incomplete'),
        ('incomplete_expired', 'Incomplete Expired'),
    ]

    INTERVAL_CHOICES = [
        ('month', 'Monthly'),
        ('year', 'Annual'),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='platform_subscription'
    )

    # Tier & status
    tier = models.CharField(max_length=20, choices=TIER_CHOICES, default='explorer')
    status = models.CharField(max_length=30, choices=SUBSCRIPTION_STATUS, default='active')

    # Stripe identifiers (empty for free tier)
    stripe_customer_id = models.CharField(max_length=255, blank=True, default='')
    stripe_subscription_id = models.CharField(max_length=255, blank=True, default='')
    stripe_price_id = models.CharField(max_length=255, blank=True, default='')

    # Plan details
    plan_interval = models.CharField(max_length=10, choices=INTERVAL_CHOICES, default='month')
    price_cents = models.IntegerField(default=0, help_text="Current price in cents")

    # Trial period
    trial_start = models.DateTimeField(null=True, blank=True)
    trial_end = models.DateTimeField(null=True, blank=True)

    # Billing period
    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)

    # Cancellation
    cancel_at_period_end = models.BooleanField(default=False)
    canceled_at = models.DateTimeField(null=True, blank=True)

    # Stamped when the comp-grant expiry warning goes out, so the daily task
    # never emails the same person twice.
    expiry_notice_sent_at = models.DateTimeField(null=True, blank=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'platform_subscriptions'
        indexes = [
            models.Index(fields=['stripe_customer_id']),
            models.Index(fields=['stripe_subscription_id']),
            models.Index(fields=['tier']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.get_tier_display()} ({self.get_status_display()})"

    @property
    def is_active(self):
        """Check if subscription is in good standing (includes trial).

        Comp grants (early-access free months) carry no Stripe subscription,
        so nothing external flips them off. They expire at ``trial_end`` (or
        ``current_period_end``) — checked here at read time so an expired grant
        falls back to Explorer without needing a scheduled job.
        """
        if self.status not in ('active', 'trialing'):
            return False
        if not self.stripe_subscription_id:
            expiry = self.trial_end or self.current_period_end
            if expiry is not None:
                from django.utils import timezone
                if timezone.now() >= expiry:
                    return False
        return True

    @classmethod
    def grant_free_month(cls, user, days=30):
        """Grant `user` a comp Prospector subscription for `days` days.

        Used for the early-access welcome gift. No Stripe involved: the grant
        expires via ``is_active``'s read-time check and reverts to Explorer.
        Skips users who already hold a real (Stripe) subscription so we never
        clobber a paying customer. Returns (subscription, granted: bool).
        """
        from django.utils import timezone
        from datetime import timedelta

        sub, _ = cls.objects.get_or_create(user=user)
        if sub.stripe_subscription_id:
            return sub, False

        now = timezone.now()
        end = now + timedelta(days=days)
        sub.tier = 'prospector'
        sub.status = 'trialing'
        sub.plan_interval = 'month'
        sub.price_cents = 0
        sub.trial_start = now
        sub.trial_end = end
        sub.current_period_start = now
        sub.current_period_end = end
        # No auto-renewal — there's no card on file; they revert to Explorer.
        sub.cancel_at_period_end = True
        sub.save()
        return sub, True

    @property
    def is_paid_tier(self):
        return self.tier in ('prospector', 'miner')

    @property
    def effective_tier(self):
        """Return the tier the user should be treated as right now.

        Miner was retired on 2026-08-31 and reads as Prospector, which now has
        every tool. Normalising here rather than rewriting history means a row
        still stamped 'miner' — an old comp, a Stripe price whose metadata says
        so — keeps full access instead of falling somewhere undefined.
        """
        # Free beta: everyone with an account is Prospector, whatever the row
        # says. entitlements.resolve_effective_tier carries the same override
        # for users with no row at all. See BETA_MODE.md.
        from django.conf import settings
        if getattr(settings, 'BETA_FREE_ACCESS', False):
            return 'prospector'
        # Superusers always get the top tier — full access to every tool/feature.
        if self.user_id and self.user.is_superuser:
            return 'prospector'
        if self.tier == 'explorer':
            return 'explorer'
        if self.is_active:
            return 'prospector' if self.tier == 'miner' else self.tier
        # Paid sub that lapsed -> treat as explorer
        return 'explorer'

    @property
    def daily_chat_limit(self):
        """Messages per day for this user. 0 = unlimited.

        Not simply CHAT_LIMITS[effective_tier]: during the free beta the
        Prospector override above unlocks the tools and the financings but
        the chat keeps the free tier's cap unless the row is Stripe-backed.
        entitlements.chat_limit_for() is the one place that rule lives.
        """
        from ..entitlements import chat_limit_for
        return chat_limit_for(self.user)

    @property
    def allowed_tools(self):
        """Which investor tools this tier can access.

        Prospector gets everything except MINER_TOOLS, which is empty since
        Miner was retired — so in practice, every tool.
        """
        from ..entitlements import FREE_TOOLS, MINER_TOOLS

        tier = self.effective_tier
        if tier == 'miner':  # legacy rows; effective_tier no longer returns it
            return 'all'
        if tier == 'prospector':
            return {'excludes': list(MINER_TOOLS)}
        return list(FREE_TOOLS)

    @property
    def features(self):
        """Return a dict of feature flags for this tier.

        Only flags the backend actually enforces belong here. api_access,
        ni43101_full_access and priority_chat used to sit in this dict with
        nothing behind them, which is how Miner ended up costing 3.3x
        Prospector while delivering exactly the same product — and eventually
        why it was retired rather than repriced.
        """
        from ..entitlements import MINER_TOOLS

        tier = self.effective_tier
        return {
            'tier': tier,
            'daily_chat_limit': self.daily_chat_limit,
            'investor_tools': self.allowed_tools,
            'miner_only_tools': list(MINER_TOOLS),
        }


class PlatformSubscriptionInvoice(models.Model):
    """Track Stripe invoices for platform user subscriptions."""
    INVOICE_STATUS = [
        ('draft', 'Draft'),
        ('open', 'Open'),
        ('paid', 'Paid'),
        ('void', 'Void'),
        ('uncollectible', 'Uncollectible'),
    ]

    subscription = models.ForeignKey(
        PlatformSubscription,
        on_delete=models.CASCADE,
        related_name='invoices'
    )
    stripe_invoice_id = models.CharField(max_length=255, unique=True)
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=20, choices=INVOICE_STATUS)
    amount_cents = models.IntegerField(help_text="Amount in cents")
    currency = models.CharField(max_length=3, default='usd')
    invoice_date = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)
    invoice_pdf_url = models.URLField(blank=True, default='')
    hosted_invoice_url = models.URLField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'platform_subscription_invoices'
        ordering = ['-invoice_date']

    def __str__(self):
        return f"{self.subscription.user.username} - ${self.amount_cents / 100:.2f} ({self.status})"


class ProcessedStripeEvent(models.Model):
    """Ledger of Stripe webhook events that have already been handled.

    Stripe retries a webhook until it gets a 2xx and will redeliver an event
    after a timeout even when the first attempt actually succeeded. Without a
    record of what's been handled, a redelivery re-runs the handler - which for
    subscription events means clobbering state that may have moved on since.

    The row is written inside the same transaction as the handler, so a handler
    that raises rolls the claim back and leaves the event free to retry.
    """
    event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=100)
    # Which webhook endpoint handled it - the same event id can legitimately be
    # delivered to more than one endpoint.
    handler = models.CharField(max_length=50)
    processed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'processed_stripe_events'
        ordering = ['-processed_at']
        indexes = [
            models.Index(fields=['event_id']),
            models.Index(fields=['processed_at']),
        ]

    def __str__(self):
        return f"{self.event_id} ({self.event_type})"


# ============================================================================
# FAILED TASK LOG - Dead Letter Queue for Celery
# ============================================================================



# ============================================================================
# ASK THE EDITOR - Direct user <-> editor/developer conversations
# ============================================================================

class EditorQuestionThread(models.Model):
    """One running conversation between a signed-in user and the site editor.

    Deliberately one thread per user rather than one per question: people ask
    follow-ups, and a support conversation that keeps its history is far more
    useful to whoever answers it than a pile of disconnected tickets.

    Created lazily - the row only exists once the user actually sends
    something, so opening the widget and closing it again leaves no trace.
    """

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='editor_question_thread',
        help_text="The person asking. The editor side is any staff/superuser.",
    )

    # Denormalised so the editor inbox can sort and badge the thread list
    # without a subquery per row.
    last_message_at = models.DateTimeField(auto_now_add=True)
    last_message_preview = models.CharField(max_length=200, blank=True, default='')
    unread_for_editor = models.PositiveIntegerField(default=0)
    unread_for_user = models.PositiveIntegerField(default=0)

    is_resolved = models.BooleanField(
        default=False,
        help_text="Editor marked this conversation as handled.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'editor_question_threads'
        ordering = ['-last_message_at']
        indexes = [
            models.Index(fields=['-last_message_at']),
            models.Index(fields=['is_resolved', '-last_message_at']),
        ]

    def __str__(self):
        return f"Editor thread: {self.user.username}"


class EditorQuestionMessage(models.Model):
    """A single message in an EditorQuestionThread, from either side."""

    thread = models.ForeignKey(
        EditorQuestionThread,
        on_delete=models.CASCADE,
        related_name='messages',
    )
    sender = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='editor_question_messages',
    )
    # Denormalised from sender because the answering editor is whichever staff
    # member happened to be on, and `sender == thread.user` stops being a safe
    # test the moment an editor answers their own thread.
    is_from_editor = models.BooleanField(default=False)

    content = models.TextField(max_length=5000)
    is_read = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'editor_question_messages'
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['thread', 'created_at']),
        ]

    def __str__(self):
        who = 'editor' if self.is_from_editor else 'user'
        return f"{who}: {self.content[:50]}"
