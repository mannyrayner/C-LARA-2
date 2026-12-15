import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings, Client
from django.urls import reverse
from projects.models import Project, ProjectCollaborator, RecordingReview


class RecordingReviewTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.settings = override_settings(RECORDING_PRIVATE_ROOT=Path(self.tmp.name)/'private')
        self.settings.enable(); self.addCleanup(self.settings.disable)
        self.owner = get_user_model().objects.create_user(username='recording_owner')
        self.viewer = get_user_model().objects.create_user(username='recording_viewer')
        self.outsider = get_user_model().objects.create_user(username='recording_outsider')
        self.project = Project.objects.create(owner=self.owner, title='Recording test', source_text='First. Second.')
        ProjectCollaborator.objects.create(project=self.project, user=self.viewer, role='viewer')
        self.text = {'pages':[{'segments':[{'surface':'First.'},{'surface':'Second.'}]}]}
        self.patch = patch('projects.recorded_views._current_text', return_value=self.text)
        self.patch.start(); self.addCleanup(self.patch.stop)
        self.client.force_login(self.owner)
        self.home = reverse('recording-home', args=[self.project.pk])

    def upload(self):
        return self.client.post(self.home, {'recording':SimpleUploadedFile('test.wav', b'test source'),
            'reader':'A reader', 'source_credit':'A permitted source', 'permission_confirmed':'on'})

    def create_review(self):
        self.assertEqual(self.upload().status_code, 302)
        review = RecordingReview.objects.get()
        return review, reverse('recording-review',args=[self.project.pk,review.pk])

    def values(self, revision=1):
        return {'revision':str(revision),'start_0':'0','end_0':'1','words_0':'yes','join_0':'rough',
            'start_1':'1','end_1':'2','words_1':'no','join_1':'good'}

    def test_source_is_private_and_review_does_not_publish_or_install(self):
        review, url = self.create_review()
        self.assertTrue(Path(review.source_file.path).is_relative_to(Path(self.tmp.name)))
        with self.assertRaises(ValueError):
            _ = review.source_file.url
        self.assertEqual(review.text_snapshot,self.text)
        page = self.client.get(url)
        self.assertContains(page,'Words match?'); self.assertContains(page,'Play with context')
        response = self.client.get(reverse('recording-source',args=[self.project.pk,review.pk]))
        self.assertEqual(b''.join(response.streaming_content),Path(review.source_file.path).read_bytes())
        self.assertIn('no-store',response['Cache-Control'])
        self.project.refresh_from_db(); self.assertEqual(self.project.audio_mode,'tts')
        self.assertFalse(self.project.is_published)

    def test_viewers_and_outsiders_cannot_read_or_modify_even_public_project(self):
        review, url = self.create_review()
        source = reverse('recording-source',args=[self.project.pk,review.pk])
        for user in [self.viewer,self.outsider]:
            self.client.force_login(user)
            for target in [self.home,url,source]:
                self.assertEqual(self.client.get(target).status_code,404)
            self.assertEqual(self.client.post(url,self.values()).status_code,404)
        self.assertEqual(RecordingReview.objects.get().revision,1)

    def test_separate_judgements_persist_and_stale_window_cannot_overwrite(self):
        review,url=self.create_review()
        self.assertContains(self.client.post(url,self.values()),'Review saved.')
        review.refresh_from_db(); self.assertTrue(review.rows[0]['approved']); self.assertFalse(review.rows[1]['approved'])
        self.assertContains(self.client.post(url,self.values()),'another window')
        review.refresh_from_db(); self.assertEqual(review.revision,2)
        self.assertEqual(len(review.history),1)
        self.assertFalse(review.history[0]['rows'][0]['approved'])

    def test_source_text_change_blocks_old_review(self):
        review,url=self.create_review()
        self.text['pages'][0]['segments'][0]['surface']='Changed.'
        self.assertContains(self.client.post(url,self.values()),'project text has changed')
        review.refresh_from_db();self.assertEqual(review.revision,1)

    def test_nonfinite_and_overlapping_times_never_save(self):
        review,url=self.create_review()
        for field,value in [('start_0','nan'),('start_1','0.5'),('end_1','inf')]:
            data=self.values();data[field]=value
            response=self.client.post(url,data)
            self.assertEqual(response.status_code,200)
            self.assertNotContains(response,'Review saved.')
        review.refresh_from_db();self.assertEqual(review.revision,1)

    def test_csrf_and_cross_project_media_are_protected(self):
        review,url=self.create_review()
        guarded=Client(enforce_csrf_checks=True);guarded.force_login(self.owner)
        self.assertEqual(guarded.post(url,self.values()).status_code,403)
        other=Project.objects.create(owner=self.owner,title='Other')
        self.assertEqual(self.client.get(reverse('recording-source',args=[other.pk,review.pk])).status_code,404)

    def test_permission_and_segmentation_required_before_upload(self):
        response=self.client.post(self.home, {'recording':SimpleUploadedFile('test.wav',b'bytes'),
            'reader':'Reader','source_credit':'Source'})
        self.assertEqual(response.status_code,200);self.assertFalse(RecordingReview.objects.exists())
        self.text['pages']=[]
        self.assertContains(self.upload(),'Group the project text')
        self.assertFalse(RecordingReview.objects.exists())
