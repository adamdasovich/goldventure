"""
Django settings for GoldVenture Platform
"""

import os
from pathlib import Path
from dotenv import load_dotenv
from corsheaders.defaults import default_headers

# Load environment variables
load_dotenv()

# Build paths inside the project
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
# In production, SECRET_KEY MUST be set via environment variable
_default_key = 'dev-only-key-do-not-use-in-production-' + 'x' * 20
SECRET_KEY = os.getenv('SECRET_KEY', _default_key)
if not os.getenv('SECRET_KEY') and not os.getenv('DEBUG', 'False') == 'True':
    # Refuse rather than warn: with DEBUG off this is production, and a
    # process signing sessions with the public dev key is worse than one
    # that does not start (audit 2026-10-24).
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured(
        "SECRET_KEY is not set and DEBUG is off; set SECRET_KEY in the environment (.env)."
    )

# SECURITY WARNING: don't run with debug turned on in production!
# Default to False for safety - must be explicitly set to True for development
DEBUG = os.getenv('DEBUG', 'False') == 'True'

# Strip and drop empties: "a, b," in .env gave " b" and "" as hosts (audit 2026-10-24).
ALLOWED_HOSTS = [
    h.strip() for h in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',') if h.strip()
]

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # Third party apps
    'rest_framework',
    'rest_framework_simplejwt',
    # SIMPLE_JWT sets BLACKLIST_AFTER_ROTATION, but simplejwt only blacklists
    # when this app is installed; without it the setting was a silent no-op
    # (found 2026-10-23) and a rotated refresh token stayed valid for its
    # full 3 days. Needs `migrate` (two tables). Expired rows are flushed
    # weekly by core.tasks.flush_expired_tokens_task.
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'django_filters',

    # Local apps
    'core',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',  # CORS - must be before CommonMiddleware
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.security_middleware.SecurityHeadersMiddleware',  # CSP + Permissions-Policy
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.getenv('DB_NAME', 'goldventure_db'),
        'USER': os.getenv('DB_USER', 'postgres'),
        'PASSWORD': os.getenv('DB_PASSWORD'),  # Required - no default for security
        'HOST': os.getenv('DB_HOST', 'localhost'),
        'PORT': os.getenv('DB_PORT', '5432'),
        # Connection pooling - reuse connections for 10 minutes to reduce overhead
        'CONN_MAX_AGE': 600,
        # SECURITY: Validate connections before use to prevent stale connection errors
        'CONN_HEALTH_CHECKS': True,
    }
}

# Custom User Model
AUTH_USER_MODEL = 'core.User'

# Password validation
# Length is the ONLY rule we ask users to satisfy up front — no uppercase/number/
# symbol requirements (NIST 800-63B advises against composition rules). The
# remaining validators below only reject genuinely weak passwords, so they rarely
# fire. Keep min_length in sync with MIN_PASSWORD_LENGTH in
# frontend/components/auth/RegisterModal.tsx.
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    # SECURITY: Require minimum 12 characters (NIST 800-63B recommendation)
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 12}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'America/Toronto'  # Your timezone (Canada)
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Media files (User uploads)
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        # simplejwt's class plus a once-a-day User.last_seen_at stamp.
        'core.authentication.SeenJWTAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 50,
    # Rate limiting to prevent brute force and DoS attacks
    'DEFAULT_THROTTLE_CLASSES': [
        'core.throttling.InternalAwareAnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '5000/hour',
        'user': '10000/hour',
        # Forgot-password, per IP (core/views/password_reset.py). Two buckets:
        # emails are the expensive/abusable part; confirm attempts are not, and
        # a shared bucket let weak-password rejections block a new request.
        'password_reset': '5/hour',
        'password_reset_confirm': '20/hour',
        # Look-ups made while a reader types (core.throttling.TypingLookupThrottle):
        # the page waits for a half-second pause, so a minute of typing makes a
        # few dozen at most.
        'socrates_typing': '60/min',
        # socrates/company-match/, asked at the same pauses (CompanyMatchThrottle).
        'socrates_company_match': '60/min',
    },
    # Count one proxy in front. Without this, DRF identifies an anonymous caller
    # by the WHOLE X-Forwarded-For header, and nginx appends to that header
    # rather than replacing it — so sending `X-Forwarded-For: <anything>` yields
    # the throttle key `<anything>,<real ip>`, and varying it per request gives
    # a fresh 5000/hour bucket every time. The limit was optional for anyone who
    # knew. With one proxy declared, the key is the entry nginx appended, which
    # is the real peer address and cannot be set from outside.
    'NUM_PROXIES': 1,
}

# nginx is the only peer gunicorn sees; get_client_ip() reads X-Forwarded-For only from these. (2026-10-24)
TRUSTED_PROXY_IPS = ['127.0.0.1', '::1']

# Subscriber CSV exports (core/data_exports, docs/DATA_EXPORTS.md §2.5):
# the limits every non-staff user is held to, and the thresholds that mail
# the superusers. Counted from ExportLog per Toronto day / calendar month.
EXPORT_LIMITS = {
    'burst_per_minute': int(os.getenv('EXPORT_BURST_PER_MINUTE', '5')),
    'daily_files': int(os.getenv('EXPORT_DAILY_FILES', '20')),
    'monthly_files': int(os.getenv('EXPORT_MONTHLY_FILES', '200')),
    'fulltext_daily': int(os.getenv('EXPORT_FULLTEXT_DAILY', '3')),
    # Releases per full-text file unless it is filtered to companies / a watchlist of
    # at most 200 companies (data_exports/catalog.py build_releases).
    'fulltext_max_rows': int(os.getenv('EXPORT_FULLTEXT_MAX_ROWS', '1000')),
    # One export in flight per user; the lock expires on its own after this.
    'lock_seconds': int(os.getenv('EXPORT_LOCK_SECONDS', '300')),
    'alert_burst_refusals_per_hour': int(os.getenv('EXPORT_ALERT_BURST_REFUSALS', '3')),
    'alert_unfiltered_exports_per_day': int(os.getenv('EXPORT_ALERT_UNFILTERED_EXPORTS', '8')),
    'alert_new_account_hours': int(os.getenv('EXPORT_ALERT_NEW_ACCOUNT_HOURS', '24')),
    'alert_new_account_files': int(os.getenv('EXPORT_ALERT_NEW_ACCOUNT_FILES', '10')),
    'alert_shared_ip_accounts': int(os.getenv('EXPORT_ALERT_SHARED_IP_ACCOUNTS', '3')),
}

# JWT Settings
from datetime import timedelta

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=1),  # Reduced from 24h for security
    # SECURITY: Reduced from 7 days to 3 days to limit window if token is stolen
    'REFRESH_TOKEN_LIFETIME': timedelta(days=3),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,  # Invalidate old refresh tokens
    # Additional security settings
    'UPDATE_LAST_LOGIN': True,  # Track login times
    'ALGORITHM': 'HS256',
    'AUTH_HEADER_TYPES': ('Bearer',),
    # Pinned to its own secret so rotating SECRET_KEY doesn't invalidate every
    # active session (the 2026-09-02 rotation logged out all users mid-session).
    # Falls back to SECRET_KEY when unset so dev environments need no extra var.
    'SIGNING_KEY': os.getenv('JWT_SIGNING_KEY', SECRET_KEY),
}

# CORS Settings
CORS_ALLOWED_ORIGINS = [
    h.strip() for h in os.getenv(
        'CORS_ALLOWED_ORIGINS',
        'http://localhost:3000,http://127.0.0.1:3000'
    ).split(',') if h.strip()
]

CORS_ALLOW_CREDENTIALS = True

# Allow cache control headers for frontend
CORS_ALLOW_HEADERS = list(default_headers) + [
    'cache-control',
    'pragma',
    'expires',
]

# Anthropic API Key
ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY', '')
# Admin API credential (an sk-ant-admin01- key, or a personal key not scoped
# to a workspace): read-only use, the cost report that checks the Socrates
# cost ledger (core/anthropic_usage.py). Optional.
ANTHROPIC_ADMIN_API_KEY = os.getenv('ANTHROPIC_ADMIN_API_KEY', '')

# Voyage AI API Key (for fast embeddings)
VOYAGE_API_KEY = os.getenv('VOYAGE_API_KEY', '')

# TypeSafe / Jev: a "System One" decision model that answers typed yes/no,
# choice and score questions with calibrated probabilities (core/jev.py).
# Optional. With no key every caller takes its keyword path unchanged.
# TYPESAFE_BASE_URL=https://openrouter.ai/api routes through OpenRouter with an
# OpenRouter key (sk-or-...); empty means api.typesafe.ai with a TypeSafe key.
TYPESAFE_API_KEY = os.getenv('TYPESAFE_API_KEY', '')
TYPESAFE_BASE_URL = os.getenv('TYPESAFE_BASE_URL', '')
JEV = {
    'ENABLED': os.getenv('JEV_ENABLED', 'true').strip().lower() not in ('0', 'false', 'no', 'off'),
    'MODEL': os.getenv('JEV_MODEL', 'jev-latest'),
    'TIMEOUT': float(os.getenv('JEV_TIMEOUT', '10')),
    # Financing-flag thresholds on the is_financing probability
    # (core/financing_decisions.py). Tune with `manage.py jev_financing_replay`.
    'FINANCING_FLAG_THRESHOLD': float(os.getenv('JEV_FINANCING_FLAG_THRESHOLD', '0.60')),
    'FINANCING_SUPPRESS_THRESHOLD': float(os.getenv('JEV_FINANCING_SUPPRESS_THRESHOLD', '0.20')),
    # Report hunter: Jev picks the technical report from the ranked shortlist
    # when the regex gates block every candidate (core/report_decisions.py).
    # The pick still has to clear the size, vintage and document gates. Below
    # 0.7 the 2026-09-28 probe let right and wrong picks mix; the code never
    # goes under 0.5 whatever this says. Replay: `manage.py jev_report_pick_replay`.
    'REPORT_PICK_ENABLED': os.getenv('JEV_REPORT_PICK_ENABLED', 'true').strip().lower() not in ('0', 'false', 'no', 'off'),
    'REPORT_PICK_MIN_CONFIDENCE': float(os.getenv('JEV_REPORT_PICK_MIN_CONFIDENCE', '0.70')),
    # Morning technical-document audit: p(technical_report) from Jev's
    # document_kind Choice (core/tech_doc_decisions.py). At or above KEEP the
    # document stays silently; below it, it is listed for review. At or below
    # REVERT a release, deck or figure of <= 50 chunks is reverted, but only
    # with AUTO_REVERT on; off, it is listed as "would revert". The 2026-09-28
    # sweep of all 331 technical documents put 310 reports at >= 0.90, the one
    # other report (Dakota's 8-K-wrapped S-K 1300 report) at 0.36, and every
    # non-report at <= 0.09 bar Scottie's assessment report (0.20, a policy
    # class that is never reverted). Re-run: `manage.py jev_tech_doc_sweep`.
    'TECH_DOC_KEEP': float(os.getenv('JEV_TECH_DOC_KEEP', '0.80')),
    'TECH_DOC_REVERT': float(os.getenv('JEV_TECH_DOC_REVERT', '0.20')),
    'TECH_DOC_AUTO_REVERT': os.getenv('JEV_TECH_DOC_AUTO_REVERT', 'false').strip().lower() in ('1', 'true', 'yes', 'on'),
    # Release type of each new release (core/release_type_decisions.py). Jev's
    # type is stored at or above MIN_CONFIDENCE, else the keyword classifier's;
    # a drill/resource/study release is material only when reports_result is
    # at or above the second value. 2026-09-28, 249 hand-labelled headlines:
    # the gate at 0.75 kept 247 right and every type Jev decided was correct
    # (its errors sat at 0.49-0.73; 0.70 kept 246); reports_result scored
    # 104/105 at 0.50 and 100/105 at 0.60. Above 1.0 the gate keeps the
    # keyword type everywhere; 0 for the second restores type-only
    # materiality. Replay: `manage.py jev_release_type_replay`.
    'RELEASE_TYPE_MIN_CONFIDENCE': float(os.getenv('JEV_RELEASE_TYPE_MIN_CONFIDENCE', '0.75')),
    'REPORTS_RESULT_THRESHOLD': float(os.getenv('JEV_REPORTS_RESULT_THRESHOLD', '0.50')),
    'MANAGEMENT_CHANGE_THRESHOLD': float(os.getenv('JEV_MANAGEMENT_CHANGE_THRESHOLD', '0.50')),
    # Per-task caps on release-type calls (core/release_type_decisions.JevBudget).
    # Onboarding stores up to 48 months of history; past the cap a release
    # keeps its keyword type with a blank source for the nightly catch-up.
    'RELEASE_TYPE_MAX_CALLS_PER_TASK': int(os.getenv('JEV_RELEASE_TYPE_MAX_CALLS_PER_TASK', '150')),
    'RELEASE_TYPE_TIME_BUDGET_S': float(os.getenv('JEV_RELEASE_TYPE_TIME_BUDGET_S', '240')),
    # Seconds of the morning audit's 280 s soft limit Jev may use; past it the
    # regex audit runs alone for the remaining documents.
    'TECH_DOC_TIME_BUDGET_S': float(os.getenv('JEV_TECH_DOC_TIME_BUDGET_S', '150')),
    # A report pick that only Jev made (no candidate passed the regex gates)
    # waits for a superuser's Approve on /admin/news-flags-reports instead of
    # being queued. An auto-queued job runs within minutes of the 04:00 hunt,
    # so the morning digest arrived too late to stop a wrong one (owner
    # decision, 2026-09-29). Regex picks still queue on their own. false
    # restores automatic queueing of Jev picks (core/report_queue.py).
    'REPORT_PICK_REQUIRE_APPROVAL': os.getenv('JEV_REPORT_PICK_REQUIRE_APPROVAL', 'true').strip().lower() not in ('0', 'false', 'no', 'off'),
    # The further per-release questions (core/release_signals.py, 2026-12-08;
    # the replay figures are in that module). report_status at the first
    # gate decides a keyword hit's flag and the hunt's triage; without a
    # keyword, filed or results at the second gate flags on its own.
    'REPORT_STATUS_MIN_CONFIDENCE': float(os.getenv('JEV_REPORT_STATUS_MIN_CONFIDENCE', '0.75')),
    'REPORT_JEV_ONLY_CONFIDENCE': float(os.getenv('JEV_REPORT_JEV_ONLY_CONFIDENCE', '0.90')),
    # financing_step for a flag no one has read (supersede, closing backfill).
    'FINANCING_STEP_MIN_CONFIDENCE': float(os.getenv('JEV_FINANCING_STEP_MIN_CONFIDENCE', '0.80')),
    # Review lists: item_kind (not a release) and the identity events.
    'ITEM_KIND_MIN_CONFIDENCE': float(os.getenv('JEV_ITEM_KIND_MIN_CONFIDENCE', '0.75')),
    'IDENTITY_MIN': float(os.getenv('JEV_IDENTITY_MIN', '0.85')),
    # share_consolidation that holds a Dilution Receipt beside the headline
    # pattern (share_terms.names_consolidation).
    'CONSOLIDATION_MIN': float(os.getenv('JEV_CONSOLIDATION_MIN', '0.85')),
    # A new service mention (core.service_mentions.jev_role_probability):
    # one found in a neighbouring sentence (0.6) is confirmed at or above the
    # first and rejected below the second; a trusted firm's mention below the
    # second waits for review instead of being confirmed.
    'SERVICE_ROLE_CONFIRM': float(os.getenv('JEV_SERVICE_ROLE_CONFIRM', '0.92')),
    'SERVICE_ROLE_REJECT': float(os.getenv('JEV_SERVICE_ROLE_REJECT', '0.10')),
    # A release text that does not read like a release is not kept when Jev
    # reads it as a deck, a listing, an empty template, an article or an
    # error page at this confidence (core.news_bodies.jev_weak_text_kind).
    'BODY_TEXT_REFUSE': float(os.getenv('JEV_BODY_TEXT_REFUSE', '0.85')),
    # The weekly wire watch keeps a headline the media pattern took when it
    # names the company and Jev reads it as the company's release at this
    # confidence (core.wire_watch.jev_reads_as_release).
    'WIRE_RELEASE_MIN': float(os.getenv('JEV_WIRE_RELEASE_MIN', '0.95')),
}

# Alpha Vantage API Key
ALPHA_VANTAGE_API_KEY = os.getenv('ALPHA_VANTAGE_API_KEY', '')

# Twelve Data API Key (for metals pricing)
TWELVE_DATA_API_KEY = os.getenv('TWELVE_DATA_API_KEY', '')

# AWS Settings (for S3 document storage - Phase 2)
AWS_ACCESS_KEY_ID = os.getenv('AWS_ACCESS_KEY_ID', '')
AWS_SECRET_ACCESS_KEY = os.getenv('AWS_SECRET_ACCESS_KEY', '')
AWS_STORAGE_BUCKET_NAME = os.getenv('AWS_STORAGE_BUCKET_NAME', '')
AWS_S3_REGION_NAME = os.getenv('AWS_S3_REGION_NAME', 'us-east-1')

# Stripe Settings (for Company Portal Subscriptions)
STRIPE_SECRET_KEY = os.getenv('STRIPE_SECRET_KEY', '')
STRIPE_PUBLISHABLE_KEY = os.getenv('STRIPE_PUBLISHABLE_KEY', '')
STRIPE_WEBHOOK_SECRET = os.getenv('STRIPE_WEBHOOK_SECRET', '')

# Stripe Store Webhook (separate webhook for e-commerce store)
STRIPE_STORE_WEBHOOK_SECRET = os.getenv('STRIPE_STORE_WEBHOOK_SECRET', '')

# Stripe Platform Subscription Webhook (user-level subscriptions)
STRIPE_PLATFORM_WEBHOOK_SECRET = os.getenv('STRIPE_PLATFORM_WEBHOOK_SECRET', '')

# Pin the Stripe Product for each platform tier. Optional, but without a pin
# _get_or_create_product() falls back to an eventually-consistent metadata
# search that has previously created duplicate products.
#
# One product per tier is required, not a matter of taste: Stripe's Customer
# Portal will not offer two prices of the same product/interval/currency as
# switchable, so a single shared product makes plan switching impossible.
STRIPE_PLATFORM_PRODUCT_ID_PROSPECTOR = os.getenv('STRIPE_PLATFORM_PRODUCT_ID_PROSPECTOR', '')
STRIPE_PLATFORM_PRODUCT_ID_MINER = os.getenv('STRIPE_PLATFORM_PRODUCT_ID_MINER', '')

# Legacy: the single shared product every tier used to hang off. Kept only so
# the id stays recorded; nothing reads it since the per-tier split.
STRIPE_PLATFORM_PRODUCT_ID = os.getenv('STRIPE_PLATFORM_PRODUCT_ID', '')

# The company plan (mining companies editing their own page). Its own product,
# its own webhook endpoint, its own signing secret — sharing a secret between
# endpoints means rotating one silently breaks the others.
STRIPE_COMPANY_PRODUCT_ID = os.getenv('STRIPE_COMPANY_PRODUCT_ID', '')
STRIPE_COMPANY_WEBHOOK_SECRET = os.getenv('STRIPE_COMPANY_WEBHOOK_SECRET', '')

# Promotion code offered to early-access users when their comp grant lapses.
# Empty disables the offer; the expiry email simply omits it.
STRIPE_LAUNCH_PROMO_CODE = os.getenv('STRIPE_LAUNCH_PROMO_CODE', '')

# ============================================================================
# EMAIL CONFIGURATION
# ============================================================================

# Email backend - use SMTP for production
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True') == 'True'
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'Junior Mining Intelligence <noreply@juniorminingintelligence.com>')
# Socket timeout for the SMTP conversation. Unset, Python's smtplib blocks
# forever, so a stalled send holds a Celery slot until the task's soft time
# limit kills it — on 2026-08-27 two Ask the Editor alerts each burned 110s
# that way on a memory-starved box. A healthy send here takes ~0.7s, so 20s
# is generous; failing fast lets the task retry instead of being killed.
EMAIL_TIMEOUT = int(os.getenv('EMAIL_TIMEOUT', '20'))

# Public origin of the Next.js site, for links inside emails (password reset).
SITE_URL = os.getenv('SITE_URL', 'https://juniorminingintelligence.com')

# Forgot-password links (Django's PasswordResetTokenGenerator) die after this
# many seconds. Django's default is 3 days; an hour is plenty for an email.
PASSWORD_RESET_TIMEOUT = int(os.getenv('PASSWORD_RESET_TIMEOUT', '3600'))

# Early-access promo: grant new registrations a 1-month comp Prospector
# subscription along with the welcome email. Flip to 'False' via env once the
# launch promo ends — the welcome email still sends, just without the free month.
WELCOME_FREE_MONTH_ENABLED = os.getenv('WELCOME_FREE_MONTH_ENABLED', 'True') == 'True'

# Beta period: every authenticated user is treated as Prospector, checkout is
# refused, and the comp-grant expiry email stays silent. See BETA_MODE.md at the
# repo root for the full list of what this flag touches and the end-of-beta
# runbook (flip to 'False' + `manage.py end_beta`).
BETA_FREE_ACCESS = os.getenv('BETA_FREE_ACCESS', 'False') == 'True'

# Notification Recipients - MUST be set via environment variables in production
ADMIN_EMAIL = os.getenv('ADMIN_EMAIL', 'admin@example.com')

# X (Twitter) posting as the site's own account — OAuth 1.0a user keys from
# the app created under @JuniorMini82636. Read by core/social/x_client.py.
# X_AUTOPOST_ENABLED gates the scheduled post after the Friday weekly report;
# the management command post_weekly_to_x works regardless, so a week can be
# previewed and posted by hand before the switch is turned on.
X_API_KEY = os.getenv('X_API_KEY', '')
X_API_SECRET = os.getenv('X_API_SECRET', '')
X_ACCESS_TOKEN = os.getenv('X_ACCESS_TOKEN', '')
X_ACCESS_TOKEN_SECRET = os.getenv('X_ACCESS_TOKEN_SECRET', '')
X_AUTOPOST_ENABLED = os.getenv('X_AUTOPOST_ENABLED', 'false').lower() in ('1', 'true', 'yes')
# The Monday "what moved the Junior Mining Index" post has its own switch
# (2026-12-04, core/social/index_post.py), off until the owner has read a
# preview: `manage.py post_index_week_to_x` prints the text, --post sends it.
X_INDEX_AUTOPOST_ENABLED = os.getenv('X_INDEX_AUTOPOST_ENABLED', 'false').lower() in ('1', 'true', 'yes')

# The Saturday email for a reader who watches no company: the week at the five
# largest JMI Gold members and "Pick your metals" (2026-12-08, the owner's
# decision, after the 2026-12-12 send's complaint reading). Off until then;
# the four Celery units read it at start.
SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST = os.getenv(
    'SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST', 'false').lower() in ('1', 'true', 'yes')

# IndexNow (Bing): the key is public by design and is served as
# frontend/public/{key}.txt. Override only if the key file is replaced.
INDEXNOW_KEY = os.getenv('INDEXNOW_KEY', '08b3ce5839e3ab5a79615de48414cea4')
# Bing Webmaster Tools API (core/bing_webmaster.py, read-only): the key from
# Webmaster Tools' Settings > API Access. Secret: .env only.
BING_WEBMASTER_API_KEY = os.getenv('BING_WEBMASTER_API_KEY', '')
BING_WEBMASTER_SITE_URL = os.getenv('BING_WEBMASTER_SITE_URL', 'https://juniorminingintelligence.com/')
NI43101_NOTIFICATION_EMAIL = os.getenv('NI43101_NOTIFICATION_EMAIL', 'notifications@example.com')
FINANCING_NOTIFICATION_EMAIL = os.getenv('FINANCING_NOTIFICATION_EMAIL', 'notifications@example.com')
# Where "Ask the Editor" questions are emailed. Falls back to ADMIN_EMAIL so a
# question is never silently dropped just because the specific var is unset.
EDITOR_NOTIFICATION_EMAIL = os.getenv('EDITOR_NOTIFICATION_EMAIL', ADMIN_EMAIL)
# Where credential-liveness failures are emailed (core/credential_checks.py).
# NOTE: ADMIN_EMAIL defaults to the placeholder admin@example.com. Production
# had it unset until 2026-12-05 (every admin notice before then went to the
# placeholder); it is set in backend/.env now, and alert_recipient() still
# skips @example.com addresses rather than posting failures into a black hole.
CREDENTIAL_ALERT_EMAIL = os.getenv('CREDENTIAL_ALERT_EMAIL', EDITOR_NOTIFICATION_EMAIL)

# ============================================================================
# DJANGO CHANNELS & WEBSOCKET CONFIGURATION
# ============================================================================

# ASGI Application
ASGI_APPLICATION = 'config.asgi.application'

# Channels (for WebSocket support)
INSTALLED_APPS += ['channels']

# Cache & Channel Layers Configuration
REDIS_URL = os.getenv('REDIS_URL', None)

if not DEBUG:
    # PRODUCTION: Redis is REQUIRED for WebSocket support and caching
    if not REDIS_URL:
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured(
            "REDIS_URL environment variable is required in production for WebSocket "
            "and caching support. Set REDIS_URL=redis://localhost:6379/0"
        )
    CACHES = {
        'default': {
            'BACKEND': 'django_redis.cache.RedisCache',
            'LOCATION': REDIS_URL,
            'OPTIONS': {
                'CLIENT_CLASS': 'django_redis.client.DefaultClient',
                'CONNECTION_POOL_KWARGS': {
                    'max_connections': 50,
                },
                'SOCKET_CONNECT_TIMEOUT': 5,
                'SOCKET_TIMEOUT': 5,
            }
        }
    }
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels_redis.core.RedisChannelLayer',
            'CONFIG': {
                "hosts": [REDIS_URL],
            },
        },
    }
elif REDIS_URL:
    # Development with Redis available
    CACHES = {
        'default': {
            'BACKEND': 'django_redis.cache.RedisCache',
            'LOCATION': REDIS_URL,
            'OPTIONS': {
                'CLIENT_CLASS': 'django_redis.client.DefaultClient',
                'CONNECTION_POOL_KWARGS': {
                    'max_connections': 20,
                },
            }
        }
    }
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels_redis.core.RedisChannelLayer',
            'CONFIG': {
                "hosts": [REDIS_URL],
            },
        },
    }
else:
    # Development without Redis: Use in-memory backends
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'unique-snowflake',
        }
    }
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels.layers.InMemoryChannelLayer',
        },
    }

# ============================================================================
# PRODUCTION SECURITY SETTINGS
# ============================================================================

# Cookie security settings (always set for both dev and prod)
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'

if not DEBUG:
    # HTTPS/SSL
    SECURE_SSL_REDIRECT = os.getenv('SECURE_SSL_REDIRECT', 'True') == 'True'
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

    # HSTS (HTTP Strict Transport Security)
    SECURE_HSTS_SECONDS = 31536000  # 1 year
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

    # Security Headers
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'

    # Proxy Headers
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

    # Referrer Policy
    SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'


# ============================================================================
# CELERY SETTINGS
# ============================================================================

# Celery Configuration
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
# Beat crontabs below are Eastern wall-clock times, DST-aware. This was 'UTC'
# until 2026-09-04, with crontabs written as UTC numbers and ET comments — the
# comments were only true in winter, so every "7 AM ET" task actually ran at
# 8 AM EDT all summer. Market-anchored schedules (the 4:30 PM stock fetch)
# especially need ET, because the close is defined in ET year-round.
# NOTE: changing this again requires deleting the celerybeat-schedule state
# file (/var/lib/goldventure/celerybeat-schedule since 2026-10-31) before
# restarting celery-beat, or stale last-run times can misfire.
CELERY_TIMEZONE = 'America/Toronto'
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 30 * 60  # 30 minutes max
CELERY_RESULT_EXPIRES = 3600  # 1 hour - most task results are consumed immediately

# CRITICAL: Task reliability settings to prevent task loss
CELERY_TASK_ACKS_LATE = True  # Acknowledge only after successful completion (prevents loss on worker crash)
CELERY_TASK_REJECT_ON_WORKER_LOST = True  # Requeue task if worker crashes/loses connection
CELERY_WORKER_PREFETCH_MULTIPLIER = 1  # Don't prefetch more than 1 task (prevents task hoarding)
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True  # Retry Redis connection on startup
CELERY_BROKER_CONNECTION_RETRY = True  # Keep retrying broker connection
CELERY_BROKER_CONNECTION_MAX_RETRIES = 10  # Max retries before giving up

# Redis redelivers a reserved-but-unacked message after visibility_timeout
# (default 3600s). The 7 AM batch staggers ~400 tasks at 10s intervals, so the
# tail carries countdowns past 3600s — those tasks were being redelivered and
# run twice while the originals still waited. Keep this comfortably above the
# longest countdown/ETA any dispatcher uses.
CELERY_BROKER_TRANSPORT_OPTIONS = {'visibility_timeout': 7200}  # 2 hours

# `manage.py test`: an in-memory broker and result backend. No test needs a
# worker, and on a machine without Redis every apply_async a test did not
# patch blocked ~100 s (the Redis result backend subscribes for the task's
# result and retries its connection 20 times): a run of 28 test modules on
# 2026-11-23 sat in those retries for minutes at a stretch, and time-budgeted
# code under test (JevBudget) spent its budget there. Only the test command
# takes this; workers, gunicorn and every other command keep Redis.
import sys as _sys  # noqa: E402

if len(_sys.argv) > 1 and _sys.argv[1] == 'test':
    CELERY_BROKER_URL = 'memory://'
    CELERY_RESULT_BACKEND = 'cache+memory://'
    # No test reaches Jev: a test that wants it sets TYPESAFE_API_KEY with
    # override_settings and mocks core.jev.ask. A key read from a local .env
    # let code paths a test did not mock call the real API (2026-12-08: the
    # body walk's weak-text check would have).
    TYPESAFE_API_KEY = ''

# ----------------------------------------------------------------------------
# Task routing — three queues, one dedicated worker each.
#
# Everything used to share a single queue, so the 7 AM daily batch (~400
# scrape_single_company_news_task, ~9 hours at concurrency 2) starved every
# other task behind it: on 2026-08-18 there were 26 health checks and 9 browser
# cleanups queued for hours, and onboarding a company meant waiting behind the
# whole batch.
#
#   scrape       bulk background crawling. Slow, browser-heavy, can run all day.
#   interactive  user-triggered onboarding/manual scrapes. Also browser-heavy,
#                but a person is waiting, so it must never queue behind `scrape`.
#   default      everything light: health checks, cleanups, price fetches,
#                emails, the Friday report. Must never be starved.
#
# Tasks NOT listed here fall through to CELERY_TASK_DEFAULT_QUEUE.
# Each queue needs its own worker with a DISTINCT -n node name; two workers
# sharing a node name produces DuplicateNodenameWarning and silently breaks
# `celery inspect` (that bug cost a day on 2026-08-14).
# ----------------------------------------------------------------------------
CELERY_TASK_DEFAULT_QUEUE = 'default'

CELERY_TASK_ROUTES = {
    # --- bulk crawling -------------------------------------------------------
    'core.tasks.scrape_all_companies_news_task':        {'queue': 'scrape'},
    'core.tasks.scrape_single_company_news_task':       {'queue': 'scrape'},
    'core.tasks.scrape_mining_news_task':               {'queue': 'scrape'},
    'core.tasks.auto_discover_and_process_documents_task': {'queue': 'scrape'},
    'core.tasks.hunt_technical_reports_task':           {'queue': 'scrape'},
    'core.tasks.verify_overnight_technical_ingestions_task': {'queue': 'default'},
    'core.tasks.jev_release_type_catchup_task':         {'queue': 'default'},
    'core.tasks.drill_opening_catchup_task':            {'queue': 'default'},
    'core.tasks.reconcile_chroma_index_task':           {'queue': 'scrape'},
    'core.tasks.backfill_document_dates_task':          {'queue': 'scrape'},
    'core.tasks.process_company_news_for_rag_task':     {'queue': 'scrape'},
    'core.tasks.embed_recent_news_for_rag_task':        {'queue': 'scrape'},
    # Release bodies (core/tasks_news_bodies.py): a fetch per new release
    # with a browser fallback, and the nightly sweep. Browser slots and the
    # embedding function both live on the scrape worker.
    'core.tasks_news_bodies.fetch_release_body_task':          {'queue': 'scrape'},
    'core.tasks_news_bodies.fetch_missing_release_bodies_task': {'queue': 'scrape'},
    'core.tasks_news_bodies.refresh_chunk_sources_task':        {'queue': 'scrape'},
    'core.tasks_news_bodies.embed_stored_bodies_task':          {'queue': 'scrape'},
    # Resource and study figures from technical reports (core/tasks_resources.py):
    # a few Claude calls a night, no browser and no embedding.
    'core.tasks_resources.extract_resources_nightly_task':      {'queue': 'scrape'},
    # Runs the news crawler over 12 months for a dozen companies a day.
    'core.tasks_news_health.check_news_crawl_health_task':      {'queue': 'scrape'},
    # The Adjective Assay's sweep (core/adjective_assay.py): regex over
    # stored text, no network, a few seconds every 30 minutes.
    'core.tasks_assay.score_releases_task':                     {'queue': 'default'},
    # Phrase of the Week's Friday draft (core/tasks_phrase.py): five saved
    # queries, about 5 s, and one notice to the editor.
    'core.tasks_phrase.draft_phrase_of_the_week_task':          {'queue': 'default'},
    # The Unimpressed mark (core/terms_mark.py): every live equity round's
    # terms read again from the database, about 10 s an hour.
    'core.tasks_terms_mark.refresh_terms_marks_task':           {'queue': 'default'},
    # The IndexNow sitemap sweep (core/tasks_indexnow.py): one sitemap read
    # and one POST an hour.
    'core.tasks_indexnow.indexnow_sitemap_changes_task':        {'queue': 'default'},
    # The weekly project location check (core/project_locations.py): every
    # company's releases read once, about five minutes, no model call.
    'core.tasks_project_locations.verify_project_locations_task': {'queue': 'default'},
    # The weekly read of each company's US trading symbol from its stored
    # releases (core/us_listing.py): regular expressions only, about a minute.
    'core.tasks_us_listing.refresh_us_symbols_task':            {'queue': 'default'},
    # The weekly read of the links on the site's own pages (core/link_check.py):
    # about 150 pages and under a thousand links, one request at a time.
    'core.tasks_link_check.check_page_links_task':              {'queue': 'default'},
    # The monthly financing report's freeze (core/financing_month.py): a few
    # hundred rows read on the month's first trading day, nothing on others.
    'core.tasks_financing_month.monthly_financing_report_task': {'queue': 'default'},
    # Weekly list of wire releases not on file (core/wire_watch.py): one TMX
    # request per company, 1.2 s apart, about 8 minutes.
    'core.tasks_wire_watch.wire_watch_weekly_task':             {'queue': 'scrape'},
    # Service and dealer directory (core/tasks_services.py). The mention
    # extractor is regex over stored text, no network. An onboarding from a
    # website URL is plain HTTP plus one Claude call; the admin view sends a
    # single URL to `interactive` and a pasted list to `scrape` (apply_async
    # queue=), and a site that needs Chromium re-queues itself on `scrape`.
    'core.tasks_services.extract_service_mentions_task':       {'queue': 'default'},
    'core.tasks_services.onboard_service_provider_task':       {'queue': 'interactive'},
    # A firm's own posts: plain HTTP and a feed mostly, the issuer crawler's
    # browser as the last fallback, so the scrape worker.
    'core.tasks_services.crawl_service_releases_task':         {'queue': 'scrape'},
    'core.tasks_services.refresh_service_releases_task':       {'queue': 'scrape'},
    # The /advertise audience snapshot: four GA4 reports and some counts. On
    # default, whose unit loads ga4.env.
    'core.tasks_advertising.refresh_audience_snapshot_task':   {'queue': 'default'},
    # Nightly financing hygiene and the weekly Socrates quality mail: small
    # queries and a few Claude reads, no browser.
    'core.tasks_financing_hygiene.financing_hygiene_task':      {'queue': 'default'},
    'core.tasks_socrates.socrates_quality_report_task':         {'queue': 'default'},
    # What readers ask Socrates (core/tasks_reader_questions.py): two mails,
    # the nightly cases and Monday's proposals. Database reads and a few
    # Claude calls; no embedding stack.
    'core.tasks_reader_questions.notify_company_request_task':  {'queue': 'default'},
    'core.tasks_reader_questions.notify_request_watchers_task': {'queue': 'default'},
    'core.tasks_reader_questions.reader_cases_task':            {'queue': 'default'},
    'core.tasks_reader_questions.reader_proposals_task':        {'queue': 'default'},
    # The one-time note about Socrates to two-day-old accounts that have not
    # asked (core/socrates_emails.py): a query and a few SendGrid calls.
    'core.tasks_socrates.send_first_question_notes_task':       {'queue': 'default'},
    # The reminder a reader at the daily cap asked for (core/socrates_cap.py):
    # a query and, most days, no send at all.
    'core.tasks_socrates.send_cap_reminders_task':              {'queue': 'default'},
    # "Ask this every Saturday": real Socrates answers, whose tools can build
    # the RAG manager (~780MB with torch), which does not fit under
    # celery-worker's 850M MemoryMax. Same reason as import_guides below.
    'core.tasks_socrates.run_recurring_socrates_questions_task': {'queue': 'scrape'},
    # Batches API calls and a poll loop; no browser, so it must not queue
    # behind the morning crawl.
    'core.tasks.summarize_news_releases_task':          {'queue': 'default'},
    'core.tasks.store_company_profile_in_rag_task':     {'queue': 'scrape'},
    # Builds a RAGManager in the worker (voyageai -> transformers -> torch,
    # ~780MB measured 2026-09-04), which does not fit under celery-worker's
    # 850M MemoryMax. It runs at 03:40, when the scrape queue is idle.
    'core.tasks.import_guides_task':                    {'queue': 'scrape'},
    # Financial-document pipeline (core/tasks_financials.py). The hunt is a
    # crawl4ai browser crawl; finalize builds a RAGManager for its ChromaDB
    # upsert, which is the same ~780MB import that keeps import_guides off
    # the 850M default worker.
    'core.tasks_financials.hunt_financial_documents_task':     {'queue': 'scrape'},
    'core.tasks_financials.finalize_financial_documents_task': {'queue': 'scrape'},
    # Information circulars (core/tasks_circulars.py): the same browser
    # crawl and the same RAGManager import at finalize as the financial pair.
    'core.tasks_circulars.hunt_information_circulars_task':     {'queue': 'scrape'},
    'core.tasks_circulars.finalize_information_circulars_task': {'queue': 'scrape'},
    # Insider-activity fetch (core/tasks_insiders.py): ~200 small JSON
    # requests to TMX Money, no browser, so the default worker carries it.
    'core.tasks_insiders.fetch_insider_filings_task':          {'queue': 'default'},
    # Share counts from the exchange (core/tasks_share_counts.py): ~370
    # small JSON requests to TMX Money, weekly.
    'core.tasks_share_counts.refresh_share_counts_task':       {'queue': 'default'},
    # Management tab (core/tasks_management.py): a crawl4ai browser crawl of
    # each company's team pages plus one Claude call when they changed.
    'core.tasks_management.refresh_management_task':           {'queue': 'scrape'},
    # The one-company read onboarding queues a minute after the save: nobody
    # waits on it, and on `interactive` its browser shared the 900M cgroup
    # with the onboarding's own news crawl.
    'core.tasks_management.scrape_company_management_task':    {'queue': 'scrape'},
    # JMI indexes (core/tasks_indexes.py): a query batch over stored closes,
    # no network, chained behind the price fetch.
    'core.tasks_indexes.calculate_indexes_task':               {'queue': 'default'},
    'core.tasks_indexes.retry_held_indexes_task':              {'queue': 'default'},
    'core.tasks_indexes.propose_reconstitution_task':          {'queue': 'default'},
    'core.tasks_indexes.apply_reconstitution_task':            {'queue': 'default'},
    'core.tasks_indexes.post_index_week_to_x_task':            {'queue': 'default'},
    # Daily watchlist alerts digest (core/tasks_alerts.py): queries and
    # SendGrid calls, no browser.
    'core.tasks_alerts.send_watchlist_alerts_task':            {'queue': 'default'},
    # Data-export abuse alerts (core/tasks_exports.py): one mail, off the request.
    'core.tasks_exports.send_export_alert_task':               {'queue': 'default'},

    # --- user-triggered, someone is watching a spinner ------------------------
    # scrape_company_news_task is dispatched from the onboarding views AND from
    # inside scrape_and_save_company_task, so both paths stay interactive.
    'core.tasks.scrape_and_save_company_task':          {'queue': 'interactive'},
    'core.tasks.scrape_company_website_task':           {'queue': 'interactive'},
    'core.tasks.scrape_company_news_task':              {'queue': 'interactive'},
    # Per-company backfill after onboarding (core/tasks_onboarding.py): a few
    # HTTP calls and queries inline, the crawls dispatched to their own queues.
    'core.tasks_onboarding.backfill_company_task':      {'queue': 'interactive'},
    # An inline-svg header logo rendered in Chromium (core/company_logo_render.py).
    'core.tasks_onboarding.render_company_logo_task':   {'queue': 'scrape'},
}

# Celery Beat Schedule - Periodic Tasks
from celery.schedules import crontab

CELERY_BEAT_SCHEDULE = {
    # Verify every external credential still works, and email if one does not.
    # These all fail SILENTLY: an expired DigitalOcean token stops GPU document
    # processing with nothing but 401s in a log, a dead Anthropic key drops paid
    # subscribers to the templated briefing because _generate_ai_briefing()
    # swallows every exception, and a revoked SendGrid key still satisfies
    # is_configured(), which only inspects the 'SG.' prefix. It also confirms
    # every configured Stripe webhook secret still has an enabled endpoint --
    # the store endpoint was found unregistered on 2026-09-01, which meant a
    # customer could be charged and no order was ever created.
    # Mondays 07:15 ET (CELERY_TIMEZONE is America/Toronto, so this is a fixed
    # wall-clock time year-round — the old UTC-pinned 12:15 drifted between
    # 07:15 EST and 08:15 EDT).
    'check-credentials-weekly': {
        'task': 'core.tasks.check_credentials_task',
        'schedule': crontab(day_of_week=1, hour=7, minute=15),
    },

    # Warn early-access comp-grant holders before their access lapses. Comp
    # grants have no Stripe subscription, so nothing else would tell them.
    'notify-expiring-comp-grants': {
        'task': 'core.tasks.notify_expiring_comp_grants_task',
        'schedule': crontab(hour=9, minute=30),  # 9:30 AM ET
    },

    # The JWT blacklist app records every refresh token issued and every one
    # rotated out; rows past their 3-day lifetime are dead weight. Sundays
    # 05:10 ET, default queue.
    'flush-expired-jwt-tokens': {
        'task': 'core.tasks.flush_expired_tokens_task',
        'schedule': crontab(day_of_week=0, hour=5, minute=10),
    },

    # Refresh the assistant's copy of the educational guides (Guide table +
    # guide_chunks). frontend/deploy.sh already runs this after each deploy;
    # this catches deploys that bypassed the script. Guides whose text hash
    # is unchanged cost nothing, so a nightly run is 14 page fetches.
    'import-guides-daily': {
        'task': 'core.tasks.import_guides_task',
        'schedule': crontab(hour=3, minute=40),  # 3:40 AM ET
    },

    # Scrape Kitco metals prices twice daily (9 AM and 4 PM ET)
    'scrape-metals-prices-morning': {
        'task': 'core.tasks.scrape_metals_prices_task',
        'schedule': crontab(hour=9, minute=0),  # 9 AM ET
    },
    'scrape-metals-prices-afternoon': {
        'task': 'core.tasks.scrape_metals_prices_task',
        'schedule': crontab(hour=16, minute=0),  # 4 PM ET
    },
    # Fetch stock prices daily after market close (4:30 PM ET) on weekdays.
    # The market close is defined in ET year-round, so this schedule must be
    # too — the old UTC pin ran it at 5:30 PM EDT all summer.
    'fetch-stock-prices-daily': {
        'task': 'core.tasks.fetch_stock_prices_task',
        'schedule': crontab(hour=16, minute=30, day_of_week='mon-fri'),  # 4:30 PM ET, Mon-Fri
    },

    # JMI indexes (core/tasks_indexes.py). The daily calculation is not
    # scheduled: fetch_stock_prices_task dispatches it when the closes are
    # in. These three are the retry and the quarterly review.
    'indexes-retry-held': {
        'task': 'core.tasks_indexes.retry_held_indexes_task',
        'schedule': crontab(hour=18, minute=0, day_of_week='mon-fri'),  # 6:00 PM ET, Mon-Fri
    },
    'indexes-propose-reconstitution': {
        'task': 'core.tasks_indexes.propose_reconstitution_task',
        # Second Friday of Mar/Jun/Sep/Dec after the close
        'schedule': crontab(hour=18, minute=30, day_of_week=5, day_of_month='8-14', month_of_year='3,6,9,12'),
    },
    'indexes-apply-reconstitution': {
        'task': 'core.tasks_indexes.apply_reconstitution_task',
        # Third Friday of Mar/Jun/Sep/Dec after the close and the day's calculation
        'schedule': crontab(hour=18, minute=45, day_of_week=5, day_of_month='15-21', month_of_year='3,6,9,12'),
    },
    # Monday 8:30 AM ET: what moved the master index over the week, on X.
    # A scheduled run posts only while X_INDEX_AUTOPOST_ENABLED is on.
    'indexes-week-x-post': {
        'task': 'core.tasks_indexes.post_index_week_to_x_task',
        'schedule': crontab(hour=8, minute=30, day_of_week=1),
        'kwargs': {'scheduled': True},
    },

    # Fetch base / critical metals prices (copper from Yahoo Finance) after the
    # COMEX copper close — 5:30 PM ET, weekdays.
    'fetch-base-metals-prices-daily': {
        'task': 'core.tasks.fetch_base_metals_prices_task',
        'schedule': crontab(hour=17, minute=30, day_of_week='mon-fri'),  # 5:30 PM ET, Mon-Fri
    },

    # Auto-discover and process documents.
    #
    # No document_types kwarg. It used to read
    # ['ni43101', 'news_release', 'presentation'] and was applied ahead of the
    # task's own priority filter, so the two contradicted each other: this list
    # dropped 'pea' outright, while the priority filter dropped 'news_release'
    # anyway. The priority filter is the more specific of the two — it keeps the
    # most recent of each technical-report subtype and the most recent
    # presentation, and skips news releases (handled by the news scrapers) and
    # financial statements — so it is left to do the filtering alone.
    #
    # limit is deliberately modest. This entry is for ongoing maintenance, not
    # for catching up: each company is a depth-2 browser crawl plus a technical-
    # documents sweep on the `scrape` queue at concurrency 2, and everything it
    # discovers becomes a DocumentProcessingJob that boots a GPU droplet at
    # ~$1.57/hr. Bulk backfill over the whole company list is a supervised batch
    # run, not something to let a weekly cron drift into.
    # Weekly discovery was replaced by 'auto-discover-documents-daily' below
    # (2026-09-04): same machinery, small daily bites chained behind the
    # nightly hunter instead of one large weekly run. See that entry for the
    # reasoning; the three flaws that kept the weekly version disabled
    # (no rotation, CPU-side processing, no gates) are all fixed in the task.

    # Hunt for the technical report each pending NewsReportFlag refers to.
    # A flag marks a news release whose title mentions a report; the report is a
    # separate document on the company's site, so this searches for it and either
    # auto-queues a high-confidence match or leaves a ranked shortlist to review.
    #
    # Daily rather than weekly because NI 43-101 s.4.2 gives issuers 45 days from
    # announcing results to file, so a report can appear on any given day. The
    # per-flag backoff in the task (1, 3, 7, 14, 21, 30 days) stops a daily
    # schedule from re-crawling the same site every night. 4 AM ET is clear of
    # both the 2 AM Monday discovery run and the 7 AM news batch on this queue.
    # Re-enabled 2026-09-04 after three supervised batches. The last one — ten
    # companies, six auto-queues — produced zero wrong documents with the full
    # gate set live: score, project match, report-type match, negative-document
    # disqualifier, rejected-URL and failed-job guards, and a confirmed
    # Content-Length of at least MIN_AUTO_QUEUE_SIZE_MB. The earlier batches'
    # failure mode was never "found nothing"; it was announcement PDFs wearing
    # report-shaped names, and the size gate closes that structurally.
    # Everything below the auto-queue bar lands in /admin/news-flags-reports as
    # ranked candidates; everything queued shows its score and reasoning on
    # that page's Queue tab and is cancellable while pending.
    # The hunter also chains site-wide discovery (7 companies/night) the moment
    # it finishes, via chain_discovery_limit — deliberately NOT a separate cron.
    # A fixed 4:30 start could not guarantee discovery's gated finds share the
    # hunter's GPU droplet: a quiet hunt finishes early, the droplet
    # self-destroys after 5 idle minutes, and discovery pays a second hourly-
    # billed spin-up; a long hunt overlaps the cron and doubles the browser
    # load on the two-slot scrape queue. Chaining makes the ordering exact
    # every night. Discovery itself: least-recently-visited rotation via
    # Company.last_discovered_at (full roster ~every 8 weeks), every document
    # gated by check_discovered_document() (not announcement-shaped, confirmed
    # Content-Length >= the report floor), refusals logged with reasons, jobs
    # left pending for the GPU orchestrator.
    'hunt-technical-reports-daily': {
        'task': 'core.tasks.hunt_technical_reports_task',
        'schedule': crontab(hour=4, minute=0),  # 4 AM ET
        'kwargs': {
            'max_companies': 40,  # Ceiling on sites crawled per run
            # 7 -> 20 on 2026-09-16. Measured over the preceding 12 nights:
            # the hunter had run out of eligible flags (1 left), so discovery
            # was producing nearly every document — 46 auto-queued across 12
            # nights at 7 companies, ~0.55 per company — with 288 of 397
            # companies never visited. The chain was finishing by 04:25 and
            # the GPU droplet ran 12-25 min ($0.35-0.62). At 20 the chain
            # should end near 05:00 (scrape queue is idle until 07:00) and
            # the droplet run ~40 min, ~$1/night; the discovery task's
            # time_limit was raised to 2 h to match. Watch three nights before
            # going higher: 40 would push the chain toward 05:45.
            'chain_discovery_limit': 20,  # Companies for the chained discovery
        }
    },

    # Morning self-audit of whatever the night chain ingested. The pre-queue
    # gates judge a URL, a filename and a byte count; this reads what the
    # document says about itself once its text exists, and reverts short
    # documents that open like a news release (announce verb + ticker or
    # dateline, none of a report's own furniture) — job cancelled, flag
    # reopened with candidates, document and chunks removed. A genuine report
    # cannot trip it: report furniture vetoes, and documents over 50 chunks
    # are never touched.
    'verify-overnight-ingestions': {
        'task': 'core.tasks.verify_overnight_technical_ingestions_task',
        'schedule': crontab(hour=7, minute=0),  # 7 AM ET
    },
    # Releases stored without a Jev answer (outage, breaker open, or an
    # onboarding task over its call budget) get classified here; at most 300
    # a night, created in the last 14 days (core.tasks.jev_release_type_catchup_task).
    'jev-release-type-catchup': {
        'task': 'core.tasks.jev_release_type_catchup_task',
        'schedule': crontab(hour=5, minute=30),  # 5:30 AM ET
    },
    # Jev's headline-and-opening question for drill-typed releases the headline
    # question scored under the threshold (core.drill_opening): after the
    # 2:15 AM body sweep and the 5:30 catch-up that types new rows.
    'drill-opening-catchup': {
        'task': 'core.tasks.drill_opening_catchup_task',
        'schedule': crontab(hour=5, minute=50),  # 5:50 AM ET
    },

    # Scrape mining industry news 3 times daily (8 AM, 1 PM, 6 PM ET)
    'scrape-mining-news-morning': {
        'task': 'core.tasks.scrape_mining_news_task',
        'schedule': crontab(hour=8, minute=0),  # 8 AM ET
        # On the interactive queue: on `scrape` it waited behind the 7 AM
        # company crawl's ~400 tasks (2026-11-30: started 08:56). Interactive
        # is idle at that hour and already runs browser crawls (onboarding)
        # within its memory cap. The 1 PM and 6 PM runs stay on `scrape`.
        'options': {'queue': 'interactive'},
    },
    'scrape-mining-news-afternoon': {
        'task': 'core.tasks.scrape_mining_news_task',
        'schedule': crontab(hour=13, minute=0),  # 1 PM ET
    },
    'scrape-mining-news-evening': {
        'task': 'core.tasks.scrape_mining_news_task',
        'schedule': crontab(hour=18, minute=0),  # 6 PM ET
    },

    # Scrape news releases from ALL company websites daily (7 AM ET)
    # Runs Monday-Saturday only (no Sunday - markets closed, no news)
    'scrape-all-companies-news-daily': {
        'task': 'core.tasks.scrape_all_companies_news_task',
        'schedule': crontab(hour=7, minute=0, day_of_week='1-6'),  # 7 AM ET, Mon-Sat
    },

    # Cleanup stuck jobs every 30 minutes (was 15 - reduced to cut unnecessary DB polls)
    'cleanup-stuck-jobs': {
        'task': 'core.tasks.cleanup_stuck_jobs_task',
        'schedule': crontab(minute='*/30'),
    },

    # Cleanup orphaned browser processes every 15 minutes (was 10 - already checks age >10min)
    'cleanup-browser-processes': {
        'task': 'core.tasks.cleanup_browser_processes_task',
        'schedule': crontab(minute='*/15'),
    },

    # Reconcile PostgreSQL chunk rows against the ChromaDB index, hourly.
    # The document/news write path commits Postgres rows before embedding them,
    # with no shared transaction, so an embedding failure silently orphans them.
    #
    # This runs hourly rather than nightly because it is now the ONLY thing that
    # indexes GPU-processed documents: the GPU worker writes chunks to Postgres
    # and no longer embeds at all (it produced 384-dim vectors for a 1024-dim
    # Voyage collection, so every write failed). On the old nightly schedule a
    # document stayed unsearchable for up to a day, and a single GPU batch can
    # produce several thousand chunks — well past the old 2,000 cap, which
    # would have left a permanent backlog.
    # Financial filings (annual reports, quarterly statements, MD&A). The
    # hunt is calendar-driven: each company is revisited at its next NI
    # 51-102 filing deadline (see mcp_servers/financial_hunter.py). Starts
    # five minutes after the technical hunt so the two crawls run side by
    # side on the four-slot scrape queue and every job they queue lands on
    # ONE GPU droplet — a separate start time would pay a second hourly
    # spin-up. The run samples free memory / load / memory PSI before every
    # company and stops early if the box has no headroom (FINANCIAL_PIPELINE
    # below); each run's readings are in the financial_pipeline_runs table.
    'hunt-financial-documents-daily': {
        'task': 'core.tasks_financials.hunt_financial_documents_task',
        'schedule': crontab(hour=4, minute=5),  # 4:05 AM ET
    },
    # Picks up what the GPU finished: section classification, content audit,
    # canonical title/date, ChromaDB upsert with section metadata. Cheap when
    # idle (two queries); imports the embedding stack only with work to do.
    'finalize-financial-documents': {
        'task': 'core.tasks_financials.finalize_financial_documents_task',
        'schedule': crontab(minute='*/30'),
    },

    # Management information circulars (mcp_servers/circular_hunter.py).
    # Each company is visited ahead of its annual meeting, learned from the
    # circulars and the meeting-results releases on file, and the night after
    # a release names a special meeting or a circular. 04:10, after the two
    # hunts above, on the same scrape queue and under the same resource
    # guard. It catalogues every night but creates GPU jobs only on the GPU
    # batch days (CIRCULAR_PIPELINE['QUEUE_WEEKDAYS'], kept equal to the
    # orchestrator's GPU_BATCH_DAYS): a backlog queued on another night
    # would pass GPU_BATCH_MIN_PENDING and start a droplet of its own.
    # Off until CIRCULAR_PIPELINE_ENABLED=true (an explicit run still works).
    'hunt-information-circulars-daily': {
        'task': 'core.tasks_circulars.hunt_information_circulars_task',
        'schedule': crontab(hour=4, minute=10),  # 4:10 AM ET
    },
    # What the GPU finished: content audit, meeting facts, sections, ChromaDB.
    # At :15 and :45, off the financial finalize's :00 and :30: both import
    # the embedding stack on the scrape worker.
    'finalize-information-circulars': {
        'task': 'core.tasks_circulars.finalize_information_circulars_task',
        'schedule': crontab(minute='15,45'),
    },

    # SEDI insider filings via TMX Money, one request per listed company.
    # 9:30 PM ET: the day's filings (SEDI's deadline is 5 days after the
    # trade, most land the same afternoon) are on TMX by the evening.
    'fetch-insider-filings-daily': {
        'task': 'core.tasks_insiders.fetch_insider_filings_task',
        'schedule': crontab(hour=21, minute=30),  # 9:30 PM ET
    },

    # Share counts from the exchange's own figure (core/tasks_share_counts.py),
    # the input to the daily market cap and the index's review weights.
    # Saturday morning: the week's filings are on TMX, no fetch is running.
    'refresh-share-counts-weekly': {
        'task': 'core.tasks_share_counts.refresh_share_counts_task',
        'schedule': crontab(hour=7, minute=0, day_of_week='sat'),  # 7:00 AM ET Saturday
    },

    # Management and board members for the profile's Management tab. Each
    # company comes due about monthly (MANAGEMENT_PIPELINE below); a site
    # whose team page text is unchanged costs a page load and no Claude
    # call. 1:30 AM ET is the quietest hour on the scrape queue.
    'refresh-company-management-daily': {
        'task': 'core.tasks_management.refresh_management_task',
        'schedule': crontab(hour=1, minute=30),  # 1:30 AM ET
    },

    'reconcile-chroma-index-hourly': {
        'task': 'core.tasks.reconcile_chroma_index_task',
        'schedule': crontab(minute=20),
        'kwargs': {'repair_limit': 5000},
    },

    # Date documents the GPU worker ingested with document_date NULL. Runs ten
    # minutes before the Chroma reconcile so a document is dated before its
    # chunks are indexed, and is a no-op when nothing is undated.
    # Embed news from the last two weeks that has no vectors yet. Runs at
    # 3 AM ET, clear of the 7 AM scrape, because embedding an item means
    # fetching its article - neither scraper stores the body, and this is
    # the only thing that fills NewsRelease.full_text for new releases.
    #
    # Sized on production 2026-09-29 (b156). At 15 companies over 7 days it
    # fell behind: ~21 releases a day arrive from ~20 companies, and 147
    # companies (217 releases) had unembedded news from the last 14 days, so
    # a release whose company was not drawn in time aged out with no body.
    # The eleven runs 2026-09-18..29 took 184-499 s for 15 companies (median
    # ~16 s, worst 33 s a company; the 180 s is only the subprocess ceiling).
    #   - max_companies 70: at the worst night's pace plus ~5 s for the
    #     extra item a backlogged company carries, 70 x 38 s is ~44 min,
    #     inside this task's 3540 s soft limit; a typical night ~25 min.
    #     With 70 of 150-170 pending companies drawn at random a night, about
    #     98% of them are tried within a week, and a release gets several
    #     tries before it leaves the window.
    #     70 is a target, not the bound: 70 x the 180 s subprocess timeout
    #     would be 3.5 h. The task's time budget (NEWS_EMBED_* in
    #     core/tasks.py) starts a company only while its 180 s plus a 120 s
    #     reserve fits in the soft limit, so a night where every company
    #     times out stops after ~19 and leaves the rest to the next draw.
    #   - days 14: everything since the last full backfill (2026-09-15).
    #     Wider buys nothing: that backfill's re-run retried 3,543 older
    #     unembedded items and got text for 7, so they are dead links.
    #   - Memory is unchanged: companies run one at a time in one subprocess
    #     (torch + voyage, ~1-1.3 GB), the same peak as at 15, only held
    #     longer. The budget starts no company after ~03:54, so the last
    #     subprocess has ended by ~03:57 and none is left running - a hard
    #     kill would orphan it - when the 04:00 / 04:05 hunts start browsers
    #     in the same celery-scrape cgroup (MemoryMax 4800M). 9.0 of 16 GB
    #     was available at 06:05.
    #   - Each release that gains a body is summarised at 4:30 (~$0.0085 at
    #     batch pricing), so the first nights add roughly $2.
    # Bodies first (2:15), vectors after (3:00). Since 2026-10-14 the scrape
    # paths fetch a body the moment a release is stored, so the sweep is
    # the safety net for broker hiccups and retryable outcomes, and the
    # embed run below mostly reads stored text, which is why its caps went
    # from 70 companies / 14 days to every company / 30 days.
    # A year, not 30 days: the 12-month backfill of 2026-10-14 left ~740
    # retryable rows (transient errors, empty shells, challenge pages) older
    # than a month that a 30-day window would never have revisited. Newest
    # first, 300 a night, so new releases always go before old retries.
    'fetch-missing-release-bodies': {
        'task': 'core.tasks_news_bodies.fetch_missing_release_bodies_task',
        'schedule': crontab(hour=2, minute=15),  # 2:15 AM ET
        # Every year since 2026-11-22, not the last one only: the releases
        # of 2022-2025 without a body (6,600 that day, most never tried)
        # are worked down at 300 due rows a night whatever becomes of a
        # backfill run by hand, newest first.
        'kwargs': {'days': 3650, 'limit': 300},
    },
    # Is each company's daily crawl still reading its site? A dozen
    # companies with no release stored in 30 days get the crawl over 12
    # months (nothing stored) and a comparison with the rows on file
    # (core/news_crawl_health.py). After the 7 AM crawl has drained.
    'check-news-crawl-health': {
        'task': 'core.tasks_news_health.check_news_crawl_health_task',
        'schedule': crontab(hour=10, minute=30),  # 10:30 AM ET
    },
    # Wire releases not on file, the week ending two days ago, mailed to the
    # report recipients (core/wire_watch.py; the owner's choice of 2026-12-02).
    'wire-watch-weekly': {
        'task': 'core.tasks_wire_watch.wire_watch_weekly_task',
        'schedule': crontab(day_of_week=1, hour=6, minute=30),  # Monday 6:30 AM ET
    },
    # Service and dealer mentions (core/service_mentions.py) in the last few
    # days' releases and in every body fetched in the last 30 hours, however
    # old the release: regex only, seconds. Idempotent.
    'extract-service-mentions-nightly': {
        'task': 'core.tasks_services.extract_service_mentions_task',
        'schedule': crontab(hour=2, minute=50),  # 2:50 AM ET
        'kwargs': {'days': 3, 'recent_body_hours': 30},
    },
    # Service firms' own posts (core/service_releases.py): the 40 least
    # recently checked, Sunday morning when the scrape queue is quiet.
    # The /advertise media kit's audience figures for the month just ended
    # (core/advertising.py), frozen so the page quotes one set all month.
    'refresh-audience-snapshot-monthly': {
        'task': 'core.tasks_advertising.refresh_audience_snapshot_task',
        'schedule': crontab(day_of_month=1, hour=5, minute=20),  # 1st, 5:20 AM ET
    },
    'refresh-service-releases-weekly': {
        'task': 'core.tasks_services.refresh_service_releases_task',
        'schedule': crontab(day_of_week=0, hour=6, minute=30),  # Sunday 6:30 AM ET
    },
    'embed-recent-news-daily': {
        'task': 'core.tasks.embed_recent_news_for_rag_task',
        'schedule': crontab(hour=3, minute=0),  # 3 AM ET
        'kwargs': {'days': 30, 'max_companies': 400, 'limit_per_company': 20},
    },
    # Releases whose text was stored with no vectors, whatever their date
    # (core/news_bodies.embed_stored_bodies, 2026-11-30): the financing
    # auto-fill stores bodies and embeds nothing, and the run above reaches
    # only its 30 days. From the stored text, so no fetch; after the 3 AM
    # run, before the 4 AM hunts.
    'embed-stored-bodies-daily': {
        'task': 'core.tasks_news_bodies.embed_stored_bodies_task',
        'schedule': crontab(hour=3, minute=50),  # 3:50 AM ET
    },
    # Resource and economic-study figures from the technical reports no one has read for
    # them yet (core/tasks_resources.py, 2026-12-06): `RESOURCE_EXTRACT_NIGHTLY` reports
    # a night (12 by default, about US$0.20 each), newest first. After the 2 AM / 3 AM
    # embeds, before the 3:50 AM stored-body embed and the 4 AM hunts.
    'extract-resources-nightly': {
        'task': 'core.tasks_resources.extract_resources_nightly_task',
        'schedule': crontab(hour=3, minute=20),  # 3:20 AM ET
    },
    # The Adjective Assay (core/adjective_assay.py): every release whose
    # text is new or was read again since it was scored. Off the :00 / :30
    # financial finalize and the :15 / :45 circular finalize.
    'adjective-assay-sweep': {
        'task': 'core.tasks_assay.score_releases_task',
        'schedule': crontab(minute='20,50'),
    },

    # Phrase of the Week (core/tasks_phrase.py): the draft at 6:00 AM Friday,
    # for the editor to publish before the 5:30 PM Snapshot. Never publishes.
    'phrase-of-the-week-draft': {
        'task': 'core.tasks_phrase.draft_phrase_of_the_week_task',
        'schedule': crontab(hour=6, minute=0, day_of_week=5),
    },

    # Reader Needs (core/reader_needs.py): each night the day's reader
    # questions are read (what the reader wanted, whether they got it) and
    # filed under needs; Monday 6:45 AM, ahead of the 7:30 quality mail
    # that carries them, at most three proposals. READER_NEEDS_AUTO=0 in
    # .env stops both.
    'reader-needs-cases': {
        'task': 'core.tasks_reader_questions.reader_cases_task',
        'schedule': crontab(hour=3, minute=20),
    },
    'reader-needs-proposals': {
        'task': 'core.tasks_reader_questions.reader_proposals_task',
        'schedule': crontab(hour=6, minute=45, day_of_week=1),
    },

    # The Unimpressed mark (core/terms_mark.py): hourly at :40, off the
    # Assay's :20 / :50 and the finalize tasks' :00 / :15 / :30 / :45.
    'terms-mark-sweep': {
        'task': 'core.tasks_terms_mark.refresh_terms_marks_task',
        'schedule': crontab(minute=40),
    },

    # IndexNow (core/tasks_indexnow.py): the sitemap addresses whose lastmod
    # changed since the last send, hourly at :35 (the owner's choice,
    # 2026-12-08). INDEXNOW_SITEMAP_SWEEP=0 in .env stops it.
    # Project locations (core/project_locations.py): each project's stored
    # province checked against the sentences that name the project; page
    # titles name it only when verified. Sundays 5:40 AM ET.
    'project-locations-weekly': {
        'task': 'core.tasks_project_locations.verify_project_locations_task',
        'schedule': crontab(day_of_week=0, hour=5, minute=40),
    },
    # US trading symbols (core/us_listing.py): the OTC or US exchange symbol
    # each company's own releases state beside its home ticker, shown on
    # profiles for US readers. Sundays 5:55 AM ET.
    # The monthly financing report (core/financing_month.py): the month
    # before is counted and frozen on the month's first trading day (the task
    # returns at once on any other day), 6:20 AM ET, and ADMIN_EMAIL gets
    # the figures and the press note as a draft.
    'monthly-financing-report': {
        'task': 'core.tasks_financing_month.monthly_financing_report_task',
        'schedule': crontab(hour=6, minute=20, day_of_month='1-7'),
    },
    'us-symbols-weekly': {
        'task': 'core.tasks_us_listing.refresh_us_symbols_task',
        'schedule': crontab(day_of_week=0, hour=5, minute=55),
    },
    # Every internal link on the hand-written pages asked for once
    # (core/link_check.py); ADMIN_EMAIL hears only of a broken one.
    'page-links-weekly': {
        'task': 'core.tasks_link_check.check_page_links_task',
        'schedule': crontab(day_of_week=0, hour=6, minute=5),
    },

    'indexnow-sitemap-sweep': {
        'task': 'core.tasks_indexnow.indexnow_sitemap_changes_task',
        'schedule': crontab(minute=35),
    },

    # AI summaries for releases whose body the 3 AM task just fetched. Submit
    # at 4:30, wait up to 45 min; a slow batch is applied by the 6:30 run so
    # the pages (revalidate 30 min) carry it before the working day.
    'summarize-news-releases-daily': {
        'task': 'core.tasks.summarize_news_releases_task',
        'schedule': crontab(hour=4, minute=30),  # 4:30 AM ET
        'kwargs': {'submit': True},
    },
    'summarize-news-releases-apply': {
        'task': 'core.tasks.summarize_news_releases_task',
        'schedule': crontab(hour=6, minute=30),  # 6:30 AM ET
        'kwargs': {'submit': False},
    },

    'backfill-document-dates-hourly': {
        'task': 'core.tasks.backfill_document_dates_task',
        'schedule': crontab(minute=10),
    },

    # Worker health check every 5 minutes
    'celery-worker-health-check': {
        'task': 'core.tasks.celery_worker_health_check_task',
        'schedule': crontab(minute='*/5'),
    },

    # Weekly watchlist briefing email to opted-in users. Saturday since
    # 2026-11-03 (was Monday): the trading week is complete, and 8 AM is
    # after the 7 AM share-count refresh and the 6 AM Socrates re-ask.
    'send-weekly-briefings': {
        'task': 'core.tasks.send_weekly_briefings_task',
        'schedule': crontab(hour=8, minute=0, day_of_week=6),  # Sat 8 AM ET
    },
    # Daily watchlist alerts digest to opted-in users (core/tasks_alerts.py).
    # After the 4:30 PM price fetch and the 6 PM index retry, so the day's
    # closes are in; every day, since releases and filings land on weekends
    # too (a reader with nothing new gets no email).
    'send-watchlist-alerts-daily': {
        'task': 'core.tasks_alerts.send_watchlist_alerts_task',
        'schedule': crontab(hour=18, minute=15),  # 6:15 PM ET daily
    },
    # "Ask this every Saturday" (core/tasks_socrates.py): each recurring
    # dialogue's first question asked again, two hours before the briefing
    # email above carries the answers. Stops itself by 6:50, before the
    # 7 AM company-news scrape takes the same queue.
    'socrates-recurring-questions': {
        'task': 'core.tasks_socrates.run_recurring_socrates_questions_task',
        'schedule': crontab(hour=6, minute=0, day_of_week=6),  # Sat 6 AM ET
    },
    # What Ask Socrates did last week: answers, wall time, rounds, tools that
    # found nothing, the answers that said "no data", repeated questions.
    # core/socrates_quality.py; mailed to the superusers.
    'socrates-quality-report': {
        'task': 'core.tasks_socrates.socrates_quality_report_task',
        'schedule': crontab(hour=7, minute=30, day_of_week=1),  # Mon 7:30 AM ET
    },
    # One note about Socrates, two days after sign-up, to an account that
    # has not asked him anything (core/socrates_emails.py). Mid-morning, so
    # it is read with the day ahead; sent once per account.
    'socrates-first-question-notes': {
        'task': 'core.tasks_socrates.send_first_question_notes_task',
        'schedule': crontab(hour=10, minute=15),  # 10:15 AM ET daily
    },
    # "Your questions are back": the one email a reader who used the day's
    # three asked for from the cap screen (core/socrates_cap.py). The time is
    # what that screen and the email state: socrates_cap.REMINDER_TIME.
    'socrates-cap-reminders': {
        'task': 'core.tasks_socrates.send_cap_reminders_task',
        'schedule': crontab(hour=7, minute=30),  # 7:30 AM ET daily
    },
    # Financing hygiene (core/tasks_financing_hygiene.py): link early-step
    # flags of closed rounds, flag missing closings, reopen confirmed flags
    # that produced no record, count rounds with gaps. After the day's
    # scrape, flags and extractions have settled.
    'financing-hygiene-nightly': {
        'task': 'core.tasks_financing_hygiene.financing_hygiene_task',
        'schedule': crontab(hour=23, minute=30),  # 11:30 PM ET
    },

    # Weekly industry report — Friday 5:30 PM ET
    # Runs after fetch_stock_prices_task (4:30 PM ET) so Friday's stock closes
    # exist. Co-runs with fetch_base_metals_prices_daily at 5:30 PM — if that
    # race causes Friday's base-metal row to be missed, the report falls back
    # to Thursday's close for those metals.
    'generate-weekly-industry-report': {
        'task': 'core.tasks.generate_weekly_industry_report_task',
        'schedule': crontab(hour=17, minute=30, day_of_week=5),  # Fri 5:30 PM ET
    },

}

# ============================================================================
# LOGGING
# ============================================================================

# ----------------------------------------------------------------------------
# Financial-document pipeline (core/tasks_financials.py)
#
# Sized for the 8 vCPU / 16 GB droplet (resized 2026-09-16). Resource floors
# are read by core/resource_guard.py before every company the nightly hunt
# visits; throughput caps bound the crawl and the GPU bill per night.
# ----------------------------------------------------------------------------
FINANCIAL_PIPELINE = {
    'ENABLED': os.environ.get('FINANCIAL_PIPELINE_ENABLED', 'true').lower() == 'true',
    # Throughput
    'MAX_COMPANIES_PER_RUN': int(os.environ.get('FINANCIAL_MAX_COMPANIES_PER_RUN', '30')),
    # Raised from 60/8 on 2026-09-27. At the old caps the hunt queued 60
    # documents a night while cataloguing several hundred, so the backlog only
    # grew: 1,731 rows sat in 'discovered', every one of them eligible. A
    # document is 10-18s of droplet time, so 250 is about an hour a night
    # (~$1.60) and drains what is outstanding in a week. Once drained the caps
    # stop mattering — 103 companies filing quarterly is 2-3 documents a night.
    'MAX_QUEUE_PER_RUN': int(os.environ.get('FINANCIAL_MAX_QUEUE_PER_RUN', '250')),
    'MAX_QUEUE_PER_COMPANY': int(os.environ.get('FINANCIAL_MAX_QUEUE_PER_COMPANY', '25')),
    # GPU jobs are created on these Toronto weekdays only (Monday 0); the other
    # nights catalogue, and the next queue night queues their rows
    # (2026-12-09). Keep equal to gpu_orchestrator.env's GPU_BATCH_DAYS, as
    # CIRCULAR_QUEUE_WEEKDAYS is.
    'QUEUE_WEEKDAYS': [int(d) for d in os.environ.get('FINANCIAL_QUEUE_WEEKDAYS', '0,2,4').split(',')
                       if d.strip().isdigit()],
    'BACKFILL_YEARS': 3,
    'QUEUE_KINDS': ['annual_fs', 'interim_fs', 'annual_mda', 'interim_mda', 'annual_report'],
    'CHROMA_BATCH': 100,
    # Resource floors (core/resource_guard.py)
    'MIN_FREE_MEMORY_MB': int(os.environ.get('FINANCIAL_MIN_FREE_MEMORY_MB', '2500')),
    'MAX_LOAD_PER_CPU': 0.9,
    'MAX_MEMORY_PSI_SOME_AVG60': 20.0,
    'RESOURCE_WAIT_MAX_S': 180,
    'RESOURCE_WAIT_POLL_S': 15,
}

# ----------------------------------------------------------------------------
# Information-circular pipeline (core/tasks_circulars.py)
#
# The resource floors are FINANCIAL_PIPELINE's (core/resource_guard.py reads
# them for both hunts). Off by default: switched on once the first dry run has
# been read (CIRCULAR_PIPELINE_ENABLED=true in .env).
# ----------------------------------------------------------------------------
CIRCULAR_PIPELINE = {
    'ENABLED': os.environ.get('CIRCULAR_PIPELINE_ENABLED', 'false').lower() == 'true',
    # About 20 companies a night: the first sweep of ~420 takes three weeks,
    # and a steady-state night is a handful (four or five visits a company a
    # year, most of them in the spring).
    'MAX_COMPANIES_PER_RUN': int(os.environ.get('CIRCULAR_MAX_COMPANIES_PER_RUN', '20')),
    # GPU jobs created per queue day, and per company.
    'MAX_QUEUE_PER_RUN': int(os.environ.get('CIRCULAR_MAX_QUEUE_PER_RUN', '60')),
    'MAX_QUEUE_PER_COMPANY': 4,
    # Circulars whose meeting fell within this many years are queued; the
    # older ones are catalogued as archived (circular_hunter.BACKFILL_YEARS).
    'BACKFILL_YEARS': 2,
    # Toronto weekdays (Monday 0) on which the hunt creates GPU jobs. Keep
    # equal to the orchestrator's GPU_BATCH_DAYS (gpu_orchestrator.env).
    'QUEUE_WEEKDAYS': [int(d) for d in os.environ.get('CIRCULAR_QUEUE_WEEKDAYS', '0,2,4').split(',')
                       if d.strip().isdigit()],
    # How far back the hunt reads releases for a special meeting or a circular.
    'TRIGGER_LOOKBACK_DAYS': 3,
    'CHROMA_BATCH': 100,
}

# ----------------------------------------------------------------------------
# Insider-activity pipeline (core/tasks_insiders.py) — SEDI filings via the
# TMX Money GraphQL endpoint. Read by pipeline_config().
# ----------------------------------------------------------------------------
# Only the environment-driven knobs live here; every other default (history
# windows, request pacing, recheck intervals) is DEFAULT_CONFIG in
# core/tasks_insiders.py, next to the reasoning, and merges under these.
INSIDER_PIPELINE = {
    'ENABLED': os.environ.get('INSIDER_PIPELINE_ENABLED', 'true').lower() == 'true',
    'MAX_COMPANIES_PER_RUN': int(os.environ.get('INSIDER_MAX_COMPANIES_PER_RUN', '600')),
}

# ----------------------------------------------------------------------------
# Management tab (core/tasks_management.py). Environment knobs only; the
# schedule defaults are DEFAULT_CONFIG there. Claude Sonnet 5.5 reads each
# changed team page: $0.013-0.058 a company, $0.032 mean, over 12 measured
# on 2026-09-30 (list prices).
# ----------------------------------------------------------------------------
MANAGEMENT_PIPELINE = {
    'ENABLED': os.environ.get('MANAGEMENT_PIPELINE_ENABLED', 'true').lower() == 'true',
    'MAX_COMPANIES_PER_RUN': int(os.environ.get('MANAGEMENT_MAX_COMPANIES_PER_RUN', '40')),
}
MANAGEMENT_EXTRACTION_MODEL = os.environ.get('MANAGEMENT_EXTRACTION_MODEL', 'claude-sonnet-5-5')

# ----------------------------------------------------------------------------
# Scraper egress proxy (mcp_servers/egress_proxy.py). A paid residential /
# ISP proxy for the handful of company sites that refuse the droplet's
# datacenter IP outright: SiteGround's `sg-captcha: challenge` stub (Golden
# Cariboo, Gold X2, Lafleur, Liberty Gold) and pair Networks never opening
# 443 to us (Solitario). Format `http://user:pass@host:port`. Empty (the
# default, nothing bought yet) means nothing is proxied. Even when set it is
# used only for companies with Company.use_egress_proxy ticked in the admin;
# every other company keeps the direct route. Approved 2026-10-10.
# ----------------------------------------------------------------------------
SCRAPER_EGRESS_PROXY_URL = os.environ.get('SCRAPER_EGRESS_PROXY_URL', '').strip()
# Spread proxied companies over this many ports above the URL's (one exit
# address per company per Toronto day: egress_proxy.spread_port). 0 or 1 =
# every company on the URL's own port. DataImpulse residential since
# 2026-11-14: sticky ports 10000-20000, the server sets 1000.
SCRAPER_EGRESS_PROXY_PORT_SPREAD = int(os.environ.get('SCRAPER_EGRESS_PROXY_PORT_SPREAD', '0') or 0)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{asctime} {levelname} {name} {message}',
            'style': '{',
        },
        'json': {
            'format': '{asctime} {levelname} {name} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'celery_file': {
            'class': 'logging.FileHandler',
            'filename': '/var/log/celery-worker.log' if not DEBUG else 'celery-worker.log',
            'formatter': 'verbose',
        },
    },
    'loggers': {
        'core': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'celery': {
            'handlers': ['console', 'celery_file'] if not DEBUG else ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'mcp_servers': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
    },
}

