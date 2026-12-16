import uuid
from pathlib import Path
from unittest.mock import patch
from django.test import override_settings
from django.urls import reverse
from projects.models import Project, RecordingImport, TaskUpdate
from projects.recorded_tasks import extract_recording
from projects.recorded_selection import recording_pipeline_options
from .test_recording_import import RecordingImportTests


class RecordingSelectionTests(RecordingImportTests):
    def ready(self):
        recording,url=self.approved();self.queue(recording,url)
        job=RecordingImport.objects.get();extract_recording(job.pk);job.refresh_from_db()
        self.assertEqual(job.status,'ready')
        return recording,job,reverse('recording-select',args=[self.project.pk,job.pk])

    def test_selection_is_explicit_owner_action_and_does_not_publish(self):
        recording,job,url=self.ready()
        self.project.refresh_from_db();self.assertIsNone(self.project.recorded_import_id)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url).status_code,404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(url).status_code,302)
        self.project.refresh_from_db();self.assertEqual(self.project.audio_mode,'recorded')
        self.assertEqual(self.project.recorded_import_id,job.pk);self.assertFalse(self.project.is_published)
        options=recording_pipeline_options(self.project)
        self.assertEqual(options['recorded_audio_manifest'],job.manifest)

    def test_stale_review_and_cross_project_import_are_rejected(self):
        recording,job,url=self.ready()
        recording.revision+=1;recording.save(update_fields=['revision'])
        self.assertEqual(self.client.post(url).status_code,409)
        other=Project.objects.create(owner=self.owner,title='Other selected')
        other.recorded_import=job
        with self.assertRaises(ValueError):recording_pipeline_options(other,self.text)
        self.project.refresh_from_db();self.assertIsNone(self.project.recorded_import_id)

    def test_corrupt_selected_clip_and_missing_selection_fail_closed(self):
        recording,job,url=self.ready()
        self.assertEqual(self.client.post(url).status_code,302);self.project.refresh_from_db()
        (Path(job.output_directory)/job.manifest['segments'][0]['file']).write_bytes(b'corrupt')
        with self.assertRaises(ValueError):recording_pipeline_options(self.project)
        self.project.recorded_import=None
        with self.assertRaises(ValueError):recording_pipeline_options(self.project)

    def test_normal_compile_worker_reuses_recording_without_ai_or_tts(self):
        from projects import views
        recording,job,url=self.ready();self.client.post(url);self.project.refresh_from_db()
        self.project.parallel_readings={'schema':1,'segments':[{'page':1,'segment':i,'original':seg['surface'], 'light':'Light support', 'modern':'Modern support', 'notes':'Separate study note'} for i,seg in enumerate(self.text['pages'][0]['segments'],1)]}
        self.project.save(update_fields=['parallel_readings'])
        with override_settings(PIPELINE_OUTPUT_ROOT=Path(self.tmp.name)/'pipeline'):
            output=self.project.artifact_dir()/'runs'/'run_recorded'
            output.mkdir(parents=True)
            with patch('projects.views._build_ai_client',side_effect=AssertionError('AI client called')) as ai, \
                 patch('pipeline.full_pipeline.annotate_audio',side_effect=AssertionError('TTS called')) as tts:
                views._run_compile_task(self.project.pk,self.owner.pk,str(output),
                    str(self.project.artifact_dir()),'audio','UTC',None,None,self.text,
                    str(uuid.uuid4()),'recording_compile_test','gpt-4o','compile_html','none')
                ai.assert_not_called();tts.assert_not_called()
            self.project.refresh_from_db()
            self.assertTrue(self.project.compiled_path, list(TaskUpdate.objects.values_list('message',flat=True)))
            html=(self.project.artifact_dir()/self.project.compiled_path).read_text()
            self.assertIn('Read by Reader',html)
            self.assertIn('Light support',html);self.assertIn('Modern support',html)
            self.assertIn('Separate study note',html)
            clips=list(output.rglob('*.wav'))
            self.assertGreaterEqual(len(clips),2)
