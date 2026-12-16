import io
import wave
from unittest.mock import patch
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from projects.models import RecordingImport
from projects.recorded_tasks import extract_recording
from .test_recording_review import RecordingReviewTests


class RecordingImportTests(RecordingReviewTests):
    def upload(self):
        stream=io.BytesIO()
        with wave.open(stream,'wb') as w:
            w.setparams((1,2,24000,0,'NONE','not compressed'));w.writeframes(b'\0\0'*48000)
        return self.client.post(self.home, {'recording':SimpleUploadedFile('test.wav',stream.getvalue()),
            'reader':'Reader','source_credit':'Test source','permission_confirmed':'on'})

    def approved(self):
        recording,url=self.create_review()
        data=self.values();data['words_1']='yes'
        self.client.post(url,data)
        recording.refresh_from_db()
        return recording,reverse('recording-extract',args=[self.project.pk,recording.pk])

    def queue(self,recording,url):
        with patch('projects.recorded_views._enqueue') as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                response=self.client.post(url,{'revision':recording.revision})
            self.assertEqual(response.status_code,302)
            return enqueue

    def test_repeated_submission_and_worker_delivery_have_one_identity(self):
        recording,url=self.approved()
        self.assertEqual(self.queue(recording,url).call_count,1)
        self.assertEqual(self.queue(recording,url).call_count,0)
        job=RecordingImport.objects.get()
        extract_recording(job.pk);job.refresh_from_db()
        self.assertEqual(job.status,'ready');self.assertEqual(len(job.manifest['segments']),2)
        first=job.manifest
        with patch('projects.recorded_tasks.extract_reviewed_recording') as extract:
            extract_recording(job.pk);extract.assert_not_called()
        job.refresh_from_db();self.assertEqual(job.manifest,first)
        self.project.refresh_from_db();self.assertEqual(self.project.audio_mode,'tts')

    def test_unapproved_or_stale_review_cannot_queue(self):
        recording,_=self.create_review()
        url=reverse('recording-extract',args=[self.project.pk,recording.pk])
        self.assertEqual(self.client.post(url,{'revision':recording.revision}).status_code,400)
        self.assertFalse(RecordingImport.objects.exists())
        self.assertEqual(self.client.post(url,{'revision':0}).status_code,409)

    def test_changed_text_at_worker_rejects_without_extracting(self):
        recording,url=self.approved();self.queue(recording,url)
        self.text['pages'][0]['segments'][0]['surface']='Changed.'
        with patch('projects.recorded_tasks.extract_reviewed_recording') as extract:
            job=RecordingImport.objects.get();extract_recording(job.pk);extract.assert_not_called()
        job.refresh_from_db();self.assertEqual(job.status,'failed')

    def test_corrupt_source_fails_without_publishing_and_keeps_original(self):
        from pathlib import Path
        recording,url=self.approved();self.queue(recording,url)
        Path(recording.source_file.path).write_bytes(b'changed source')
        job=RecordingImport.objects.get();extract_recording(job.pk);job.refresh_from_db()
        self.assertEqual(job.status,'failed');self.assertTrue(Path(recording.source_file.path).exists())
        self.assertEqual(job.manifest,{})

    def test_unauthorized_and_get_cannot_start_extraction(self):
        recording,url=self.approved()
        self.assertEqual(self.client.get(url).status_code,405)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url,{'revision':recording.revision}).status_code,404)
        self.assertFalse(RecordingImport.objects.exists())

    def test_queue_failure_retains_identity_without_automatic_resubmit(self):
        recording,url=self.approved()
        with patch('django_q.tasks.async_task',side_effect=RuntimeError('uncertain queue')) as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(url,{'revision':recording.revision})
                self.client.post(url,{'revision':recording.revision})
            self.assertEqual(enqueue.call_count,1)
        job=RecordingImport.objects.get();self.assertEqual(job.status,'queued')
        self.assertIn('uncertain',job.error)

    def test_progress_and_result_table_show_actual_extraction(self):
        recording,url=self.approved();self.queue(recording,url)
        job=RecordingImport.objects.get();extract_recording(job.pk);job.refresh_from_db()
        progress=self.client.get(reverse('recording-progress',args=[self.project.pk,job.pk]))
        self.assertEqual(progress.status_code,200)
        self.assertEqual(progress.json()['progress'][-1]['completed'],2)
        self.assertEqual(progress.json()['progress'][-1]['phase'],'clips_validated')
        page=self.client.get(reverse('recording-review',args=[self.project.pk,recording.pk]))
        self.assertContains(page,'Extracted clip');self.assertContains(page,'First.')
        response=self.client.get(reverse('recording-clip',args=[self.project.pk,job.pk,0]))
        self.assertEqual(response.status_code,200)
        self.assertTrue(b''.join(response.streaming_content).startswith(b'RIFF'))
        self.assertIn('no-store',response['Cache-Control'])
        self.client.force_login(self.viewer)
        for name,args in [('recording-progress',[self.project.pk,job.pk]),('recording-clip',[self.project.pk,job.pk,0])]:
            self.assertEqual(self.client.get(reverse(name,args=args)).status_code,404)

    def test_changed_clip_or_bad_index_cannot_be_served(self):
        from pathlib import Path
        recording,url=self.approved();self.queue(recording,url)
        job=RecordingImport.objects.get();extract_recording(job.pk);job.refresh_from_db()
        self.assertEqual(self.client.get(reverse('recording-clip',args=[self.project.pk,job.pk,9])).status_code,404)
        (Path(job.output_directory)/job.manifest['segments'][0]['file']).write_bytes(b'changed')
        self.assertEqual(self.client.get(reverse('recording-clip',args=[self.project.pk,job.pk,0])).status_code,404)
