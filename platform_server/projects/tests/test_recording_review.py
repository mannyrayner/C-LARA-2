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

    def test_labels_import_preserves_text_and_invalidates_previous_approval(self):
        recording, url = self.create_review()
        self.client.post(url, self.values())
        response = self.client.post(url, {'revision':'2', 'action':'import_labels',
            'label_text':'0\t0.8\t1.1\n0.8\t2\t1.2', 'source_duration':'2'})
        self.assertContains(response, 'Review saved.')
        recording.refresh_from_db()
        self.assertEqual(recording.revision, 3)
        self.assertEqual([r['text'] for r in recording.rows], ['First.', 'Second.'])
        self.assertEqual(recording.rows[0]['end'], 0.8)
        self.assertTrue(all(not r['approved'] and not r['words'] and not r['join'] for r in recording.rows))
        self.assertTrue(recording.history[-1]['rows'][0]['approved'])
        self.assertEqual(recording.history[-1]['change'], 'audacity_labels')
        self.project.refresh_from_db()
        self.assertEqual(self.project.audio_mode, 'tts')
        self.assertFalse(self.project.is_published)
        self.assertFalse(recording.imports.exists())

    def test_label_errors_and_stale_requests_leave_review_unchanged(self):
        recording, url = self.create_review()
        data={'revision':'1', 'action':'import_labels', 'source_duration':'2'}
        for labels in ['0\t1\t1.1', '0\t1\t1.2\n1\t2\t1.1',
                       '0\t1.5\t1.1\n1\t2\t1.2', 'nan\t1\t1.1\n1\t2\t1.2',
                       '0\t1\t1.1\n1\t3\t1.2']:
            self.assertNotContains(self.client.post(url,{**data,'label_text':labels}), 'Review saved.')
        recording.refresh_from_db();self.assertEqual(recording.revision,1)
        data['label_text']='0\t1\t1.1\n1\t2\t1.2'
        self.assertContains(self.client.post(url,{**data,'revision':'0'}),'another window')
        self.text['pages'][0]['segments'][0]['surface']='Changed.'
        self.assertContains(self.client.post(url,data),'project text has changed')
        recording.refresh_from_db();self.assertEqual(recording.revision,1)

    def test_point_labels_need_final_marker_and_cannot_bypass_editor_access(self):
        recording,url=self.create_review()
        data={'revision':'1','action':'import_labels','source_duration':'2',
              'label_text':'0\t0\t1.1\n1\t1\t1.2\n2\t2\t__end__'}
        self.assertContains(self.client.post(url,data),'Review saved.')
        recording.refresh_from_db();self.assertEqual(recording.rows[1]['end'],2)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url,{**data,'revision':'2'}).status_code,404)
        recording.refresh_from_db();self.assertEqual(recording.revision,2)

    def proposal_data(self, recording):
        return {'schema':1, 'source_sha256':recording.source_sha256, 'duration':3,
                'segments':[{'page':r['page'], 'segment':r['segment'], 'text':r['text'],
                    'proposals':[{'recognizer':'recognizer A', 'start':i, 'end':i+0.8,
                        'heard':'<script>untrusted transcript</script>', 'boundary_complete':False,
                        'issues':['missing_exact_boundary_anchor']},
                        {'recognizer':'recognizer B', 'start':i+0.1, 'end':i+0.9,
                         'heard':r['text'], 'boundary_complete':True, 'issues':[]}]}
                    for i,r in enumerate(recording.rows)]}

    def test_recognizer_alternatives_remain_unreviewed_and_cannot_extract(self):
        recording,url=self.create_review()
        self.client.post(url,self.values())
        response=self.client.post(url,{'revision':'2','action':'import_proposals',
            'proposal_json':json.dumps(self.proposal_data(recording))})
        self.assertContains(response,'Review saved.')
        self.assertContains(response,'recognizer A'); self.assertContains(response,'recognizer B')
        self.assertContains(response,'Approximate boundary')
        self.assertContains(response,'&lt;script&gt;untrusted transcript&lt;/script&gt;')
        self.assertNotContains(response,'<script>untrusted transcript</script>')
        recording.refresh_from_db();self.assertEqual(recording.revision,3)
        self.assertTrue(recording.history[-1]['rows'][0]['approved'])
        self.assertEqual(recording.rows[0]['text'],'First.')
        self.assertEqual(len(recording.rows[0]['proposals']),2)
        self.assertTrue(all(r['start']=='' and not r['approved'] for r in recording.rows))
        extract=reverse('recording-extract',args=[self.project.pk,recording.pk])
        self.assertEqual(self.client.post(extract,{'revision':'3'}).status_code,400)
        self.assertFalse(recording.imports.exists())
        self.project.refresh_from_db();self.assertEqual(self.project.audio_mode,'tts')

    def test_proposals_fail_closed_on_wrong_source_text_identity_and_times(self):
        import copy
        recording,url=self.create_review();base=self.proposal_data(recording)
        invalid=[[], {'schema':True}, {**base,'source_sha256':'0'*64},
                 {**base,'segments':base['segments'][:1]}]
        for field,value in [('text','Changed.'),('page',True),('segment',99)]:
            d=copy.deepcopy(base);d['segments'][0][field]=value;invalid.append(d)
        for field,value in [('start',float('nan')),('end',4),('boundary_complete','yes'),('issues',{})]:
            d=copy.deepcopy(base);d['segments'][0]['proposals'][0][field]=value;invalid.append(d)
        for data in invalid:
            with self.subTest(data=data):
                self.assertNotContains(self.client.post(url,{'revision':'1','action':'import_proposals',
                    'proposal_json':json.dumps(data)}),'Review saved.')
        recording.refresh_from_db();self.assertEqual(recording.revision,1)

    def test_unmatched_proposal_rows_stale_edits_and_editor_access(self):
        recording,url=self.create_review();data=self.proposal_data(recording)
        data['segments'][1]['proposals']=[]
        post={'revision':'1','action':'import_proposals','proposal_json':json.dumps(data)}
        self.assertContains(self.client.post(url,post),'No matched span supplied')
        self.assertContains(self.client.post(url,post),'another window')
        self.text['pages'][0]['segments'][0]['surface']='Changed.'
        self.assertContains(self.client.post(url,{**post,'revision':'2'}),'project text has changed')
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url,{**post,'revision':'2'}).status_code,404)
        recording.refresh_from_db();self.assertEqual(recording.revision,2)
