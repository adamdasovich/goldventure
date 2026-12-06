"""
Publishing Socrates dialogues: the consent rule, the refusals, the frozen
public page, the editor's queue (core/socrates_publishing.py,
core/views/socrates_answers.py, core/views/socrates.py).

Written 2026-11-22. The cases are the ones that day turned up: an answers
page empty after 154 dialogues, readers with no way to offer a dialogue,
and a batch chosen by title that held empty answers.
"""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import socrates_publishing as publishing
from core.models import SocratesDialogue, SocratesTurn

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'tests-socrates-publishing'}}


def dialogue(user, question='What did Acme Gold just report from the drill bit?',
             answer='Hole AG-1 returned 10 m at 2 g/t gold.', sources=None, **fields):
    d = SocratesDialogue.objects.create(user=user, title=question, **fields)
    SocratesTurn.objects.create(dialogue=d, role='user', content=question)
    SocratesTurn.objects.create(
        dialogue=d, role='assistant', content=answer,
        sources=[{'kind': 'release', 'title': 'Acme drills'}] if sources is None else sources,
    )
    return d


def add_turns(d, question, answer):
    SocratesTurn.objects.create(dialogue=d, role='user', content=question)
    return SocratesTurn.objects.create(dialogue=d, role='assistant', content=answer)


@override_settings(CACHES=LOCMEM)
class PublishingBase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.editor = User.objects.create_superuser(username='ed', email='ed@x.test', password='x' * 16)
        self.reader = User.objects.create_user(username='rd', email='rd@x.test', password='x' * 16)
        self.other = User.objects.create_user(username='ot', email='ot@x.test', password='x' * 16)
        self.ed = APIClient()
        self.ed.force_authenticate(self.editor)
        self.rd = APIClient()
        self.rd.force_authenticate(self.reader)
        self.anon = APIClient()
        publishing.clear_public_cache()

    def publish(self, client, d, **extra):
        """Publish from the queue as the page does: with the newest turn
        the editor was shown, which is required since 2026-11-23."""
        seen = d.turns.order_by('-id').values_list('id', flat=True).first()
        return client.post(f'/api/admin/socrates-answers/{d.pk}/publish/',
                           {'publish': True, 'seen_turn_id': seen, **extra}, format='json')

    def public_slugs(self):
        return [r['slug'] for r in self.anon.get('/api/socrates/public/').json()['results']]


class ConsentTests(PublishingBase):
    def test_a_readers_dialogue_needs_their_consent(self):
        d = dialogue(self.reader)
        # Not offered: the queue does not show it, so the publish answers 404,
        # and the rule itself says why.
        r = self.publish(self.ed, d)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(publishing.refusal(d, self.editor)[1], 403)
        self.assertEqual(self.public_slugs(), [])

    def test_the_reader_switches_consent_on_and_the_editor_publishes(self):
        d = dialogue(self.reader)
        r = self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'publish_consent': True}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['publish_consent'])
        r = self.publish(self.ed, d)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self.public_slugs()), 1)

    def test_only_the_owner_can_give_consent(self):
        d = dialogue(self.reader)
        api = APIClient()
        api.force_authenticate(self.other)
        r = api.patch(f'/api/socrates/dialogues/{d.pk}/', {'publish_consent': True}, format='json')
        self.assertEqual(r.status_code, 404)
        d.refresh_from_db()
        self.assertFalse(d.publish_consent)

    def test_withdrawing_consent_takes_the_page_down(self):
        d = dialogue(self.reader, publish_consent=True)
        self.publish(self.ed, d)
        slug = self.public_slugs()[0]
        self.assertEqual(self.anon.get(f'/api/socrates/public/{slug}/').status_code, 200)

        r = self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'publish_consent': False}, format='json')
        self.assertFalse(r.json()['is_public'])
        self.assertEqual(self.public_slugs(), [])
        self.assertEqual(self.anon.get(f'/api/socrates/public/{slug}/').status_code, 404)

    def test_a_publish_landing_while_consent_is_withdrawn_still_comes_down(self):
        """The reader's PATCH read the dialogue, then the editor's publish
        committed, then the PATCH saved consent off. Tested on the row the
        PATCH read first, the page stayed up with consent off; it is tested
        on the row as it stands, under a lock (review of 2026-11-23)."""
        d = dialogue(self.reader, publish_consent=True)
        from core.views import socrates as views
        real = views._as_bool

        def publish_in_between(value):
            fresh = SocratesDialogue.objects.get(pk=d.pk)
            if not fresh.is_public:
                publishing.publish(fresh, self.editor)
            return real(value)

        with mock.patch.object(views, '_as_bool', side_effect=publish_in_between):
            r = self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'publish_consent': False}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()['is_public'])
        self.assertFalse(SocratesDialogue.objects.get(pk=d.pk).is_public)
        self.assertEqual(self.public_slugs(), [])

    def test_the_editors_own_page_does_not_hang_on_the_consent_flag(self):
        d = dialogue(self.editor)
        self.publish(self.ed, d)
        self.ed.patch(f'/api/socrates/dialogues/{d.pk}/', {'publish_consent': False}, format='json')
        self.assertEqual(len(self.public_slugs()), 1)

    def test_a_reader_cannot_publish(self):
        d = dialogue(self.reader, publish_consent=True)
        r = self.publish(self.rd, d)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.rd.get('/api/admin/socrates-answers/').status_code, 403)


class SuperuserOnlyTests(PublishingBase):
    """Owner, 2026-11-22: which answers are public is the superuser's choice,
    made on /admin/socrates-answers and nowhere else."""

    def setUp(self):
        super().setUp()
        self.staff = get_user_model().objects.create_user(
            username='st', email='st@x.test', password='x' * 16, is_staff=True)
        self.st = APIClient()
        self.st.force_authenticate(self.staff)

    def test_staff_who_are_not_superusers_get_nothing(self):
        own = dialogue(self.staff)
        offered = dialogue(self.reader, publish_consent=True)
        self.assertEqual(self.st.get('/api/admin/socrates-answers/').status_code, 403)
        for d in (own, offered):
            self.assertEqual(self.st.get(f'/api/admin/socrates-answers/{d.pk}/').status_code, 403)
            r = self.publish(self.st, d)
            self.assertEqual(r.status_code, 403)
            r = self.st.patch(f'/api/admin/socrates-answers/{d.pk}/', {'passed': True}, format='json')
            self.assertEqual(r.status_code, 403)
        self.assertEqual(self.public_slugs(), [])

    def test_a_staff_members_own_dialogue_needs_their_consent_like_any_readers(self):
        d = dialogue(self.staff)
        r = self.publish(self.ed, d)
        self.assertEqual(r.status_code, 404)
        self.st.patch(f'/api/socrates/dialogues/{d.pk}/', {'publish_consent': True}, format='json')
        r = self.publish(self.ed, d)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self.public_slugs()), 1)

    def test_the_dialogue_menus_publish_endpoint_is_gone(self):
        d = dialogue(self.editor)
        r = self.ed.post(f'/api/socrates/dialogues/{d.pk}/publish/', {'publish': True}, format='json')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.public_slugs(), [])

    def test_nothing_is_public_until_it_is_published(self):
        """Asking a question saves a dialogue and publishes nothing."""
        from core.views.socrates import persist_turns
        saved = persist_turns(self.editor, {'save': True}, None, 'What did Acme report?', 'Hole AG-1: 10 m at 2 g/t.',
                              sources=[{'kind': 'release', 'title': 'Acme drills'}])
        self.assertFalse(saved['is_public'])
        self.assertEqual(self.public_slugs(), [])
        self.assertEqual(SocratesDialogue.objects.filter(is_public=True).count(), 0)

    def test_the_django_admin_publishes_nothing(self):
        """The form was a second way to publish, around every rule here
        (consent, the empty-answer refusal, the cache), and staff could edit
        what a live page shows. Since 2026-11-23: the publishing fields and
        the reader's consent are read-only to everyone, and to staff the
        dialogue and its turns too (code review of that day)."""
        from django.contrib import admin
        from django.test import RequestFactory
        from core.admin import SocratesDialogueAdmin, SocratesTurnInline
        model_admin = SocratesDialogueAdmin(SocratesDialogue, admin.site)
        inline = SocratesTurnInline(SocratesDialogue, admin.site)
        request = RequestFactory().get('/admin/core/socratesdialogue/')
        for user in (self.editor, self.staff):
            request.user = user
            locked = model_admin.get_readonly_fields(request)
            for name in ('is_public', 'public_slug', 'public_title', 'published_at',
                         'published_by', 'publish_passed_at', 'publish_consent'):
                self.assertIn(name, locked, user.username)
            self.assertEqual(model_admin.get_prepopulated_fields(request), {})
        request.user = self.staff
        for name in ('title', 'user', 'company'):
            self.assertIn(name, model_admin.get_readonly_fields(request))
        self.assertIn('content', inline.get_readonly_fields(request))
        self.assertFalse(inline.has_add_permission(request))
        self.assertFalse(inline.has_delete_permission(request))
        request.user = self.editor
        self.assertNotIn('title', model_admin.get_readonly_fields(request))
        self.assertNotIn('content', inline.get_readonly_fields(request))


class RefusalTests(PublishingBase):
    def test_an_empty_answer_is_refused(self):
        d = dialogue(self.editor)
        add_turns(d, 'Do it', '')
        r = self.publish(self.ed, d)
        self.assertEqual(r.status_code, 400)
        self.assertIn('empty', r.json()['error'])
        self.assertEqual(self.public_slugs(), [])

    def test_a_dialogue_with_no_answer_is_refused(self):
        d = SocratesDialogue.objects.create(user=self.editor, title='Unanswered')
        SocratesTurn.objects.create(dialogue=d, role='user', content='Unanswered')
        # The queue lists answered dialogues only, so there is nothing to
        # publish it from; the rule refuses it as well.
        r = self.publish(self.ed, d)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(publishing.refusal(d, self.editor), ('Nothing to publish yet', 400))
        self.assertEqual(self.public_slugs(), [])

    def test_an_answer_the_model_never_wrote_is_refused(self):
        """Since 2026-11-22 the client stores a stand-in for an answer it
        never wrote ("I ran out of room..."), marked partial, alone or after
        a preamble from an earlier tool round. Refusing blank text only let
        those through to the public page and the Saturday email (review of
        2026-11-23). An answer cut off part-way was written: flagged, not
        refused."""
        from claude_integration.client_optimized import CUT_OFF_NOTE, NO_ANSWER_TEXT, RAN_OUT_TEXT
        for stand_in in (RAN_OUT_TEXT, NO_ANSWER_TEXT, f'Let me look that up.\n\n{RAN_OUT_TEXT}'):
            d = dialogue(self.editor)
            later = add_turns(d, 'And the rest?', stand_in)
            SocratesTurn.objects.filter(pk=later.pk).update(partial=True)
            r = self.publish(self.ed, d)
            self.assertEqual(r.status_code, 400, stand_in)
            self.assertIn('empty', r.json()['error'])
            row = self.ed.get(f'/api/admin/socrates-answers/{d.pk}/').json()
            self.assertTrue(row['blocked'], stand_in)
            self.assertIn('empty_answer', {f['code'] for f in row['flags']})
        self.assertEqual(self.public_slugs(), [])

        cut = dialogue(self.editor)
        later = add_turns(cut, 'And November?', f'| Kenorland (KLD) | Oct 22 |\n\n{CUT_OFF_NOTE}')
        SocratesTurn.objects.filter(pk=later.pk).update(partial=True)
        row = self.ed.get(f'/api/admin/socrates-answers/{cut.pk}/').json()
        self.assertFalse(row['blocked'])
        self.assertIn('partial', {f['code'] for f in row['flags']})
        # Not partial: the same words typed into an answer are an answer.
        typed = dialogue(self.editor, answer=f'The client says: {RAN_OUT_TEXT}')
        self.assertIsNone(publishing.refusal(typed, self.editor))

    def test_a_turn_added_while_the_editor_reads_is_refused_until_read(self):
        """The editor opens a consented dialogue; the reader asks again in
        it before the editor presses Publish. The page would freeze in an
        exchange the editor never read: 409 until they publish having seen
        it (review of 2026-11-23)."""
        d = dialogue(self.reader, publish_consent=True)
        seen = self.ed.get(f'/api/admin/socrates-answers/{d.pk}/').json()['last_turn_id']
        self.assertEqual(self.ed.get('/api/admin/socrates-answers/').json()['results'][0]['last_turn_id'], seen)
        # Not a personal amount: "I hold 40,000 shares" here keeps the page off
        # the queue since 2026-12-05 (core/socrates_thesis.py).
        add_turns(d, 'And what did the next hole return?', 'Hole AG-2 returned 4 m at 1 g/t gold.')
        url = f'/api/admin/socrates-answers/{d.pk}/publish/'
        r = self.ed.post(url, {'publish': True, 'seen_turn_id': seen}, format='json')
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.public_slugs(), [])

        seen = self.ed.get(f'/api/admin/socrates-answers/{d.pk}/').json()['last_turn_id']
        r = self.ed.post(url, {'publish': True, 'seen_turn_id': seen}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self.public_slugs()), 1)

    def test_a_seen_turn_id_that_is_not_a_number_is_refused(self):
        d = dialogue(self.editor)
        r = self.ed.post(f'/api/admin/socrates-answers/{d.pk}/publish/',
                         {'publish': True, 'seen_turn_id': 'latest'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.public_slugs(), [])


class FrozenPageTests(PublishingBase):
    def test_turns_added_after_publication_stay_private(self):
        d = dialogue(self.reader, publish_consent=True)
        self.publish(self.ed, d)
        slug = self.public_slugs()[0]
        later = add_turns(d, 'And my own position of 40,000 shares?', 'That is for you to judge.')
        SocratesTurn.objects.filter(dialogue=d, pk__gte=later.pk - 1).update(
            created_at=timezone.now() + timedelta(minutes=5))

        body = self.anon.get(f'/api/socrates/public/{slug}/').json()
        self.assertEqual(len(body['turns']), 2)
        self.assertNotIn('40,000', ' '.join(t['content'] for t in body['turns']))

        row = self.ed.get(f'/api/admin/socrates-answers/{d.pk}/').json()
        self.assertEqual(row['turns_since_published'], 2)
        self.assertEqual([t['on_public_page'] for t in row['turns']], [True, True, False, False])

    def test_publishing_again_takes_the_new_turns_in(self):
        d = dialogue(self.editor)
        self.publish(self.ed, d)
        slug = self.public_slugs()[0]
        add_turns(d, 'And the hole before it?', 'AG-0 returned 4 m at 1 g/t.')
        # Put the first publication, and the two turns it covered, in the
        # past, so the new turns are plainly after it.
        SocratesDialogue.objects.filter(pk=d.pk).update(
            published_at=timezone.now() - timedelta(hours=1))
        SocratesTurn.objects.filter(dialogue=d, content__in=[
            'What did Acme Gold just report from the drill bit?',
            'Hole AG-1 returned 10 m at 2 g/t gold.',
        ]).update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(len(self.anon.get(f'/api/socrates/public/{slug}/').json()['turns']), 2)

        r = self.publish(self.ed, d)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.public_slugs(), [slug])
        self.assertEqual(len(self.anon.get(f'/api/socrates/public/{slug}/').json()['turns']), 4)


class QueueTests(PublishingBase):
    def test_a_dialogue_never_offered_is_counted_and_never_shown(self):
        private = dialogue(self.reader, question='My private question about my broker')
        offered = dialogue(self.other, question='What is Acme Gold worth?', publish_consent=True)
        mine = dialogue(self.editor, question='How is the JMI Gold index doing?')

        body = self.ed.get('/api/admin/socrates-answers/').json()
        ids = [r['id'] for r in body['results']]
        self.assertEqual(ids, [offered.pk, mine.pk])          # readers' first
        self.assertNotIn(private.pk, ids)
        self.assertEqual(body['counts']['not_offered'], 1)
        self.assertEqual(body['counts']['offered_by_readers'], 1)
        self.assertNotIn('My private question', str(body))
        self.assertEqual(self.ed.get(f'/api/admin/socrates-answers/{private.pk}/').status_code, 404)
        r = self.publish(self.ed, private)
        self.assertEqual(r.status_code, 404)

    def test_a_row_does_not_say_whose_it_is(self):
        dialogue(self.reader, publish_consent=True)
        body = self.ed.get('/api/admin/socrates-answers/').json()
        self.assertFalse(body['results'][0]['own'])
        text = str(body)
        self.assertNotIn('rd@x.test', text)
        self.assertNotIn("'rd'", text)

    def test_pass_moves_it_out_of_review_and_back(self):
        d = dialogue(self.editor)
        self.ed.patch(f'/api/admin/socrates-answers/{d.pk}/', {'passed': True}, format='json')
        self.assertEqual(self.ed.get('/api/admin/socrates-answers/').json()['results'], [])
        passed = self.ed.get('/api/admin/socrates-answers/?tab=passed').json()
        self.assertEqual([r['id'] for r in passed['results']], [d.pk])
        self.ed.patch(f'/api/admin/socrates-answers/{d.pk}/', {'passed': False}, format='json')
        self.assertEqual(len(self.ed.get('/api/admin/socrates-answers/').json()['results']), 1)

    def test_the_editors_marks_do_not_touch_the_owners_ordering(self):
        d = dialogue(self.reader, publish_consent=True)
        before = SocratesDialogue.objects.get(pk=d.pk).updated_at
        self.ed.patch(f'/api/admin/socrates-answers/{d.pk}/',
                      {'passed': True, 'public_title': 'Acme Gold: the latest hole'}, format='json')
        self.assertEqual(SocratesDialogue.objects.get(pk=d.pk).updated_at, before)

    def test_the_public_heading_replaces_the_typed_question(self):
        d = dialogue(self.reader, question='tell me about acme gold', publish_consent=True)
        r = self.publish(self.ed, d, public_title='Acme Gold: a snapshot')
        self.assertEqual(r.status_code, 200)
        row = self.anon.get('/api/socrates/public/').json()['results'][0]
        self.assertEqual(row['title'], 'Acme Gold: a snapshot')
        self.assertTrue(row['slug'].startswith('acme-gold-a-snapshot-'))
        self.assertIn('asked_at', row)
        # The reader's own list keeps their words.
        mine = self.rd.get('/api/socrates/dialogues/').json()['results'][0]
        self.assertEqual(mine['title'], 'tell me about acme gold')

    def test_the_public_list_is_newest_question_first(self):
        older = dialogue(self.editor, question='What did Acme Gold report in October?')
        newer = dialogue(self.editor, question='What did Acme Gold report in November?')
        SocratesDialogue.objects.filter(pk=older.pk).update(
            created_at=timezone.now() - timedelta(days=30))
        # Published in the other order: the newer question first, the older last.
        for d in (newer, older):
            self.publish(self.ed, d)
        titles = [r['title'] for r in self.anon.get('/api/socrates/public/').json()['results']]
        self.assertEqual(titles, ['What did Acme Gold report in November?',
                                  'What did Acme Gold report in October?'])

    def test_flags(self):
        published = dialogue(self.editor, question='What is Acme Gold worth?')
        self.publish(self.ed, published)
        repeat = dialogue(self.editor, question='what is acme gold worth')
        nothing = dialogue(self.editor, question='What did Beta buy?',
                           answer="I don't have the deal terms in the database.")
        opinion = dialogue(self.editor, question='Should I buy Acme Gold?')
        bare = dialogue(self.editor, question='How many terms are in the glossary?', sources=[])
        # What a real answer that found nothing stores: every tool call
        # writes a "checked" row, and a dossier adds tool links. None of it
        # is a citation (review of 2026-11-23).
        consulted = dialogue(self.editor, question='What did Zeta Metals report?', sources=[
            {'kind': 'checked', 'title': 'Checked the company file: nothing found'},
            {'kind': 'checked', 'title': 'Checked news releases: nothing found'},
            {'kind': 'tool', 'title': 'Stock Comparator'},
            {'kind': 'action', 'title': 'Zeta Metals'},
        ])
        cited = dialogue(self.editor, question='What did Acme Gold drill?', sources=[
            {'kind': 'checked', 'title': 'Checked news releases: 1 found'},
            {'kind': 'release', 'title': 'Acme drills'},
        ])
        empty = dialogue(self.editor, question='Rank them')
        add_turns(empty, 'Do it', '')
        # A search came back with rows and the answer found nothing in them.
        found_nothing = dialogue(self.editor, question='What did Theta Mines say about its mill?',
                                 answer='I could not find anything on a mill at Theta Mines.')
        SocratesTurn.objects.filter(dialogue=found_nothing, role='assistant').update(negative=True)

        rows = {r['id']: r for r in self.ed.get('/api/admin/socrates-answers/').json()['results']}
        codes = {pk: {f['code'] for f in rows[pk]['flags']} for pk in rows}
        self.assertIn('repeat', codes[repeat.pk])
        self.assertIn('nothing_words', codes[nothing.pk])
        self.assertIn('opinion', codes[opinion.pk])
        self.assertIn('no_sources', codes[bare.pk])
        self.assertIn('no_sources', codes[consulted.pk])
        self.assertEqual(rows[consulted.pk]['sources'], 0)
        self.assertNotIn('no_sources', codes[cited.pk])
        self.assertEqual(rows[cited.pk]['sources'], 1)
        self.assertTrue({'negative', 'no_sources'} <= codes[found_nothing.pk])
        self.assertIn('empty_answer', codes[empty.pk])
        self.assertTrue(rows[empty.pk]['blocked'])
        self.assertFalse(rows[repeat.pk]['blocked'])
        detail = self.ed.get(f'/api/admin/socrates-answers/{cited.pk}/').json()
        self.assertEqual([t['cited_sources'] for t in detail['turns'] if t['role'] == 'assistant'], [1])

    def test_unpublish_from_the_queue(self):
        d = dialogue(self.editor)
        self.publish(self.ed, d)
        self.assertEqual(self.ed.get('/api/admin/socrates-answers/?tab=published').json()['counts']['published'], 1)
        r = self.ed.post(f'/api/admin/socrates-answers/{d.pk}/publish/', {'publish': False}, format='json')
        self.assertFalse(r.json()['is_public'])
        self.assertEqual(self.public_slugs(), [])


class RecurringEmailTests(PublishingBase):
    def test_a_stand_in_answer_is_not_mailed(self):
        """The Saturday email left out a blank re-ask answer and mailed the
        "ran out of room" stand-in that replaced it (review of 2026-11-23)."""
        from claude_integration.client_optimized import RAN_OUT_TEXT
        from core.tasks_socrates import RECURRING_MODE, recurring_answers
        d = SocratesDialogue.objects.create(user=self.reader, title='What did Acme report?', recurring_weekly=True)
        SocratesTurn.objects.create(dialogue=d, role='user', content='What did Acme report?', mode=RECURRING_MODE)
        SocratesTurn.objects.create(dialogue=d, role='assistant', content=RAN_OUT_TEXT, partial=True)
        since = timezone.now() - timedelta(hours=1)
        self.assertEqual(recurring_answers(self.reader, since=since), [])

        SocratesTurn.objects.create(dialogue=d, role='user', content='What did Acme report?', mode=RECURRING_MODE)
        SocratesTurn.objects.create(dialogue=d, role='assistant', content='Hole AG-1 returned 10 m at 2 g/t gold.')
        rows = recurring_answers(self.reader, since=since)
        self.assertEqual([r['answer'] for r in rows], ['Hole AG-1 returned 10 m at 2 g/t gold.'])


class ReviewFixesTests(PublishingBase):
    """The findings of the code review of 2026-11-23 on the publishing work."""

    def test_publishing_needs_the_newest_turn_read(self):
        d = dialogue(self.editor)
        url = f'/api/admin/socrates-answers/{d.pk}/publish/'
        r = self.ed.post(url, {'publish': True}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.public_slugs(), [])
        self.assertEqual(self.publish(self.ed, d).status_code, 200)
        # Taking it down needs no turn id.
        r = self.ed.post(url, {'publish': False}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.public_slugs(), [])

    def test_renaming_a_public_dialogue_leaves_the_page_heading(self):
        d = dialogue(self.reader, question='What did Acme Gold just drill?', publish_consent=True)
        self.publish(self.ed, d)
        self.assertEqual(SocratesDialogue.objects.get(pk=d.pk).public_title, 'What did Acme Gold just drill?')
        self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'title': 'Buy Acme now, it will 10x'}, format='json')
        row = self.anon.get('/api/socrates/public/').json()['results'][0]
        self.assertEqual(row['title'], 'What did Acme Gold just drill?')
        self.assertEqual(self.rd.get('/api/socrates/dialogues/').json()['results'][0]['title'],
                         'Buy Acme now, it will 10x')

    def test_a_page_published_before_the_heading_was_kept_keeps_it_too(self):
        d = dialogue(self.reader, question='What did Acme Gold just drill?', publish_consent=True)
        self.publish(self.ed, d)
        SocratesDialogue.objects.filter(pk=d.pk).update(public_title='')
        publishing.clear_public_cache()
        self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'title': 'Something else'}, format='json')
        self.assertEqual(self.anon.get('/api/socrates/public/').json()['results'][0]['title'],
                         'What did Acme Gold just drill?')
        # The editor clearing the heading box on a public page keeps one too.
        self.ed.patch(f'/api/admin/socrates-answers/{d.pk}/', {'public_title': ''}, format='json')
        self.assertTrue(SocratesDialogue.objects.get(pk=d.pk).public_title)

    def test_a_later_question_does_not_set_a_public_dialogues_company(self):
        from core.models import Company
        from core.views.socrates import persist_turns
        acme = Company.objects.create(name='Acme Gold Corp.', is_active=True, status='public')
        d = dialogue(self.editor, question='Which juniors drilled in Quebec this week?')
        self.publish(self.ed, d)
        persist_turns(self.editor, {'save': True, 'dialogue_id': d.pk}, acme,
                      'And Acme Gold?', 'Acme drilled AG-2.')
        self.assertIsNone(SocratesDialogue.objects.get(pk=d.pk).company_id)
        private = dialogue(self.editor, question='Which juniors drilled in Ontario?')
        persist_turns(self.editor, {'save': True, 'dialogue_id': private.pk}, acme,
                      'And Acme Gold?', 'Acme drilled AG-2.')
        self.assertEqual(SocratesDialogue.objects.get(pk=private.pk).company_id, acme.pk)

    def test_the_owner_takes_their_page_down(self):
        """A page its owner had published themselves (the old menu item,
        open to staff until 2026-11-22) could not be taken down by them."""
        d = dialogue(self.reader)
        SocratesDialogue.objects.filter(pk=d.pk).update(
            is_public=True, public_slug=f'acme-{d.pk}', published_at=timezone.now(), published_by=self.reader)
        publishing.clear_public_cache()
        self.assertEqual(len(self.public_slugs()), 1)
        r = self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'is_public': True}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.rd.patch(f'/api/socrates/dialogues/{d.pk}/', {'is_public': False}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()['is_public'])
        self.assertEqual(self.public_slugs(), [])

    def test_publishing_keeps_the_owners_order_and_their_saturday_question(self):
        from core.tasks_socrates import due_recurring_dialogues
        d = dialogue(self.reader, publish_consent=True, recurring_weekly=True)
        before = SocratesDialogue.objects.get(pk=d.pk).updated_at
        self.publish(self.ed, d)
        after = SocratesDialogue.objects.get(pk=d.pk)
        self.assertEqual(after.updated_at, before)
        self.assertTrue(after.recurring_weekly)
        self.assertIn(d.pk, [x.pk for x in due_recurring_dialogues()])
        self.ed.post(f'/api/admin/socrates-answers/{d.pk}/publish/', {'publish': False}, format='json')
        self.assertEqual(SocratesDialogue.objects.get(pk=d.pk).updated_at, before)
        # And a published dialogue can be switched to the re-ask.
        other = dialogue(self.reader, publish_consent=True)
        self.publish(self.ed, other)
        r = self.rd.patch(f'/api/socrates/dialogues/{other.pk}/', {'recurring_weekly': True}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['recurring_weekly'])

    def test_a_readers_offer_is_listed_past_the_editors_newest(self):
        from core.views import socrates_answers
        offered = dialogue(self.reader, publish_consent=True)
        SocratesDialogue.objects.filter(pk=offered.pk).update(created_at=timezone.now() - timedelta(days=60))
        mine = [dialogue(self.editor, question=f'Question {i}') for i in range(3)]
        # Created in the same instant they tie on created_at; give each its own.
        for i, d in enumerate(mine):
            SocratesDialogue.objects.filter(pk=d.pk).update(created_at=timezone.now() - timedelta(minutes=10 - i))
        with mock.patch.object(socrates_answers, 'QUEUE_LIMIT', 2):
            ids = [r['id'] for r in self.ed.get('/api/admin/socrates-answers/').json()['results']]
        self.assertEqual(ids, [offered.pk, mine[-1].pk])

    def test_the_public_dates_are_the_publication(self):
        d = dialogue(self.editor)
        self.publish(self.ed, d)
        add_turns(d, 'And the next hole?', 'AG-2 returned 3 m at 1 g/t.')
        SocratesDialogue.objects.filter(pk=d.pk).update(updated_at=timezone.now() + timedelta(days=1))
        publishing.clear_public_cache()
        stored = SocratesDialogue.objects.get(pk=d.pk)
        row = self.anon.get('/api/socrates/public/').json()['results'][0]
        self.assertEqual(row['updated_at'], stored.published_at.isoformat())
        body = self.anon.get(f"/api/socrates/public/{row['slug']}/").json()
        self.assertEqual(body['updated_at'], stored.published_at.isoformat())


class ScreenWordsTests(SimpleTestCase):
    """The two word lists against the sentences that were on file."""

    def test_nothing_on_file(self):
        for text in (
            "I don't have the deal terms in the database — the full text of this release hasn't been processed",
            "American West Metals doesn't appear in the platform's database",
            "I couldn't find a release that names it",
            # The ten read after the first batch: these two were unflagged.
            'No match anywhere on the platform. "Core shack" isn\'t a term the glossary defines',
            "there's no guide describing it — it isn't a feature of Junior Mining Intelligence",
            "Barrick Gold isn't a covered company on this platform (it's a senior producer)",
            "a senior gold-copper producer, not a company tracked on Junior Mining Intelligence's platform",
        ):
            self.assertTrue(publishing._NOTHING_RE.search(text), text)
        self.assertFalse(publishing._NOTHING_RE.search(
            'Hole YAR-45 returned 399.9 m at 0.45 g/t AuEq from surface.'))

    def test_a_view_on_a_stock(self):
        for text in (
            "what is going on with BAY's stock price? Should I buy?",
            'Is BAY an investable company?',
            'Aston Bay is cash-strapped and technically insolvent on a working-capital basis',
            'large enough reserves to interest a takeover bid',
        ):
            self.assertTrue(publishing._OPINION_RE.search(text), text)
        self.assertFalse(publishing._OPINION_RE.search(
            'Red Canyon closed a flow-through private placement at C$0.20 per share.'))

    def test_an_answer_that_stops_mid_table(self):
        cut = ("Placements on file:\n\n| Company | Announced |\n|---|---|\n"
               "| Kenorland Minerals (KLD) | Oct 22, 2026 |\n| NiCan Ltd (NICN) | Oct")
        self.assertTrue(publishing._ends_mid_table(cut))
        self.assertFalse(publishing._ends_mid_table(cut + " 20, 2026 |"))
        self.assertFalse(publishing._ends_mid_table("Hole AG-1 returned 10 m at 2 g/t gold."))
        self.assertFalse(publishing._ends_mid_table(""))

    def test_question_key(self):
        self.assertEqual(publishing.question_key('What is Acme Gold worth?'),
                         publishing.question_key('what is acme gold worth'))


class PublicQuestionTests(PublishingBase):
    """The editor corrects the wording of a question for the public page
    (2026-12-06, the owner): a typo stays in the first bubble when only the
    heading can be changed. The reader's own dialogue is never altered."""

    def setUp(self):
        super().setUp()
        self.d = dialogue(self.editor, question='What did Acme Gold just reprot from the drill bit?')
        self.q = self.d.turns.get(role='user')
        self.a = self.d.turns.get(role='assistant')

    def patch(self, **body):
        return self.ed.patch(f'/api/admin/socrates-answers/{self.d.pk}/', body, format='json')

    def public(self):
        return self.anon.get(f'/api/socrates/public/{self.d.public_slug}/').json()

    def test_the_public_page_shows_the_corrected_wording_and_the_owner_keeps_the_typed_one(self):
        self.assertEqual(self.publish(self.ed, self.d).status_code, 200)
        self.d.refresh_from_db()
        r = self.patch(public_questions={str(self.q.id): 'What did Acme Gold just report from the drill bit?'})
        self.assertEqual(r.status_code, 200)
        shown = [t for t in self.public()['turns'] if t['role'] == 'user'][0]['content']
        self.assertEqual(shown, 'What did Acme Gold just report from the drill bit?')
        self.q.refresh_from_db()
        self.assertEqual(self.q.content, 'What did Acme Gold just reprot from the drill bit?')
        row = [t for t in r.json()['turns'] if t['id'] == self.q.id][0]
        self.assertEqual(row['public_question'], 'What did Acme Gold just report from the drill bit?')
        self.assertEqual(row['content'], self.q.content)

    def test_blank_or_the_typed_question_puts_it_back_and_a_stranger_turn_is_refused(self):
        self.assertEqual(self.publish(self.ed, self.d).status_code, 200)
        self.patch(public_questions={str(self.q.id): 'Something else entirely?'})
        self.assertEqual(self.patch(public_questions={str(self.q.id): ''}).status_code, 200)
        self.q.refresh_from_db()
        self.assertEqual(self.q.public_question, '')
        self.patch(public_questions={str(self.q.id): 'Corrected?'})
        self.patch(public_questions={str(self.q.id): self.q.content})
        self.q.refresh_from_db()
        self.assertEqual(self.q.public_question, '')
        # An answer's id, or another dialogue's turn, is not a question of this one.
        other = dialogue(self.reader)
        for bad in (self.a.id, other.turns.get(role='user').id):
            self.assertEqual(self.patch(public_questions={str(bad): 'x'}).status_code, 400)
        self.assertEqual(self.patch(public_questions=['not', 'a', 'map']).status_code, 400)

    def test_only_the_editor_may_correct_it(self):
        r = self.rd.patch(f'/api/admin/socrates-answers/{self.d.pk}/',
                          {'public_questions': {str(self.q.id): 'x'}}, format='json')
        self.assertIn(r.status_code, (403, 404))
        self.q.refresh_from_db()
        self.assertEqual(self.q.public_question, '')

    def test_clean_public_question_collapses_spaces_and_caps_the_length(self):
        self.assertEqual(publishing.clean_public_question('  a   b \n c  '), 'a b \n c')
        self.assertEqual(len(publishing.clean_public_question('x' * 5000)), publishing.PUBLIC_QUESTION_MAX)
