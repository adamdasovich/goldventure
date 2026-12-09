"""
Cross-Examine My Thesis (core/socrates_thesis.py, 2026-12-05; the Socrates
Personality Layer doc, section 7, "after the first five" 4 of 7).

What must hold: a message that states the reader's reasons about one company
is answered in mode ``thesis`` (stored with it, the directive in the turn
context, no closing line and no counter-question); a reason that alleges
wrongdoing, and the reader's own money, are named to the model as things to
leave out; the three screen flags (an allegation about a person, a personal
amount, a named third party) keep a dialogue off the public page; and a
thesis is published as "A thesis on {company}, cross-examined" with the
reader's reasons left out unless the owner allowed them.
"""

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from core import socrates_publishing as publishing
from core import socrates_thesis as thesis
from core.models import SocratesDialogue, SocratesTurn

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'tests-socrates-thesis'}}


class DetectionTests(SimpleTestCase):
    def test_the_docs_openings_read_as_a_thesis(self):
        for text in (
            "I'm thinking of buying Northern Bluff because the grade is high and the CEO bought shares.",
            "I'm looking at Northern Bluff Resources because the resource keeps growing and it is funded.",
            "I am considering Northern Bluff since copper is rising and the PEA is due.",
            "My thesis on Northern Bluff is that the PEA comes in this spring.",
            "I like NBX because the placement was priced at the market.",
            "Im bullish on Northern Bluff because insiders took most of the round.",
        ):
            self.assertTrue(thesis.reads_as_thesis(text), text)

    def test_questions_and_the_bare_prefill_do_not(self):
        for text in (
            "I'm looking at Northern Bluff because ",            # the prefill, no reasons yet
            "What is Northern Bluff's cash position?",
            "I'm looking at the warrants for Northern Bluff. What expires next?",
            "Why did the price drop since the placement?",
            "Is Northern Bluff undervalued?",
        ):
            self.assertFalse(thesis.reads_as_thesis(text), text)


class FlagTests(SimpleTestCase):
    def setUp(self):
        # No database here: nobody is on the record.
        patcher = mock.patch.object(thesis, '_on_record', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_allegation_about_a_person(self):
        self.assertTrue(thesis.allegations("I like the grade, but the CEO is a crook."))
        self.assertTrue(thesis.allegations("Rick Smith stole money from shareholders before."))
        self.assertTrue(thesis.allegations("Management has been shady about the drill results."))
        # About a company, the platform's own subject, a country.
        self.assertFalse(thesis.allegations("Is Northern Bluff a scam?"))
        self.assertFalse(thesis.allegations("Has there been insider trading activity at Northern Bluff?"))
        self.assertFalse(thesis.allegations("Mali corruption is a risk to the project."))

    def test_a_personal_amount(self):
        for text in ("I have 50,000 shares in my RRSP.", "I put $10k into it last month.",
                     "It's 20% of my portfolio.", "What should my position size be?",
                     "I bought at C$0.30 and I'm down.", "Should it go in my TFSA?"):
            self.assertTrue(thesis.personal_amounts(text), text)
        for text in ("My position is that grade matters.", "The company raised $5M in a placement.",
                     "I own shares because of the grade.", "Insiders bought 2,000,000 shares."):
            self.assertFalse(thesis.personal_amounts(text), text)

    def test_a_named_third_party(self):
        for text in ("My broker Dave Smith says it is cheap.", "Rick Rule said it is a buy.",
                     "@goldbug99 on CEO.ca likes it.", "A guy named Joe on Stockhouse touted it.",
                     "Dave Smith, my broker, likes it."):
            self.assertTrue(thesis.named_third_parties(text), text)
        # A company, a question about a person, no name.
        for text in ("Agnico Eagle owns 10% of it.", "What did Eric Sprott buy?", "My broker likes it."):
            self.assertFalse(thesis.named_third_parties(text), text)

    def test_a_person_on_the_record_is_not_a_third_party(self):
        with mock.patch.object(thesis, '_on_record', return_value=True):
            self.assertFalse(thesis.named_third_parties("Keith Boyle said the PEA is coming."))

    def test_privacy_flags_name_each_kind_once(self):
        flags = thesis.privacy_flags(["My broker Dave Smith says it is cheap.",
                                      "I have 50,000 shares in my RRSP. The CEO is a crook."])
        self.assertEqual([f['code'] for f in flags], ['allegation', 'personal_amount', 'third_party'])
        self.assertEqual(thesis.privacy_flags(["What did Northern Bluff report?"]), [])

    def test_turn_notes(self):
        notes = thesis.turn_notes("I like the grade. The CEO is a crook. I have $20k in it.")
        self.assertEqual(len(notes), 2)
        self.assertIn("alleges wrongdoing", notes[0])
        self.assertIn("own money", notes[1])
        self.assertEqual(thesis.turn_notes("I like the grade and the funding."), [])


class DirectiveTests(SimpleTestCase):
    def test_the_directive_names_the_company_and_ends_before_the_thesis(self):
        from claude_integration.socrates import thesis_directive
        text = thesis_directive("Northern Bluff Resources Ltd.", ["Leave the CEO line out."])
        self.assertIn("a thesis on Northern Bluff Resources Ltd.", text)
        self.assertIn('"What the filings add to your reasons:"', text)
        self.assertIn('"Your reason: ', text)
        self.assertIn('"Not in your reasons:"', text)
        self.assertIn("- Leave the CEO line out.", text)
        self.assertTrue(text.endswith("The reader's thesis follows."))
        self.assertNotIn("{", text)


def _user(name):
    return get_user_model().objects.create_user(username=name, email=f"{name}@example.com", password="x" * 12)


def _company(**kw):
    from core.models import Company
    values = dict(name="Northern Bluff Resources Ltd.", status="public", exchange="tsxv", ticker_symbol="NBX",
                  is_active=True)
    values.update(kw)
    return Company.objects.create(**values)


def _events(response):
    body = b"".join(response.streaming_content).decode()
    return [json.loads(line[len("data: "):]) for line in body.splitlines() if line.startswith("data: ")]


THESIS = "I'm looking at Northern Bluff Resources because the grade is high and insiders keep buying."


@override_settings(CACHES=LOCMEM)
@mock.patch("core.views.ai_chat.OptimizedClaudeClient")
class PipelineTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = _user("thesisreader")
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.company = _company()
        cache.clear()
        self.sent = []

    def _blocking(self, client_cls, answer="What the filings add to your reasons:\n\n1. Your reason: the grade."):
        def chat(**kwargs):
            self.sent.append(kwargs)
            return {"message": answer, "follow_up": "What share count values Northern Bluff today?",
                    "tool_calls": [], "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}
        client_cls.return_value.chat.side_effect = chat

    def _stream(self, client_cls, answer="What the filings add to your reasons:\n\n1. Not in your reasons: x."):
        def chat_stream(**kwargs):
            self.sent.append(kwargs)
            return iter([{"type": "text", "text": answer},
                         {"type": "done", "follow_up": "What share count values Northern Bluff today?",
                          "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}}])
        client_cls.return_value.chat_stream.side_effect = chat_stream

    def _post(self, message, url="/api/claude/chat/", stream=False, **body):
        from core.models import UserAIUsage
        UserAIUsage.objects.filter(user=self.user).update(messages_today=0)
        if stream:
            url = url.replace("/chat/", "/chat/stream/")
        response = self.api.post(url, {"message": message, **body}, format="json")
        self.assertEqual(response.status_code, 200, getattr(response, 'content', b'')[:300])
        if stream:
            return next(e for e in _events(response) if e.get("type") == "done")
        return response.json()

    def test_a_thesis_is_answered_as_one_on_both_paths(self, client_cls):
        self._blocking(client_cls)
        result = self._post(THESIS)
        self.assertEqual(result["mode"], "thesis")
        self.assertIn("a thesis on Northern Bluff Resources Ltd.", self.sent[0]["turn_context"])
        self.assertTrue(self.sent[0]["turn_context"].endswith("The reader's thesis follows."))
        self._stream(client_cls)
        done = self._post(THESIS, url=f"/api/companies/{self.company.pk}/chat/", stream=True)
        self.assertEqual(done["mode"], "thesis")
        self.assertIn("What the filings add to your reasons:", self.sent[1]["turn_context"])
        modes = list(SocratesTurn.objects.filter(role='user').values_list('mode', flat=True))
        self.assertEqual(modes, ["thesis", "thesis"])

    def test_an_ordinary_question_is_not(self, client_cls):
        self._stream(client_cls)
        done = self._post("What did Northern Bluff Resources announce?", stream=True)
        self.assertEqual(done["mode"], "")
        self.assertNotIn("thesis", self.sent[0]["turn_context"])

    def test_a_thesis_naming_no_company_on_file_is_a_plain_question(self, client_cls):
        self._blocking(client_cls)
        result = self._post("I'm looking at Unheard Of Mining because the grade is high and it is cheap.")
        self.assertEqual(result["mode"], "")

    def test_the_allegation_and_the_money_are_named_to_the_model(self, client_cls):
        self._blocking(client_cls)
        self._post("I'm looking at Northern Bluff Resources because the grade is high. "
                   "The CEO is a crook though. I have $20k in it.")
        context = self.sent[0]["turn_context"]
        self.assertIn("alleges wrongdoing by a person", context)
        self.assertIn("own money", context)

    def test_no_closing_line_and_no_counter_question(self, client_cls):
        from core.models import UserAIUsage
        self._blocking(client_cls)
        self._post("What does the PEA assume?")
        UserAIUsage.objects.filter(user=self.user).update(wit_answers_since_line=10, wit_qualifying_since_counter=10)
        result = self._post("I'm looking at Northern Bluff Resources because the PEA is undervalued and could 10x.")
        self.assertEqual(result["mode"], "thesis")
        self.assertNotIn("Closing line.", self.sent[1]["turn_context"])
        self.assertEqual(result["follow_up"], "What share count values Northern Bluff today?")

    def test_a_thesis_is_never_in_the_agora(self, client_cls):
        self._blocking(client_cls)
        result = self._post(THESIS)
        SocratesDialogue.objects.filter(pk=result["dialogue_id"]).update(listed_in_agora=True)
        cache.delete('socrates:agora')
        rows = self.api.get('/api/socrates/agora/').json()['results']
        self.assertEqual(rows, [])

    def test_the_saturday_re_ask_of_a_thesis_carries_the_directive(self, client_cls):
        from core.views.ai_chat import answer_question, get_or_create_ai_usage
        self._blocking(client_cls)
        usage = get_or_create_ai_usage(self.user)
        usage.try_reserve_message()
        answer_question(self.user, THESIS, usage=usage,
                        options={'mode': 'recurring', 'dialogue_id': None, 'save': False})
        self.assertIn("What the filings add to your reasons:", self.sent[0]["turn_context"])
        self.assertNotIn("Closing line.", self.sent[0]["turn_context"])


@override_settings(CACHES=LOCMEM)
class PublishingTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.editor = User.objects.create_superuser(username='ed', email='ed@x.test', password='x' * 16)
        self.reader = User.objects.create_user(username='rd', email='rd@x.test', password='x' * 16)
        self.ed = APIClient()
        self.ed.force_authenticate(self.editor)
        self.rd = APIClient()
        self.rd.force_authenticate(self.reader)
        self.anon = APIClient()
        cache.clear()   # the company-name table is cached ten minutes
        self.company = _company()
        publishing.clear_public_cache()

    def _thesis_dialogue(self, question=THESIS, company=True):
        d = SocratesDialogue.objects.create(user=self.reader, title=question, publish_consent=True,
                                            company=self.company if company else None)
        SocratesTurn.objects.create(dialogue=d, role='user', content=question, mode='thesis')
        SocratesTurn.objects.create(dialogue=d, role='assistant',
                                    content="What the filings add to your reasons:\n\n1. Your reason: the grade. "
                                            "The resource on file is 1.1 g/t.",
                                    sources=[{'kind': 'release', 'title': 'Resource'}])
        return d

    def _publish(self, d, **extra):
        seen = d.turns.order_by('-id').values_list('id', flat=True).first()
        return self.ed.post(f'/api/admin/socrates-answers/{d.pk}/publish/',
                            {'publish': True, 'seen_turn_id': seen, **extra}, format='json')

    def test_published_under_the_thesis_heading_with_the_reasons_left_out(self):
        d = self._thesis_dialogue(company=False)
        row = self.ed.get(f'/api/admin/socrates-answers/{d.pk}/').json()
        self.assertTrue(row['thesis'])
        self.assertEqual(row['heading'], "A thesis on Northern Bluff Resources Ltd., cross-examined")
        self.assertEqual(self._publish(d).status_code, 200)
        d.refresh_from_db()
        page = self.anon.get(f'/api/socrates/public/{d.public_slug}/').json()
        self.assertEqual(page['title'], "A thesis on Northern Bluff Resources Ltd., cross-examined")
        self.assertTrue(page['thesis'])
        question, answer = page['turns']
        self.assertEqual(question['content'], '')
        self.assertTrue(question['reasons_hidden'])
        self.assertIn("Your reason: the grade.", answer['content'])
        listed = self.anon.get('/api/socrates/public/').json()['results'][0]
        self.assertEqual(listed['title'], page['title'])
        self.assertNotIn('insiders keep buying', json.dumps(page))
        self.assertNotIn('insiders keep buying', json.dumps(listed))

    def test_the_owner_may_show_the_reasons(self):
        d = self._thesis_dialogue()
        self.assertEqual(self._publish(d).status_code, 200)
        r = self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'thesis_reasons_public': True}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['thesis_reasons_public'])
        self.assertTrue(r.json()['thesis'])
        d.refresh_from_db()
        page = self.anon.get(f'/api/socrates/public/{d.public_slug}/').json()
        self.assertEqual(page['turns'][0]['content'], THESIS)
        self.assertNotIn('reasons_hidden', page['turns'][0])

    def test_the_dialogue_list_marks_a_thesis(self):
        self._thesis_dialogue()
        rows = self.rd.get('/api/socrates/dialogues/').json()['results']
        self.assertEqual([r['thesis'] for r in rows], [True])

    def test_each_flag_keeps_a_dialogue_off_the_public_page(self):
        with mock.patch.object(thesis, '_on_record', return_value=False):
            for question, code in (
                (THESIS + " The CEO is a crook.", 'allegation'),
                (THESIS + " I have 50,000 shares in my RRSP.", 'personal_amount'),
                (THESIS + " My broker Dave Smith says so.", 'third_party'),
            ):
                d = self._thesis_dialogue(question)
                row = self.ed.get(f'/api/admin/socrates-answers/{d.pk}/').json()
                flags = {f['code']: f['blocks'] for f in row['flags']}
                self.assertTrue(flags.get(code), (code, row['flags']))
                self.assertTrue(row['blocked'])
                r = self._publish(d)
                self.assertEqual(r.status_code, 400, code)
                d.refresh_from_db()
                self.assertFalse(d.is_public)

    def test_the_flags_apply_to_every_dialogue_not_only_a_thesis(self):
        d = SocratesDialogue.objects.create(user=self.reader, title="q", publish_consent=True)
        SocratesTurn.objects.create(dialogue=d, role='user', content="Should my TFSA hold Northern Bluff?")
        SocratesTurn.objects.create(dialogue=d, role='assistant', content="Socrates cites.",
                                    sources=[{'kind': 'release', 'title': 'x'}])
        self.assertEqual(self._publish(d).status_code, 400)


class AgoraScreenTests(TestCase):
    """The Agora lists a reader's own words, so the three flags that refuse a
    public answer keep a question off it too (2026-12-08; until then only an
    email address or a phone number did)."""

    def test_the_moderation_flags_keep_a_question_out(self):
        from core.views.socrates import _looks_personal
        self.assertTrue(_looks_personal("Is the CEO of Northern Bluff a crook?"))
        self.assertTrue(_looks_personal("I have $20k in my TFSA in Northern Bluff, should I worry?"))
        self.assertTrue(_looks_personal("Write to me at reader@example.com"))
        self.assertFalse(_looks_personal("What did Northern Bluff's last placement raise?"))
        self.assertFalse(_looks_personal("Is Northern Bluff a scam?"))
