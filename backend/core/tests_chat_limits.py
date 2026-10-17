"""The Socrates chat cap: three a day on the free tier, beta or not.

Owner's decision of 2026-10-17: registration is the gate, the free tier is
three questions a day for everyone, and the paid tier is switched on only
when demand for more appears. The free beta's Prospector override therefore
unlocks tools and financings but never the chat cap; only a Stripe-backed
plan or a superuser gets its tier's limit.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.entitlements import CHAT_LIMITS, chat_limit_for
from core.models import PlatformSubscription
from core.views import ai_chat

User = get_user_model()


class ChatLimitForTests(TestCase):
    def setUp(self):
        self.free = User.objects.create_user(username="free", email="free@x.test", password="x" * 16)
        self.comp = User.objects.create_user(username="comp", email="comp@x.test", password="x" * 16)
        PlatformSubscription.grant_free_month(self.comp)
        self.paid = User.objects.create_user(username="paid", email="paid@x.test", password="x" * 16)
        PlatformSubscription.objects.create(
            user=self.paid, tier="prospector", status="active", stripe_subscription_id="sub_live",
        )
        self.admin = User.objects.create_user(
            username="admin", email="admin@x.test", password="x" * 16, is_superuser=True,
        )

    def test_free_tier_is_three(self):
        self.assertEqual(CHAT_LIMITS["explorer"], 3)

    @override_settings(BETA_FREE_ACCESS=True)
    def test_beta_caps_everyone_but_paid_and_superusers(self):
        self.assertEqual(chat_limit_for(self.free), 3)
        self.assertEqual(chat_limit_for(self.comp), 3, "a comp grant is not a paid plan")
        self.assertEqual(chat_limit_for(self.paid), 0)
        self.assertEqual(chat_limit_for(self.admin), 0)
        # The override still makes the comp user Prospector everywhere else.
        self.assertEqual(self.comp.platform_subscription.effective_tier, "prospector")
        self.assertEqual(self.comp.platform_subscription.daily_chat_limit, 3)

    @override_settings(BETA_FREE_ACCESS=False)
    def test_outside_beta_the_grant_counts(self):
        self.assertEqual(chat_limit_for(self.free), 3)
        self.assertEqual(chat_limit_for(self.comp), 0)
        self.assertEqual(chat_limit_for(self.paid), 0)
        self.assertEqual(chat_limit_for(self.admin), 0)

    def test_anonymous_reads_as_free(self):
        self.assertEqual(chat_limit_for(None), 3)

    @override_settings(BETA_FREE_ACCESS=True)
    def test_usage_row_syncs_to_the_cap_in_beta(self):
        # A row-less beta user used to be synced to unlimited here.
        usage = ai_chat.get_or_create_ai_usage(self.free)
        self.assertEqual((usage.daily_message_limit, usage.daily_token_limit), (3, 0))
        usage = ai_chat.get_or_create_ai_usage(self.comp)
        self.assertEqual(usage.daily_message_limit, 3)
        usage = ai_chat.get_or_create_ai_usage(self.paid)
        self.assertEqual(usage.daily_message_limit, 0)

    @override_settings(BETA_FREE_ACCESS=True)
    def test_fourth_question_is_refused(self):
        usage = ai_chat.get_or_create_ai_usage(self.free)
        for _ in range(3):
            self.assertTrue(usage.can_send_message()[0])
            usage.record_usage(10)
        allowed, why = usage.can_send_message()
        self.assertFalse(allowed)
        self.assertIn("3 messages", why)


class SignupOfferTests(TestCase):
    @override_settings(BETA_FREE_ACCESS=True)
    def test_offer_states_the_beta_cap(self):
        r = APIClient().get("/api/platform/signup-offer/")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data["beta_free_access"])
        self.assertEqual(r.data["signup_chat_limit"], 3)
        self.assertEqual(r.data["fallback_chat_limit"], 3)

    @override_settings(BETA_FREE_ACCESS=False, WELCOME_FREE_MONTH_ENABLED=True)
    def test_offer_states_the_grant_outside_beta(self):
        r = APIClient().get("/api/platform/signup-offer/")
        self.assertEqual(r.data["signup_chat_limit"], 0)
