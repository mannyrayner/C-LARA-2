import json
from unittest.mock import patch
from django.test import TestCase, Client
from django.urls import reverse
from projects.models import Project
from .test_recording_review import RecordingReviewTests

class ParallelReadingViewTests(TestCase):
    def setUp(self):
        RecordingReviewTests.setUp(self)
        self.current=patch('projects.parallel_views._current_text',return_value=self.text)
        self.current.start();self.addCleanup(self.current.stop)
        self.url=reverse('parallel-readings',args=[self.project.pk])
        self.package={'schema':1,'segments':[{'page':1,'segment':i,'original':r['surface'],
            'light':'A light edit', 'modern':'A modern reading','notes':'Study note'}
            for i,r in enumerate(self.text['pages'][0]['segments'],1)]}

    def post(self,**extra):
        self.project.refresh_from_db()
        return self.client.post(self.url,{'version':self.project.updated_at.isoformat(),
            'readings_json':json.dumps(self.package),**extra})

    def test_private_import_history_clear_and_no_publish_or_audio_change(self):
        self.assertContains(self.post(),'Readings saved.')
        self.project.refresh_from_db();self.assertEqual(self.project.parallel_readings,self.package)
        self.assertFalse(self.project.is_published);self.assertEqual(self.project.audio_mode,'tts')
        self.assertContains(self.post(action='clear'),'Readings saved.')
        self.project.refresh_from_db();self.assertEqual(self.project.parallel_readings,{})
        self.assertEqual(self.project.parallel_readings_history[-1]['package'],self.package)

    def test_stale_text_window_and_wrong_shape_do_not_replace_layers(self):
        self.assertContains(self.post(version='old'),'project changed')
        self.assertContains(self.post(readings_json='[]'),'JSON reading package')
        self.text['pages'][0]['segments'][0]['surface']='Changed.'
        self.assertContains(self.post(),'no longer match')
        self.project.refresh_from_db();self.assertEqual(self.project.parallel_readings,{})

    def test_viewer_outsider_and_csrf_cannot_replace_layers(self):
        for user in [self.viewer,self.outsider]:
            self.client.force_login(user);self.assertEqual(self.client.get(self.url).status_code,404)
            self.assertEqual(self.post().status_code,404)
        guarded=Client(enforce_csrf_checks=True);guarded.force_login(self.owner)
        self.assertEqual(guarded.post(self.url,{}).status_code,403)

    def test_clone_retains_current_layers(self):
        self.post()
        with patch('projects.views._persist_project_source'),patch('projects.views._copy_latest_run_files',return_value=0),patch('projects.views._copy_image_assets_and_rows'):
            self.assertEqual(self.client.post(reverse('project-clone',args=[self.project.pk]),{}).status_code,302)
        clone=Project.objects.exclude(pk=self.project.pk).get()
        self.assertEqual(clone.parallel_readings,self.package)
