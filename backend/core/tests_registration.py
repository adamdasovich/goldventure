"""Registration without a username (2026-11-26).

The sign-up form asks for a name, an email and a password; the server builds
the public @handle from the name, never from the email address. A username
sent by an older page or a script is still used as it was.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from core.views import auth

User = get_user_model()
URL = "/api/auth/register/"
PASSWORD = "a long enough phrase"


# The welcome grant and email are not under test, and the email must not go out.
@patch("core.welcome_service.deliver_welcome")
class RegisterWithoutUsernameTests(TestCase):
    def setUp(self):
        cache.clear()  # the anonymous throttle counts in the cache
        self.api = APIClient()

    def _post(self, **body):
        data = {
            "email": "jane@example.com",
            "password": PASSWORD,
            "full_name": "Jane Doe",
            "user_type": "investor",
        }
        data.update(body)
        return self.api.post(
            URL, {k: v for k, v in data.items() if v is not None}, format="json"
        )

    def test_the_handle_is_built_from_the_name(self, welcome):
        response = self._post()
        self.assertEqual(response.status_code, 201, response.content)
        user = User.objects.get(email="jane@example.com")
        self.assertEqual(user.username, "jane-doe")
        self.assertEqual((user.first_name, user.last_name), ("Jane", "Doe"))
        self.assertEqual(user.user_type, "investor")
        body = response.json()
        self.assertEqual(body["user"]["username"], "jane-doe")
        self.assertEqual(body["user"]["full_name"], "Jane Doe")
        self.assertTrue(body["access"] and body["refresh"])
        welcome.assert_called_once()

    def test_never_from_the_email_address(self, _welcome):
        self._post(email="secret.address@example.com", full_name="Pat Lee")
        user = User.objects.get(email="secret.address@example.com")
        self.assertEqual(user.username, "pat-lee")
        self.assertNotIn("secret", user.username)

    def test_the_next_person_of_that_name_gets_a_number(self, _welcome):
        self._post()
        self._post(email="jane2@example.com")
        self._post(email="jane3@example.com")
        self.assertEqual(
            list(User.objects.order_by("id").values_list("username", flat=True)),
            ["jane-doe", "jane-doe-2", "jane-doe-3"],
        )

    def test_a_taken_handle_is_matched_without_case(self, _welcome):
        User.objects.create_user(username="Jane-Doe", email="first@example.com")
        self._post()
        self.assertEqual(
            User.objects.get(email="jane@example.com").username, "jane-doe-2"
        )

    def test_spaces_and_accents_in_the_name(self, _welcome):
        self._post(full_name="  José   O'Neil ")
        user = User.objects.get(email="jane@example.com")
        self.assertEqual(user.username, "jose-oneil")
        self.assertEqual((user.first_name, user.last_name), ("José", "O'Neil"))

    def test_a_name_with_no_latin_letters_gets_a_member_handle(self, _welcome):
        response = self._post(full_name="张伟")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertRegex(
            User.objects.get(email="jane@example.com").username, r"^member-\d{5}$"
        )

    def test_a_reserved_word_is_never_taken_bare(self, _welcome):
        self._post(full_name="Admin")
        self.assertRegex(
            User.objects.get(email="jane@example.com").username, r"^admin-\d{5}$"
        )

    def test_a_username_that_is_sent_is_still_used(self, _welcome):
        response = self._post(username="goldbug77")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            User.objects.get(email="jane@example.com").username, "goldbug77"
        )

    def test_a_sent_username_that_is_taken_is_refused(self, _welcome):
        User.objects.create_user(username="goldbug77", email="first@example.com")
        response = self._post(username="goldbug77")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "Username already exists")

    def test_a_name_or_a_username_is_required(self, _welcome):
        response = self._post(full_name="   ")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"], "Name, email and password are required"
        )
        self.assertFalse(User.objects.exists())

    def test_a_username_alone_still_registers(self, _welcome):
        # A script that never sent a name: the handle is theirs, no name stored.
        response = self._post(full_name=None, username="scripted")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["user"]["full_name"], "scripted")

    def test_a_name_too_long_is_refused(self, _welcome):
        response = self._post(full_name="x" * 101)
        self.assertEqual(response.status_code, 400)
        self.assertIn("too long", response.json()["error"])

    def test_the_other_rules_are_unchanged(self, _welcome):
        self.assertEqual(self._post(user_type="").status_code, 400)
        self.assertEqual(self._post(user_type="wizard").status_code, 400)
        self.assertEqual(self._post(password="short").status_code, 400)
        self.assertEqual(self._post(email="").status_code, 400)
        self.assertFalse(User.objects.exists())
        self.assertEqual(self._post().status_code, 201)
        again = self._post(email="JANE@example.com", full_name="Someone Else")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.json()["error"], "Email already exists")

    def test_a_handle_taken_between_the_check_and_the_insert(self, _welcome):
        # The candidate list was computed before another request took its
        # first entry: the insert fails once and the next candidate is used.
        User.objects.create_user(username="jane-doe", email="first@example.com")
        with patch.object(
            auth, "_username_candidates", return_value=iter(["jane-doe", "jane-doe-2"])
        ):
            response = self._post()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            User.objects.get(email="jane@example.com").username, "jane-doe-2"
        )


class UsernameCandidatesTests(TestCase):
    def test_order_of_candidates(self):
        User.objects.create_user(username="jane-doe", email="a@example.com")
        User.objects.create_user(username="jane-doe-3", email="b@example.com")
        first = []
        for candidate in auth._username_candidates("Jane Doe"):
            first.append(candidate)
            if len(first) == 3:
                break
        self.assertEqual(first, ["jane-doe-2", "jane-doe-4", "jane-doe-5"])

    def test_long_names_are_cut(self):
        handle = next(auth._username_candidates("Bartholomew Maximilian Featherstonehaugh"))
        self.assertLessEqual(len(handle), 30)
        self.assertFalse(handle.endswith("-"))
