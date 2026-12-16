from pathlib import Path
from unittest.mock import patch
from django.test import override_settings, Client
from django.urls import reverse
from community_dictionary.models import Dictionary, Entry, Contribution
from community_dictionary.services import accept, Conflict
from projects.recorded_dictionary import attach
from .test_recording_selection import RecordingSelectionTests


class RecordingDictionaryTests(RecordingSelectionTests):
    def setUp(self):
        super().setUp()
        self.cdsettings = override_settings(COMMUNITY_DICTIONARY_MEDIA_ROOT=Path(self.tmp.name)/'dictionary')
        self.cdsettings.enable(); self.addCleanup(self.cdsettings.disable)
        self.dictionary = Dictionary.objects.create(owner=self.owner, name='Private test', language=self.project.language)
        self.entry = Entry.objects.create(dictionary=self.dictionary, created_by=self.owner,
            word='First.', text_version=1, entry_type='sentence')
        text = Contribution.objects.create(entry=self.entry, author=self.owner, kind='text',
            word='First.', text_field='word', status='accepted')
        self.entry.current_text = text; self.entry.save()

    def copy(self, job, **kwargs):
        return attach(kwargs.get('user', self.owner), self.project.pk, job.pk, kwargs.get('index', 0),
            self.dictionary.pk, self.entry.pk, kwargs.get('version', 1), self.entry.current_text_id)

    def test_draft_copy_idempotent_keeps_audio_text_and_publication_unchanged(self):
        review, job, _ = self.ready()
        before = self.project.audio_mode
        contribution = self.copy(job)
        self.assertEqual(contribution.status, 'pending')
        self.assertEqual(self.copy(job).pk, contribution.pk)
        self.assertEqual(Contribution.objects.filter(kind='audio').count(), 1)
        self.assertEqual(contribution.provenance['reader'], 'Reader')
        from community_dictionary.storage import path_for
        self.assertEqual(path_for(contribution.file_path).read_bytes(),
            (Path(job.output_directory)/job.manifest['segments'][0]['file']).read_bytes())
        self.project.refresh_from_db(); self.entry.refresh_from_db(); self.dictionary.refresh_from_db()
        self.assertEqual(self.project.audio_mode, before)
        self.assertEqual(self.entry.word, 'First.')
        self.assertFalse(self.dictionary.public_browsing_enabled)
        accept(contribution, self.owner)
        contribution.refresh_from_db(); self.assertEqual(contribution.status, 'accepted')
        self.assertEqual(self.copy(job).pk, contribution.pk)

    def test_wording_language_and_preview_version_must_match(self):
        _, job, _ = self.ready()
        with self.assertRaises(Conflict): self.copy(job, index=999)
        with self.assertRaises(Conflict): self.copy(job, index=1)
        with self.assertRaises(Conflict): self.copy(job, version=0)
        self.dictionary.language = 'Italian'; self.dictionary.save()
        with self.assertRaises(Conflict): self.copy(job)
        self.assertFalse(Contribution.objects.filter(kind='audio').exists())

    def test_stale_review_and_corrupt_clip_rejected(self):
        review, job, _ = self.ready()
        review.revision += 1; review.save()
        with self.assertRaises(ValueError): self.copy(job)
        review.revision -= 1; review.save()
        (Path(job.output_directory)/job.manifest['segments'][0]['file']).write_bytes(b'broken')
        with self.assertRaises(ValueError): self.copy(job)

    def test_dictionary_authority_required_even_for_project_owner(self):
        _, job, _ = self.ready()
        self.dictionary.owner = self.outsider; self.dictionary.save()
        from django.http import Http404
        with self.assertRaises(Http404): self.copy(job)
        with self.assertRaises(Http404): self.copy(job, user=self.viewer)

    def test_pending_draft_cannot_be_accepted_after_wording_changes(self):
        _, job, _ = self.ready()
        contribution = self.copy(job)
        self.entry.word = 'Changed.'; self.entry.text_version += 1; self.entry.save()
        with self.assertRaises(Conflict): accept(contribution, self.owner)
        contribution.refresh_from_db(); self.assertEqual(contribution.status, 'pending')

    def test_failed_database_write_cleans_only_new_copy(self):
        _, job, _ = self.ready()
        with patch('projects.recorded_dictionary.Contribution.objects.create', side_effect=RuntimeError('DB failed')):
            with self.assertRaises(RuntimeError): self.copy(job)
        self.assertFalse(list((Path(self.tmp.name)/'dictionary').rglob('*.wav')))
        self.assertTrue((Path(job.output_directory)/job.manifest['segments'][0]['file']).exists())

    def test_native_preview_permission_and_csrf(self):
        _, job, _ = self.ready()
        url = reverse('recording-dictionary', args=[self.project.pk, job.pk])
        values = {'dictionary_id':self.dictionary.pk, 'entry_id':self.entry.pk, 'clip_index':0}
        self.assertContains(self.client.post(url, values), 'Confirm destination')
        values.update(action='attach', entry_version=1, wording_id=self.entry.current_text_id)
        self.assertContains(self.client.post(url, values), 'Confirm permission')
        values['permission_confirmed'] = 'on'
        self.assertContains(self.client.post(url, values), 'Draft audio contribution saved.')
        guarded = Client(enforce_csrf_checks=True); guarded.force_login(self.owner)
        self.assertEqual(guarded.post(url, values).status_code, 403)
