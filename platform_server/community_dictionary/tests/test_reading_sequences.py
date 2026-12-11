"""Story navigation, editor operations, visibility boundaries and preservation."""
import io
import json
import zipfile

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from community_dictionary import reading
from community_dictionary.models import Contribution, Dictionary, Entry, Membership, ReadingSequence, ReadingSequenceItem
from community_dictionary.services import Conflict, accept
from . import test_workflow as workflow


class ReadingSequenceTests(TestCase):
    def setUp(self):
        workflow.WorkflowTests.setUp(self)
        self.client.force_login(self.owner)
        self.dictionary.public_browsing_enabled = True
        self.dictionary.save(update_fields=['public_browsing_enabled'])
        self.visitor = Client()

    def test_reader_controls_localise_without_changing_sequence_label_or_text(self):
        first, second = self.sentence('Nel mezzo del cammin'), self.sentence('Mi ritrovai')
        self.sequence([first, second], label='Inferno · Canto I')
        for language, start, end, position in [
                ('fr', 'Commencer la lecture', 'Aller à la fin', '1 sur 2'),
                ('sk', 'Začať čítať', 'Prejsť na koniec', '1 z 2')]:
            with self.subTest(language=language):
                self.client.cookies['community_ui_language'] = language
                self.assertContains(self.client.get(self.url('dictionary')), start)
                page = self.client.get(self.url('entry', first.pk))
                for value in [end, position, first.word, 'Inferno · Canto I']:
                    self.assertContains(page, value)
        first.refresh_from_db()
        self.assertEqual(first.word, 'Nel mezzo del cammin')

    def url(self, name, *args, dictionary=None):
        return reverse('community_dictionary:' + name, args=[(dictionary or self.dictionary).pk, *args])

    def sentence(self, text, *, dictionary=None, kind='sentence', author=None):
        entry = Entry.objects.create(dictionary=dictionary or self.dictionary,
            created_by=author or self.owner, entry_type=kind)
        part = Contribution.objects.create(entry=entry, author=author or self.owner,
            kind='text', text_field='word', word=text)
        accept(part, self.owner)
        entry.refresh_from_db()
        return entry

    def sequence(self, entries, label='', existing=None):
        self.dictionary.refresh_from_db()
        return reading.save_sequence(self.dictionary, self.owner,
            self.dictionary.reading_revision, label, entries, existing.pk if existing else None)

    def move(self, entry, placement, relative=None):
        self.dictionary.refresh_from_db()
        return reading.move_sentence(self.dictionary, self.owner,
            self.dictionary.reading_revision, entry, placement, relative)

    def order(self, sequence):
        return list(sequence.items.values_list('entry_id', flat=True))

    def test_no_order_and_isolated_sentence_do_not_offer_start(self):
        a = self.sentence('An ordinary sentence')
        self.assertEqual(reading.paths(self.dictionary), [])
        for client, route in [(self.client, 'dictionary'), (self.visitor, 'public-dictionary')]:
            self.assertNotContains(client.get(self.url(route)), 'Start reading')
        self.sequence([a], 'A one-sentence draft')
        self.assertEqual(reading.paths(self.dictionary), [])
        self.assertIsNone(reading.navigation(self.dictionary, a))
        self.assertNotContains(self.visitor.get(self.url('public-dictionary')), 'A one-sentence draft')
        for client, route in [(self.client, 'entry'), (self.visitor, 'public-entry')]:
            self.assertNotContains(client.get(self.url(route, a.pk)), 'reading_navigation.js')

    def test_reader_audio_is_at_the_top_of_the_passage_outside_navigation(self):
        first, second = self.sentence('Opening passage'), self.sentence('Next passage')
        self.sequence([first, second], 'Our story')
        recording = Contribution.objects.create(entry=first, author=self.owner,
            controlled_by=self.owner, kind='audio', status='accepted',
            file_path='fixtures/reading.wav', mime_type='audio/wav')
        for client, route, media in [(self.client, 'entry', 'media'),
                                     (self.visitor, 'public-entry', 'public-media')]:
            with self.subTest(route=route):
                response = client.get(self.url(route, first.pk))
                self.assertEqual(response.status_code, 200)
                html = response.content.decode().split('<details class="panel" id="entry-options">', 1)[0]
                source = 'src="' + self.url(media, recording.pk) + '"'
                self.assertEqual(html.count('class="reading-audio"'), 1)
                self.assertEqual(html.count(source), 1)
                self.assertLess(html.index('class="reading-navigation"'), html.index('<h1'))
                navigation_html = html.split('class="reading-navigation"', 1)[1].split('</section>', 1)[0]
                self.assertNotIn('class="reading-audio"', navigation_html)
                self.assertLess(html.index('class="reading-passage"'), html.index('class="reading-audio"'))
                self.assertLess(html.index(source), html.index('<h1'))
                self.assertContains(response, 'Next passage', count=0)
                self.assertContains(response, 'Listen to Opening passage')

    def test_page_number_form_and_jumps_work_in_member_and_public_views(self):
        entries = [self.sentence(text) for text in ['Opening', 'Middle', 'Ending']]
        self.sequence(entries, 'Our story')
        self.dictionary.refresh_from_db()
        revision = self.dictionary.reading_revision
        for client, route in [(self.client, 'entry'), (self.visitor, 'public-entry')]:
            with self.subTest(route=route):
                response = client.get(self.url(route, entries[0].pk))
                self.assertContains(response, 'id="reading-page-number"', count=1)
                self.assertContains(response, 'name="reading_page" inputmode="numeric" min="1" max="3"')
                self.assertContains(response, 'for="reading-page-number">Go to page')
                for number, target in enumerate(entries, 1):
                    jump = client.get(self.url(route, entries[0].pk), {'reading_page': number})
                    self.assertRedirects(jump, self.url(route, target.pk))
                arrived = client.get(self.url(route, entries[1].pk))
                self.assertEqual(arrived.context['reading_navigation']['position'], 2)
        self.dictionary.refresh_from_db()
        self.assertEqual(self.dictionary.reading_revision, revision)

    def test_invalid_page_numbers_leave_the_passage_with_an_accessible_error(self):
        first, second = self.sentence('Opening'), self.sentence('Ending')
        self.sequence([first, second])
        for client, route in [(self.client, 'entry'), (self.visitor, 'public-entry')]:
            for value in ['', '0', '-1', '3', '1.5', 'not a page', '9' * 200, ['1', '2']]:
                with self.subTest(route=route, value=value):
                    response = client.get(self.url(route, first.pk), {'reading_page': value})
                    self.assertEqual(response.status_code, 400)
                    self.assertContains(response, 'Choose a page from 1 to 2.', status_code=400)
                    self.assertContains(response, 'aria-invalid="true" aria-describedby="reading-page-error"', status_code=400)
                    self.assertContains(response, '<h1', status_code=400)
                    self.assertNotIn('Location', response)

    def test_page_jumps_skip_withdrawn_passages_and_stay_in_the_current_story(self):
        first, hidden, last, other, other_end = [self.sentence(text) for text in
            ['Opening', 'Withdrawn secret', 'Ending', 'Another story', 'Another ending']]
        self.sequence([first, hidden, last], 'First story')
        self.sequence([other, other_end], 'Second story')
        Contribution.objects.filter(pk=hidden.current_text_id).update(status='withdrawn')
        for client, route in [(self.client, 'entry'), (self.visitor, 'public-entry')]:
            self.assertRedirects(client.get(self.url(route, first.pk), {'reading_page': 2}),
                                 self.url(route, last.pk))
            response = client.get(self.url(route, first.pk), {'reading_page': 3})
            self.assertEqual(response.status_code, 400)
            self.assertNotContains(response, 'Withdrawn secret', status_code=400)
            self.assertNotContains(response, self.url(route, other.pk), status_code=400)

    def test_page_jump_preserves_membership_and_public_access_boundaries(self):
        first, second = self.sentence('Opening'), self.sentence('Ending')
        self.sequence([first, second])
        stranger = Client(); stranger.force_login(self.outsider)
        self.assertEqual(stranger.get(self.url('entry', first.pk), {'reading_page': 2}).status_code, 404)
        self.assertRedirects(self.visitor.get(self.url('public-entry', first.pk), {'reading_page': 2}),
                             self.url('public-entry', second.pk))
        self.dictionary.public_browsing_enabled = False
        self.dictionary.save(update_fields=['public_browsing_enabled'])
        self.assertEqual(self.visitor.get(self.url('public-entry', first.pk), {'reading_page': 2}).status_code, 404)
        isolated = self.sentence('Outside any story')
        self.assertEqual(self.client.get(self.url('entry', isolated.pk), {'reading_page': 1}).status_code, 404)

    def test_page_jump_labels_and_errors_use_the_interface_language(self):
        first, second = self.sentence('Opening'), self.sentence('Ending')
        self.sequence([first, second])
        for language, label, error in [
                ('fr', 'Aller à la page', 'Choisissez une page de 1 à 2.'),
                ('sk', 'Prejsť na stranu', 'Vyberte stranu od 1 do 2.')]:
            self.client.cookies['community_ui_language'] = language
            page = self.client.get(self.url('entry', first.pk), {'reading_page': 3})
            self.assertContains(page, label, status_code=400)
            self.assertContains(page, error, status_code=400)

    def test_moving_primary_audio_retains_other_recordings_once(self):
        first, second = self.sentence('First passage'), self.sentence('Second passage')
        self.sequence([first, second])
        recordings = [Contribution.objects.create(entry=first, author=self.owner,
            kind='audio', status='accepted', file_path=f'fixtures/reading-{i}.wav',
            mime_type='audio/wav') for i in range(2)]
        for client, route, media in [(self.client, 'entry', 'media'),
                                     (self.visitor, 'public-entry', 'public-media')]:
            response = client.get(self.url(route, first.pk))
            self.assertContains(response, 'class="reading-audio"', count=1)
            html = response.content.decode().split('<details class="panel" id="entry-options">', 1)[0]
            for recording in recordings:
                self.assertEqual(html.count('src="' + self.url(media, recording.pk) + '"'), 1)

    def test_missing_or_pending_recording_keeps_an_empty_refreshable_reader(self):
        first, second = self.sentence('First passage'), self.sentence('Second passage')
        self.sequence([first, second])
        pending = Contribution.objects.create(entry=first, author=self.owner,
            kind='audio', status='pending', file_path='fixtures/private-pending.wav')
        for client, route in [(self.client, 'entry'), (self.visitor, 'public-entry')]:
            response = client.get(self.url(route, first.pk))
            self.assertContains(response, 'class="reading-audio"', count=1)
            self.assertContains(response, f'data-word-row data-entry-id="{first.pk}"', count=1)
            self.assertNotContains(response, 'data-word-audio')
            html = response.content.decode()
            self.assertLess(html.index('class="reading-navigation"'), html.index('<h1'))
        self.assertNotContains(self.visitor.get(self.url('public-entry', first.pk)),
                               self.url('public-media', pending.pk))

    def test_word_pages_keep_their_existing_audio_layout(self):
        word = self.sentence('A vocabulary word', kind='word')
        recording = Contribution.objects.create(entry=word, author=self.owner,
            kind='audio', status='accepted', file_path='fixtures/word.wav', mime_type='audio/wav')
        for client, route, media in [(self.client, 'word', 'media'),
                                     (self.visitor, 'public-word', 'public-media')]:
            response = client.get(self.url(route, word.pk))
            self.assertNotContains(response, 'class="reading-audio"')
            self.assertContains(response, 'src="' + self.url(media, recording.pk) + '"', count=1)

    def test_dante_chain_has_23_sentences_and_boundaries(self):
        entries = [self.sentence(f'Canto passage {i}') for i in range(23)]
        self.sequence(entries, 'Inferno')
        paths = reading.paths(self.dictionary)
        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0]['start_url'], self.url('entry', entries[0].pk))
        middle = reading.navigation(self.dictionary, entries[11])
        self.assertEqual((middle['label'], middle['position'], middle['total']), ('Inferno', 12, 23))
        self.assertEqual(middle['previous'], self.url('entry', entries[10].pk))
        self.assertEqual(middle['next'], self.url('entry', entries[12].pk))
        self.assertEqual(middle['first'], self.url('entry', entries[0].pk))
        self.assertEqual(middle['last'], self.url('entry', entries[-1].pk))
        first, last = [reading.navigation(self.dictionary, e) for e in [entries[0], entries[-1]]]
        self.assertIsNone(first['first']); self.assertIsNone(first['previous'])
        self.assertIsNone(last['last']); self.assertIsNone(last['next'])
        response = self.client.get(self.url('entry', entries[0].pk))
        self.assertContains(response, 'Inferno')
        self.assertContains(response, '1 of 23')
        self.assertContains(response, 'disabled', count=4)
        public = self.visitor.get(self.url('public-entry', entries[11].pk))
        self.assertEqual(public.context['reading_navigation']['next'], self.url('public-entry', entries[12].pk))
        self.assertContains(public, '12 of 23')

    def test_six_verne_stories_have_independent_labelled_starts(self):
        stories = []
        for n in range(6):
            story = [self.sentence(f'Novel {n}, sentence {i}') for i in range(3)]
            self.sequence(story, f'Novel title {n}')
            stories.append(story)
        isolated = self.sentence('Unassigned sentence')
        self.assertIsNone(reading.navigation(self.dictionary, isolated))
        response = self.visitor.get(self.url('public-dictionary'))
        self.assertEqual(len(response.context['reading_starts']), 6)
        for n, story in enumerate(stories):
            self.assertContains(response, f'Novel title {n}')
            self.assertEqual(reading.navigation(self.dictionary, story[0])['previous'], None)
            self.assertEqual(reading.navigation(self.dictionary, story[-1])['next'], None)
        with self.assertNumQueries(2):
            self.assertEqual(len(reading.paths(self.dictionary)), 6)

    def test_unlabelled_sequence_uses_current_opening_sentence(self):
        a, b = [self.sentence(s) for s in ['Opening', 'Second']]
        sequence = self.sequence([a, b])
        self.assertEqual(reading.paths(self.dictionary)[0]['title'], 'Opening')
        self.move(b, 'before', a)
        self.assertEqual(reading.paths(self.dictionary)[0]['title'], 'Second')
        self.assertEqual(self.order(sequence), [b.pk, a.pk])

    def test_inserting_new_opening_preserves_label_and_content(self):
        a, b, c = [self.sentence(s) for s in ['A', 'B', 'New opening']]
        sequence = self.sequence([a, b], 'The novel')
        before = list(Entry.objects.values('pk', 'word', 'meaning', 'text_version', 'current_text_id'))
        parts = Contribution.objects.count()
        self.move(c, 'before', a)
        sequence.refresh_from_db()
        self.assertEqual(sequence.label, 'The novel')
        self.assertEqual(self.order(sequence), [c.pk, a.pk, b.pk])
        self.assertEqual(before, list(Entry.objects.values('pk', 'word', 'meaning', 'text_version', 'current_text_id')))
        self.assertEqual(Contribution.objects.count(), parts)

    def test_move_between_stories_reconnects_source_without_moving_labels(self):
        a, b, c, d, e = [self.sentence(s) for s in 'ABCDE']
        first = self.sequence([a, b, c], 'First novel')
        second = self.sequence([d, e], 'Second novel')
        self.move(b, 'after', d)
        self.assertEqual(self.order(first), [a.pk, c.pk])
        self.assertEqual(self.order(second), [d.pk, b.pk, e.pk])
        self.assertEqual(reading.navigation(self.dictionary, b)['label'], 'Second novel')
        self.move(a, 'remove')
        self.assertEqual(self.order(first), [c.pk])
        self.assertIsNone(reading.navigation(self.dictionary, c))
        self.assertEqual(len(reading.paths(self.dictionary)), 1)

    def test_move_between_two_unassigned_sentences_creates_sequence(self):
        a, b = [self.sentence(s) for s in 'AB']
        sequence = self.move(b, 'after', a)
        self.assertEqual(self.order(sequence), [a.pk, b.pk])

    def test_bulk_form_preserves_submitted_order_and_escapes_label(self):
        a, b, c = [self.sentence(s) for s in 'ABC']
        response = self.client.post(self.url('reading-sequence-new'), {
            'revision': 0, 'label': '<script>unsafe</script>', 'entries': [str(c.pk), str(a.pk), str(b.pk)]})
        self.assertEqual(response.status_code, 302)
        sequence = ReadingSequence.objects.get()
        self.assertEqual(self.order(sequence), [c.pk, a.pk, b.pk])
        response = self.visitor.get(self.url('public-entry', a.pk))
        self.assertContains(response, '&lt;script&gt;unsafe&lt;/script&gt;')
        self.assertNotContains(response, '<script>unsafe</script>')
        self.assertContains(self.client.get(self.url('reading-sequence-edit', sequence.pk)), 'Move up')

    def test_duplicate_foreign_word_and_already_assigned_choices_are_rejected(self):
        a, b, c = [self.sentence(s) for s in 'ABC']
        other = Dictionary.objects.create(owner=self.owner, name='Other', language='Swedish')
        foreign = self.sentence('Foreign sentence', dictionary=other)
        word = self.sentence('Word page', kind='word')
        for ids in [[a.pk, a.pk], [a.pk, foreign.pk], [a.pk, word.pk]]:
            self.assertEqual(self.client.post(self.url('reading-sequence-new'), {'revision': 0, 'entries': ids}).status_code, 400)
        self.assertFalse(ReadingSequence.objects.exists())
        self.sequence([a, b])
        self.dictionary.refresh_from_db()
        response = self.client.post(self.url('reading-sequence-new'), {
            'revision': self.dictionary.reading_revision, 'entries': [b.pk, c.pk]})
        self.assertEqual(response.status_code, 400)
        with self.assertRaises(Conflict):
            self.sequence([b, c])

    def test_stale_form_cannot_overwrite_a_new_label_or_move(self):
        a, b = [self.sentence(s) for s in 'AB']
        sequence = self.sequence([a, b], 'Original')
        response = self.client.get(self.url('reading-sequence-edit', sequence.pk))
        old_revision = response.context['form'].initial['revision']
        self.sequence([b, a], 'Updated', sequence)
        response = self.client.post(self.url('reading-sequence-edit', sequence.pk), {
            'revision': old_revision, 'entries': [a.pk, b.pk], 'label': 'Stale'})
        self.assertEqual(response.status_code, 409)
        sequence.refresh_from_db()
        self.assertEqual(sequence.label, 'Updated')
        self.assertEqual(self.order(sequence), [b.pk, a.pk])

    def test_editor_coowner_and_owner_can_manage_but_members_cannot(self):
        a, b = [self.sentence(s) for s in 'AB']
        for role in ['editor', 'co_owner']:
            Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(role=role)
            client = Client(); client.force_login(self.member)
            self.assertEqual(client.get(self.url('reading-sequences')).status_code, 200)
        Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(role='member')
        member = Client(); member.force_login(self.member)
        for name, args in [('reading-sequences', []), ('reading-sequence-new', []), ('reading-order', [a.pk])]:
            self.assertEqual(member.get(self.url(name, *args)).status_code, 404)
            self.assertEqual(member.post(self.url(name, *args), {'revision': 0, 'entries': [a.pk, b.pk]}).status_code,
                405 if name == 'reading-sequences' else 404)
        self.assertEqual(self.visitor.post(self.url('reading-sequence-new'), {}).status_code, 302)

    def test_csrf_required_and_permission_rechecked_after_form_load(self):
        a, b = [self.sentence(s) for s in 'AB']
        csrf = Client(enforce_csrf_checks=True); csrf.force_login(self.owner)
        self.assertEqual(csrf.post(self.url('reading-sequence-new'), {'revision': 0, 'entries': [a.pk, b.pk]}).status_code, 403)
        Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(role='editor')
        editor = Client(); editor.force_login(self.member)
        self.assertEqual(editor.get(self.url('reading-sequence-new')).status_code, 200)
        Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(status='inactive')
        self.assertEqual(editor.post(self.url('reading-sequence-new'), {'revision': 0, 'entries': [a.pk, b.pk]}).status_code, 404)
        self.assertFalse(ReadingSequence.objects.exists())

    def test_word_page_and_foreign_sequence_id_are_not_editable_here(self):
        a = self.sentence('A')
        word = self.sentence('Vocabulary', kind='word')
        self.assertIsNone(reading.navigation(self.dictionary, word))
        self.assertEqual(self.client.get(self.url('reading-order', word.pk)).status_code, 404)
        other = Dictionary.objects.create(owner=self.owner, name='Other', language='Swedish')
        foreign = ReadingSequence.objects.create(dictionary=other, created_by=self.owner)
        self.assertEqual(self.client.get(self.url('reading-sequence-edit', foreign.pk)).status_code, 404)
        self.assertEqual(self.client.post(self.url('reading-order', a.pk), {
            'revision': 0, 'placement': 'after', 'relative_to': word.pk}).status_code, 400)

    def test_withdrawn_or_archived_members_are_skipped_without_text_or_count_leak(self):
        a, secret, c = [self.sentence(s) for s in ['A', 'WITHDRAWN SECRET', 'C']]
        self.sequence([a, secret, c], 'Story')
        Contribution.objects.filter(pk=secret.current_text_id).update(status='withdrawn')
        nav = reading.navigation(self.dictionary, a, public=True)
        self.assertEqual((nav['next'], nav['total']), (self.url('public-entry', c.pk), 2))
        response = self.visitor.get(self.url('public-entry', a.pk))
        self.assertNotContains(response, 'WITHDRAWN SECRET')
        self.assertContains(response, '1 of 2')
        self.assertEqual(self.visitor.get(self.url('public-entry', secret.pk)).status_code, 404)
        c.archived = True; c.save(update_fields=['archived'])
        self.assertEqual(reading.paths(self.dictionary, public=True), [])
        self.assertNotContains(self.visitor.get(self.url('public-dictionary')), 'Start reading')

    def test_reordering_preserves_unavailable_members_and_their_slots(self):
        a, hidden, c = [self.sentence(s) for s in 'ABC']
        sequence = self.sequence([a, hidden, c], 'Story')
        hidden.archived = True; hidden.save(update_fields=['archived'])
        self.sequence([c, a], 'Story renamed', sequence)
        self.assertEqual(self.order(sequence), [c.pk, hidden.pk, a.pk])
        hidden.archived = False; hidden.save(update_fields=['archived'])
        self.assertEqual([e['id'] for e in reading.paths(self.dictionary)[0]['entries']], [c.pk, hidden.pk, a.pk])

    def test_malformed_cross_dictionary_members_never_reach_readers(self):
        a, b = [self.sentence(s) for s in 'AB']
        sequence = self.sequence([a, b], 'Story')
        other = Dictionary.objects.create(owner=self.owner, name='Other', language='Swedish')
        foreign = self.sentence('PRIVATE OTHER DICTIONARY', dictionary=other)
        item = ReadingSequenceItem(sequence=sequence, entry=foreign, position=2)
        with self.assertRaises(ValidationError):
            item.full_clean()
        item.save()  # Simulate malformed imported data, bypassing normal services.
        response = self.visitor.get(self.url('public-entry', a.pk))
        self.assertNotContains(response, foreign.word)
        self.assertEqual(response.context['reading_navigation']['total'], 2)

    def test_self_move_and_invalid_actions_do_not_change_order(self):
        a, b = [self.sentence(s) for s in 'AB']
        sequence = self.sequence([a, b])
        with self.assertRaises(Conflict):
            self.move(a, 'after', a)
        self.dictionary.refresh_from_db()
        self.assertEqual(self.client.post(self.url('reading-sequence-edit', sequence.pk), {
            'revision': self.dictionary.reading_revision, 'action': 'invalid', 'entries': [b.pk, a.pk]}).status_code, 400)
        c, d = [self.sentence(s) for s in 'CD']
        self.assertEqual(self.client.post(self.url('reading-sequence-new'), {
            'revision': self.dictionary.reading_revision, 'action': 'dissolve', 'entries': [c.pk, d.pk]}).status_code, 400)
        self.assertEqual(ReadingSequence.objects.count(), 1)
        self.assertEqual(self.order(sequence), [a.pk, b.pk])

    def test_dissolve_keeps_all_dictionary_content(self):
        a, b = [self.sentence(s) for s in 'AB']
        sequence = self.sequence([a, b], 'Story')
        before = (Entry.objects.count(), Contribution.objects.count())
        self.dictionary.refresh_from_db()
        response = self.client.post(self.url('reading-sequence-edit', sequence.pk), {
            'revision': self.dictionary.reading_revision, 'action': 'dissolve'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual((Entry.objects.count(), Contribution.objects.count()), before)
        self.assertFalse(ReadingSequence.objects.exists())
        self.assertEqual(reading.paths(self.dictionary), [])

    def test_export_preserves_label_order_and_creator(self):
        a, b = [self.sentence(s) for s in 'AB']
        sequence = self.sequence([b, a], 'Story label')
        response = self.client.get(self.url('export'))
        with zipfile.ZipFile(io.BytesIO(b''.join(response.streaming_content))) as archive:
            rows = json.loads(archive.read('records.json'))
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 4)
        record = next(r for r in rows if r['model'] == 'community_dictionary.readingsequence')
        self.assertEqual(record['fields']['label'], 'Story label')
        self.assertEqual(record['fields']['created_by'], self.owner.pk)
        items = [r['fields'] for r in rows if r['model'] == 'community_dictionary.readingsequenceitem']
        self.assertEqual([r['entry'] for r in sorted(items, key=lambda r: r['position'])], [b.pk, a.pk])
        self.assertEqual({r['sequence'] for r in items}, {sequence.pk})

