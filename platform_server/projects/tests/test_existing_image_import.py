from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from projects.models import ProjectImagePageVariant
from .test_recording_review import RecordingReviewTests


class ExistingImageImportTests(TestCase):
    def setUp(self):
        RecordingReviewTests.setUp(self)
        self.media = override_settings(MEDIA_ROOT=self.tmp.name, PIPELINE_OUTPUT_ROOT=Path(self.tmp.name) / "projects")
        self.media.enable(); self.addCleanup(self.media.disable)
        self.current = patch('projects.existing_image_views._current_text', return_value=self.text)
        self.current.start(); self.addCleanup(self.current.stop)
        self.url = reverse('existing-image-import', args=[self.project.pk])
        stream = BytesIO(); Image.new('RGB', (4, 4), 'red').save(stream, format='PNG')
        self.raw = stream.getvalue()

    def post(self, **changes):
        from projects.existing_image_views import _pages, _digest
        self.project.refresh_from_db()
        values = {'page': 1, 'illustration': SimpleUploadedFile('../../unsafe.svg', self.raw),
            'source_credit': 'Existing project illustration; reuse approved', 'permission_confirmed': 'on',
            'version': self.project.updated_at.isoformat(), 'text_hash': _digest(_pages(self.project))}
        values.update(changes)
        return self.client.post(self.url, values)

    def test_upload_retains_bytes_credit_and_versions_without_selecting_or_publishing(self):
        self.assertContains(self.post(), 'Existing illustration imported.')
        variant = ProjectImagePageVariant.objects.get()
        self.assertEqual((self.project.artifact_dir() / variant.image_path).read_bytes(), self.raw)
        self.assertTrue(variant.image_path.endswith('.png'))
        self.assertNotIn('unsafe', variant.image_path)
        self.assertIn('reuse approved', variant.image_revised_prompt)
        self.assertIsNone(variant.page.preferred_variant_id)
        self.assertContains(self.post(), 'Existing illustration imported.')
        self.assertEqual(ProjectImagePageVariant.objects.count(), 2)
        self.project.refresh_from_db()
        self.assertFalse(self.project.is_published)
        self.assertEqual(self.project.audio_mode, 'tts')

    def test_explicit_selection_preserves_previous_version(self):
        self.post(select_main='on')
        old = ProjectImagePageVariant.objects.get()
        self.post(select_main='on')
        old.page.refresh_from_db()
        self.assertNotEqual(old.page.preferred_variant_id, old.pk)
        self.assertTrue((self.project.artifact_dir() / old.image_path).exists())
        self.assertEqual(old.page.image_path, old.page.preferred_variant.image_path)

    def test_stale_version_and_source_leave_no_files_or_rows(self):
        for changed in ({'version': 'old'}, {'text_hash': 'old'}):
            self.assertContains(self.post(**changed), 'project or grouped text changed')
        self.assertFalse(ProjectImagePageVariant.objects.exists())
        self.assertFalse(list(self.project.artifact_dir().glob('images/pages/imported/*')))

    def test_invalid_page_permission_and_file_cannot_mutate(self):
        self.assertContains(self.post(page=3), 'current, nonempty page')
        self.assertNotContains(self.post(permission_confirmed=''), 'Existing illustration imported.')
        self.assertContains(self.post(illustration=SimpleUploadedFile('test.png', b'not image')), 'valid JPEG or PNG')
        self.assertFalse(ProjectImagePageVariant.objects.exists())

    def test_oversized_dimensions_and_non_raster_are_rejected(self):
        stream = BytesIO(); Image.new('RGB', (5001, 4000)).save(stream, format='PNG')
        self.assertContains(self.post(illustration=SimpleUploadedFile('big.png', stream.getvalue())), '20 megapixels')
        self.assertContains(self.post(illustration=SimpleUploadedFile('test.svg', b'<svg/>')), 'valid JPEG or PNG')
        self.assertFalse(ProjectImagePageVariant.objects.exists())

    def test_viewers_outsiders_and_csrf_cannot_read_or_import(self):
        for user in (self.viewer, self.outsider):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code, 404)
            self.assertEqual(self.post().status_code, 404)
        guarded = Client(enforce_csrf_checks=True); guarded.force_login(self.owner)
        self.assertEqual(guarded.post(self.url, {}).status_code, 403)

    def test_database_failure_cleans_written_file(self):
        with patch('projects.existing_image_views.ProjectImagePageVariant.objects.create', side_effect=RuntimeError('DB unavailable')):
            with self.assertRaises(RuntimeError): self.post()
        self.assertFalse(list(self.project.artifact_dir().glob('images/pages/imported/*')))
        self.assertFalse(ProjectImagePageVariant.objects.exists())
