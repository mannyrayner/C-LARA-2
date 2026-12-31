"""Changing presentation must leave accepted words and earlier audio intact."""
from contextlib import closing
from unittest.mock import patch

from django.test import Client, TestCase

from community_dictionary.models import Contribution, Participation, WithdrawalHold
from community_dictionary.services import accept
from community_dictionary.storage import path_for
from . import test_public_browsing as browsing
from . import test_workflow as workflow


class EditorialTests(TestCase):
    url = browsing.PublicBrowsingTests.url
    add_media = browsing.PublicBrowsingTests.add_media
    make_entry = browsing.PublicBrowsingTests.make_entry

    def setUp(self):
        workflow.WorkflowTests.setUp(self)
        self.reader = Client()
        self.author = Client()
        self.author.force_login(self.owner)
        self.dictionary.public_browsing_enabled = True
        self.dictionary.save()
        self.passage = self.make_entry('First line, Second line.', kind='sentence')
        self.page = self.url('review', self.passage.current_text_id)
        self.lines = dict(action='verse', previous='', lines='First line,\r\nSecond line.')
        self.word = self.make_entry('stretch', 'extend')
        self.sound = self.add_media(self.word, 'audio', provenance={
            'origin': 'synthetic', 'language': self.dictionary.language,
            'source_text': self.word.word, 'source_text_id': self.word.current_text_id,
            'source_meaning_id': self.word.current_meaning_id})
        self.review = self.url('review', self.sound.pk)
        self.edit_meaning('open wide')
        self.confirm = dict(action='confirm-pronunciation', heard='yes',
                            text=self.word.current_text_id, meaning=self.word.current_meaning_id)

    def edit_meaning(self, gloss):
        change = Contribution.objects.create(entry=self.word, kind='text', text_field='meaning',
            author=self.owner, meaning=gloss, base_version=self.word.meaning_version)
        accept(change, self.owner)
        self.word.refresh_from_db()

    def test_line_breaks_only_change_the_reading_layout(self):
        p = self.passage
        sound = self.add_media(p, 'audio', provenance={'origin': 'synthetic',
            'source_text': p.word, 'language': self.dictionary.language})
        before = (p.word, p.current_text_id, p.text_version)
        self.assertContains(self.author.get(self.url('entry', p.pk)), 'Set verse line breaks')
        self.assertEqual(self.author.post(self.page, self.lines).status_code, 302)
        for client, name in ((self.reader, 'public-entry'), (self.author, 'entry')):
            response = client.get(self.url(name, p.pk))
            self.assertContains(response, '<span class="verse-line">First line,</span>')
            self.assertContains(response, '<span class="verse-line">Second line.</span>')
        p.refresh_from_db()
        self.assertEqual(before, (p.word, p.current_text_id, p.text_version))
        with closing(self.reader.get(self.url('public-media', sound.pk))) as response:
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.author.post(self.page, self.lines).status_code, 409)
        self.assertEqual(self.author.post(self.page, dict(self.lines, lines=p.word, previous='2')).status_code, 302)
        self.assertNotContains(self.reader.get(self.url('public-entry', p.pk)), 'verse-line')

    def test_layout_refuses_noneditor_stale_and_altered_words(self):
        self.assertEqual(self.client.post(self.page, self.lines).status_code, 404)
        for text in ('Other line', 'First line,\n\nSecond line.', 'First line, Second line!'):
            self.assertEqual(self.author.post(self.page, dict(self.lines, lines=text)).status_code, 409)
        new = Contribution.objects.create(entry=self.passage, author=self.owner, kind='text',
            text_field='word', word='New text', base_version=self.passage.text_version)
        accept(new, self.owner)
        self.assertEqual(self.author.post(self.page, self.lines).status_code, 409)

    def test_listen_then_restore_without_changing_the_original(self):
        previous = self.sound.provenance.copy()
        self.assertContains(self.author.get(self.url('entry', self.word.pk)), 'Use this recording again')
        self.assertNotContains(self.client.get(self.url('entry', self.word.pk)), 'Use this recording again')
        self.assertEqual(self.reader.get(self.url('public-media', self.sound.pk)).status_code, 404)
        self.assertEqual(self.author.post(self.review, self.confirm).status_code, 302)
        new = self.word.contributions.get(kind='audio', shared_from=self.sound)
        self.sound.refresh_from_db()
        self.assertEqual(previous, self.sound.provenance)
        self.assertNotEqual(new.file_path, self.sound.file_path)
        self.assertEqual(new.controlled_by_id, self.sound.author_id)
        self.assertEqual(new.source_dependencies.count(), 3)
        self.assertEqual(self.reader.get(self.url('public-media', self.sound.pk)).status_code, 404)
        target = self.url('public-media', new.pk)
        self.assertContains(self.reader.get(self.url('public-word', self.word.pk)), target)
        with closing(self.reader.get(target)) as response:
            self.assertEqual(b''.join(response.streaming_content), path_for(self.sound.file_path).read_bytes())
        self.assertEqual(self.author.post(self.review, self.confirm).status_code, 409)
        self.edit_meaning('change again')
        self.assertEqual(self.reader.get(target).status_code, 404)

    def test_rejects_unconfirmed_unauthorised_and_stale_audio(self):
        self.assertEqual(self.client.post(self.review, self.confirm).status_code, 404)
        for args in (dict(heard=''), dict(text=''), dict(meaning='')):
            self.assertEqual(self.author.post(self.review, {**self.confirm, **args}).status_code, 409)
        self.edit_meaning('a different sense')
        self.assertEqual(self.author.post(self.review, self.confirm).status_code, 409)

    def test_unavailable_or_unrelated_clips_do_not_return(self):
        original = self.sound.provenance.copy()
        for args in (dict(language='French'), dict(source_text='different'), dict(sentence_form=1),
                     dict(origin='reviewed_recording')):
            self.sound.provenance = {**original, **args}
            self.sound.save()
            self.assertEqual(self.author.post(self.review, self.confirm).status_code, 409)
        self.sound.provenance = original
        self.sound.save()
        hold = Participation.objects.create(dictionary=self.dictionary, user=self.third, withdrawn=True)
        WithdrawalHold.objects.create(contribution=self.sound, participation=hold)
        self.assertEqual(self.author.post(self.review, self.confirm).status_code, 409)

    def test_failed_copy_keeps_only_original_file(self):
        directory = path_for(self.sound.file_path).parent
        before = set(directory.iterdir())
        with patch('community_dictionary.editorial.accept', side_effect=OSError):
            self.assertEqual(self.author.post(self.review, self.confirm).status_code, 409)
        self.assertEqual(before, set(directory.iterdir()))
        self.assertEqual(self.word.contributions.filter(kind='audio').count(), 1)

    def test_withdrawing_original_contributor_hides_the_copy(self):
        from community_dictionary.participation import withdraw_all
        self.assertEqual(self.author.post(self.review, self.confirm).status_code, 302)
        new = self.word.contributions.get(kind='audio', shared_from=self.sound)
        withdraw_all(self.member, self.dictionary.pk, 0)
        self.assertEqual(self.reader.get(self.url('public-media', new.pk)).status_code, 404)

    def test_new_wording_does_not_inherit_old_breaks(self):
        self.assertEqual(self.author.post(self.page, self.lines).status_code, 302)
        new = Contribution.objects.create(entry=self.passage, author=self.owner, kind='text',
            text_field='word', word='One new line.', base_version=self.passage.text_version)
        accept(new, self.owner)
        page = self.reader.get(self.url('public-entry', self.passage.pk))
        self.assertContains(page, 'One new line.')
        self.assertNotContains(page, 'verse-line')
