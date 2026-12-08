"""Presentation changes preserve content and the existing access boundaries."""
import json
import uuid
import zipfile
from io import BytesIO
from unittest.mock import patch

from django.core import serializers
from django.test import Client, TestCase

from community_dictionary import capture, image_copy, lemma_images, practice, public_practice
from community_dictionary.forms import DictionaryForm, DictionarySettingsForm
from community_dictionary.models import Contribution, ContributionPreference, Dictionary, Entry, LemmaImage, Membership, Participation, WithdrawalHold
from community_dictionary.storage import prepare_upload, write_upload
from . import test_workflow as workflow


class SimpleDictionaryTests(TestCase):
    def setUp(self):
        workflow.WorkflowTests.setUp(self)
        self.client.force_login(self.owner)
        self.dictionary.presentation_mode = 'simple'
        self.dictionary.public_browsing_enabled = True
        self.dictionary.save()
        self.first = self.word('Det sjunde inseglet', 'The Seventh Seal', 'Films')
        self.second = self.word('Det sjunde inseglet', 'A distinct entry with the same title', 'Films')
        self.missing = self.word('Oj då!', 'Oh dear!', 'Expressions')
        self.sentence = self.word('A hidden sentence about Bergman.', 'Sentence-only search marker', 'Sentences', 'sentence')
        self.main = self.media(self.first, 'image')
        self.shared = self.media(self.first, 'image')
        self.first.selected_image = self.main
        self.first.save(update_fields=['selected_image'])
        LemmaImage.objects.create(entry=self.first, requested_by=self.owner, image=self.shared,
            status='ready', suitability='clue', snapshot=lemma_images.basis(self.first))
        self.audio = self.media(self.first, 'audio')
        self.visitor = Client()

    url = workflow.WorkflowTests.url

    def word(self, word, meaning, category, kind='word'):
        e = Entry.objects.create(dictionary=self.dictionary, created_by=self.owner, entry_type=kind)
        for field, value in [('word', word), ('meaning', meaning), ('category', category)]:
            capture.component(e, self.owner, field, value, {})
        return e

    def media(self, entry, kind, **values):
        upload = workflow.picture() if kind == 'image' else workflow.recording()
        return Contribution.objects.create(entry=entry, author=self.owner, kind=kind, status='accepted',
            **write_upload(prepare_upload(upload, kind), self.dictionary.pk, []), **values)

    def mode(self, mode, client=None):
        return (client or self.client).post(self.url('settings'), {
            'name': self.dictionary.name, 'language': 'Swedish', 'text_direction': 'auto',
            'presentation_mode': mode})

    def test_defaults_and_creation_form(self):
        self.assertEqual(Dictionary().presentation_mode, 'full')
        self.assertEqual(DictionaryForm()['presentation_mode'].value(), 'full')
        data = {'name': 'A simple new dictionary', 'language': 'Swedish', 'presentation_mode': 'simple'}
        form = DictionaryForm(data)
        self.assertTrue(form.is_valid(), form.errors)
        d = form.save(commit=False); d.owner = self.owner; d.save()
        self.assertTrue(d.is_simple)
        self.assertEqual(self.client.get(self.url('settings')).context['settings_form']['presentation_mode'].value(), 'simple')
        invalid = DictionaryForm({**data, 'presentation_mode': 'other'})
        self.assertFalse(invalid.is_valid())

    def test_legacy_form_omission_preserves_mode(self):
        form = DictionarySettingsForm({'name': self.dictionary.name, 'language': 'Swedish', 'text_direction': 'auto'}, instance=self.dictionary)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().presentation_mode, 'simple')

    def test_one_collection_visible_words_totals_search_and_categories(self):
        for client, route in [(self.client, 'dictionary'), (self.visitor, 'public-dictionary')]:
            page = client.get(self.url(route), {'view': 'sentences'})
            self.assertTemplateUsed(page, 'community_dictionary/simple_collection.html')
            self.assertEqual(page.context['page'].paginator.count, 3)
            self.assertEqual([r['id'] for r in page.context['rows']].count(self.first.pk), 1)
            self.assertEqual(len([r for r in page.context['rows'] if r['word'] == 'Det sjunde inseglet']), 2)
            self.assertNotContains(page, 'A hidden sentence')
            for control in ['browse-modes', 'Start reading', '>Sentences</a>']:
                self.assertNotContains(page, control)
            self.assertNotIn('Sentences', list(page.context['categories']))
            found = client.get(self.url(route), {'q': 'Seventh', 'category': 'Films'})
            self.assertEqual(found.context['page'].paginator.count, 1)
            self.assertEqual(client.get(self.url(route), {'q': 'Sentence-only'}).context['page'].paginator.count, 0)

    def test_same_authoritative_picture_in_member_public_detail_and_practice(self):
        for client, collection, detail in [(self.client, 'dictionary', 'entry'), (self.visitor, 'public-dictionary', 'public-entry')]:
            browse = client.get(self.url(collection))
            row = next(r for r in browse.context['rows'] if r['id'] == self.first.pk)
            opened = client.get(self.url(detail, self.first.pk))
            self.assertEqual(row['image'].pk, self.shared.pk)
            self.assertEqual(opened.context['row']['image_url'], row['image_url'])
            self.assertNotContains(opened, 'Word page →')
            self.assertNotContains(opened, 'Describe a picture')
        for catalog in (practice.catalogue, public_practice.catalogue):
            rows, _, _ = catalog(self.dictionary)
            self.assertEqual(next(r for r in rows if r['id'] == self.first.pk)['picture_ids'], [self.shared.pk])

    def test_fallback_and_no_withdrawn_or_rejected_image(self):
        self.shared.status = 'withdrawn'; self.shared.save(update_fields=['status'])
        page = self.client.get(self.url('entry', self.first.pk))
        self.assertEqual(page.context['image'].pk, self.main.pk)
        self.main.status = 'rejected'; self.main.save(update_fields=['status'])
        self.assertIsNone(self.client.get(self.url('entry', self.first.pk)).context['image'])

    def test_illustration_does_not_become_quiz_clue(self):
        LemmaImage.objects.filter(entry=self.first).update(suitability='illustration')
        for catalog in (practice.catalogue, public_practice.catalogue):
            rows, _, _ = catalog(self.dictionary)
            self.assertEqual(next(r for r in rows if r['id'] == self.first.pk)['picture_ids'], [])
        self.assertEqual(self.client.get(self.url('entry', self.first.pk)).context['image'].pk, self.shared.pk)

    def test_current_audio_and_missing_media_never_generate(self):
        self.audio.provenance = {'origin': 'synthetic', 'source_text': 'old title', 'language': 'Swedish'}
        self.audio.save(update_fields=['provenance'])
        with patch('community_dictionary.lemma_images.automatic') as pictures, patch('community_dictionary.tts.synthesize') as tts:
            for client, route in [(self.client, 'dictionary'), (self.visitor, 'public-dictionary')]:
                rows = client.get(self.url(route)).context['rows']
                self.assertIsNone(next(r for r in rows if r['id'] == self.first.pk)['audio'])
                self.assertIn(self.missing.pk, [r['id'] for r in rows])
            pictures.assert_not_called(); tts.assert_not_called()
        human = self.media(self.first, 'audio')
        self.assertEqual(self.client.get(self.url('entry', self.first.pk)).context['row']['audio'].pk, human.pk)

    def test_member_and_public_word_bookmarks_use_same_detail(self):
        for client, route in [(self.client, 'word'), (self.client, 'entry'), (self.visitor, 'public-word'), (self.visitor, 'public-entry')]:
            page = client.get(self.url(route, self.first.pk), {'q': 'Seventh', 'category': 'Films'})
            self.assertTemplateUsed(page, 'community_dictionary/simple_entry.html')
            self.assertIn('q=Seventh', page.context['back_url'])
            self.assertIn('category=Films', page.context['back_url'])
        # Historical sentence bookmarks still obey their original access rules.
        self.assertEqual(self.client.get(self.url('entry', self.sentence.pk)).status_code, 200)
        self.assertEqual(self.visitor.get(self.url('public-entry', self.sentence.pk)).status_code, 200)

    def test_ordinary_contribution_ignores_but_retains_full_workflow_preference(self):
        pref = ContributionPreference.objects.create(dictionary=self.dictionary, user=self.owner, mode='guided')
        page = self.client.get(self.url('new'))
        self.assertEqual(page.status_code, 200)
        self.assertTemplateUsed(page, 'community_dictionary/contribute.html')
        result = self.client.post(self.url('new'), {'submission_id': str(uuid.uuid4()), 'word': 'Sommarnattens leende',
            'meaning': 'Smiles of a Summer Night', 'category': 'Films', 'publish_now': 'on'})
        self.assertEqual(result.status_code, 302)
        made = Entry.objects.latest('pk')
        self.assertEqual(made.entry_type, 'word')
        self.assertEqual(made.word, 'Sommarnattens leende')
        pref.refresh_from_db(); self.assertEqual(pref.mode, 'guided')
        self.assertNotIn('guided', result.url)

    def test_owner_coowner_settings_permissions_and_private_preservation(self):
        self.dictionary.public_browsing_enabled = False; self.dictionary.discoverable = False; self.dictionary.save()
        for role in ('member', 'editor', 'coordinator', 'co_owner'):
            Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(role=role)
            self.client.force_login(self.member)
            result = self.mode('full')
            self.assertEqual(result.status_code, 302 if role == 'co_owner' else 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.mode('simple').status_code, 302)
        self.dictionary.refresh_from_db()
        self.assertTrue(self.dictionary.is_simple)
        self.assertFalse(self.dictionary.public_browsing_enabled)
        self.assertFalse(self.dictionary.discoverable)
        self.assertEqual(self.visitor.get(self.url('public-dictionary')).status_code, 404)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url('dictionary')).status_code, 404)
        self.assertEqual(self.client.get(self.url('media', self.shared.pk)).status_code, 404)

    def test_full_simple_full_preserves_content_history_and_full_views(self):
        before = list(Entry.objects.filter(dictionary=self.dictionary).values())
        parts = list(Contribution.objects.filter(entry__dictionary=self.dictionary).values())
        self.assertEqual(self.mode('full').status_code, 302)
        full = self.client.get(self.url('dictionary'), {'view': 'sentences'})
        self.assertTemplateUsed(full, 'community_dictionary/dictionary.html')
        self.assertContains(full, self.sentence.word)
        self.assertEqual(self.mode('simple').status_code, 302)
        self.assertEqual(self.mode('full').status_code, 302)
        self.assertEqual(before, list(Entry.objects.filter(dictionary=self.dictionary).values()))
        self.assertEqual(parts, list(Contribution.objects.filter(entry__dictionary=self.dictionary).values()))

    def test_export_restore_legacy_default_and_picture_copy(self):
        response = self.client.get(self.url('export'))
        with zipfile.ZipFile(BytesIO(b''.join(response.streaming_content))) as bundle:
            records = json.loads(bundle.read('records.json'))
        record = next(r for r in records if r['model'] == 'community_dictionary.dictionary')
        self.assertEqual(record['fields']['presentation_mode'], 'simple')
        restored = list(serializers.deserialize('json', json.dumps([record])))[0].object
        self.assertTrue(restored.is_simple)
        del record['fields']['presentation_mode']
        legacy = list(serializers.deserialize('json', json.dumps([record])))[0].object
        self.assertEqual(legacy.presentation_mode, 'full')
        copied = image_copy.create(self.dictionary, self.owner, 'Simple picture copy')
        self.assertTrue(copied.is_simple)
        self.assertFalse(copied.public_browsing_enabled)
        self.assertFalse(copied.discoverable)

    def test_shared_picture_replacement_keeps_one_selection(self):
        result = self.client.post(self.url('word-picture', self.first.pk), {
            'submission_id': str(uuid.uuid4()), 'revision': LemmaImage.objects.get(entry=self.first).revision, 'action': 'select', 'image_id': self.main.pk})
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.client.get(self.url('entry', self.first.pk)).context['image'].pk, self.main.pk)
        self.assertEqual(self.visitor.get(self.url('public-entry', self.first.pk)).context['image'].pk, self.main.pk)

    def test_withdrawal_holds_filter_text_and_media_for_members_and_visitors(self):
        state = Participation.objects.create(dictionary=self.dictionary, user=self.third, withdrawn=True)
        WithdrawalHold.objects.create(participation=state, contribution=self.shared)
        for client, route in [(self.client, 'entry'), (self.visitor, 'public-entry')]:
            self.assertEqual(client.get(self.url(route, self.first.pk)).context['image'].pk, self.main.pk)
        WithdrawalHold.objects.create(participation=state, contribution=self.first.current_text)
        for client, route in [(self.client, 'dictionary'), (self.visitor, 'public-dictionary')]:
            self.assertNotIn(self.first.pk, [r['id'] for r in client.get(self.url(route)).context['rows']])

    def test_settings_tools_and_practice_do_not_offer_sentence_workflows(self):
        for route in ['dictionary', 'tools', 'practice', 'settings']:
            page = self.client.get(self.url(route))
            for target in ['capture-start', 'guided-start', 'writing-start', 'forms-start', 'batch-descriptions', 'reading-sequences']:
                self.assertNotContains(page, self.url(target))
        self.assertContains(self.client.get(self.url('dictionary')), self.url('settings'))

    def test_simple_creation_requires_word_and_settings_labels_are_accessible(self):
        response = self.client.post(self.url('new'), {'submission_id': str(uuid.uuid4()), 'meaning': 'Missing word'})
        self.assertEqual(response.status_code, 400)
        page = self.client.get(self.url('settings'))
        self.assertContains(page, 'for="id_presentation_mode"')
        self.assertContains(page, 'Full dictionary restores sentence browsing and tools.')

    def test_missing_files_fall_back_without_playable_broken_controls(self):
        from community_dictionary.storage import path_for
        path_for(self.shared.file_path).unlink()
        path_for(self.audio.file_path).unlink()
        response = self.client.get(self.url('entry', self.first.pk))
        self.assertEqual(response.context['image'].pk, self.main.pk)
        self.assertIsNone(response.context['row']['audio'])
        self.assertNotContains(response, 'data-word-listen')

    def test_held_audio_is_not_in_simple_games_or_media_endpoints(self):
        state = Participation.objects.create(dictionary=self.dictionary, user=self.third, withdrawn=True)
        WithdrawalHold.objects.create(participation=state, contribution=self.audio)
        for catalog in (practice.catalogue, public_practice.catalogue):
            rows, _, _ = catalog(self.dictionary)
            self.assertFalse(next(r for r in rows if r['id'] == self.first.pk)['audio'])
        for route in ['media', 'practice-media']:
            self.assertEqual(self.client.get(self.url(route, self.audio.pk)).status_code, 404)
