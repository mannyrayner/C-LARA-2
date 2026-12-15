import tempfile
import uuid
from pathlib import Path
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.db import connection
from django.test.utils import CaptureQueriesContext
from community_dictionary import cloning, sentence_forms
from community_dictionary.models import (Contribution, Dictionary, Entry, ImageWordLink,
    Membership, ReadingSequence, ReadingSequenceItem, SentenceWord, LemmaImage)
from community_dictionary.storage import path_for


class PrivateCloneTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        setting=override_settings(COMMUNITY_DICTIONARY_MEDIA_ROOT=Path(self.temp.name))
        setting.enable();self.addCleanup(setting.disable)
        self.owner=get_user_model().objects.create_user(username='owner')
        self.other=get_user_model().objects.create_user(username='other')
        self.source=Dictionary.objects.create(owner=self.owner,name='Source',language='Italian',
            explanation_language='English',public_browsing_enabled=True,discoverable=True,image_generation_enabled=True)
        self.word=self.entry('fumo');self.sentence=self.entry('Il fumo ci coperse.','sentence')
        p=path_for('picture.png');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'fixture')
        self.image=Contribution.objects.create(entry=self.sentence,author=self.owner,kind='image',status='accepted',file_path='picture.png')
        self.sentence.selected_image=self.image;self.sentence.save()
        self.link=SentenceWord.objects.create(sentence_text=self.sentence.current_text,word_entry=self.word,
            word_text=self.word.current_text,surface='fumo')
        ImageWordLink.objects.create(image=self.image,word_entry=self.word,sentence_text=self.sentence.current_text,created_by=self.owner)
        self.form=Contribution.objects.create(entry=self.sentence,author=self.owner,kind='form',status='accepted',word='fumo',
            provenance={'form_basis':sentence_forms.basis(self.link)})
        self.clip=Contribution.objects.create(entry=self.sentence,author=self.owner,kind='audio',status='accepted',
            file_path='picture.png',shared_from=self.form,provenance={'sentence_form':self.form.pk,'source_text_id':self.form.pk,'source_text':'fumo','language':'Italian'})
        from community_dictionary.lemma_images import basis
        LemmaImage.objects.create(entry=self.word,status='none',suitability='none',requested_by=self.owner,snapshot=basis(self.word))
        seq=ReadingSequence.objects.create(dictionary=self.source,label='Story',created_by=self.owner)
        ReadingSequenceItem.objects.create(sequence=seq,entry=self.sentence,position=4)
        self.client.force_login(self.owner)

    def entry(self,word,kind='word'):
        e=Entry.objects.create(dictionary=self.source,created_by=self.owner,entry_type=kind,word=word,meaning='smoke')
        for field,pointer in [('word','current_text'),('meaning','current_meaning')]:
            c=Contribution.objects.create(entry=e,author=self.owner,kind='text',status='accepted',text_field=field,**{field:getattr(e,field)})
            setattr(e,pointer,c)
        e.save();return e

    def clone(self,**extra):
        return self.client.post(reverse('community_dictionary:private-clone',args=[self.source.pk]),
            {'submission_id':str(uuid.uuid4()),'name':'Private','confirm_copy':'on',**extra})

    def test_reading_links_forms_media_and_privacy(self):
        Contribution.objects.create(entry=self.word,author=self.owner,kind='note',status='accepted',body='discussion')
        Contribution.objects.create(entry=self.word,author=self.owner,kind='text',status='pending',word='draft')
        Membership.objects.create(dictionary=self.source,user=self.other,accepted=True)
        r=self.clone();self.assertEqual(r.status_code,302)
        target=Dictionary.objects.get(name='Private')
        self.assertFalse(target.public_browsing_enabled or target.discoverable or target.image_generation_enabled or target.automatic_word_images)
        self.assertFalse(target.memberships.exists());self.assertEqual(target.entries.count(),2)
        w=target.entries.get(entry_type='word');s=target.entries.get(entry_type='sentence')
        self.assertEqual((w.word,s.word),('fumo','Il fumo ci coperse.'))
        self.assertEqual(s.selected_image.shared_from_id,self.image.pk)
        self.assertFalse(target.entries.filter(contributions__kind='note').exists())
        self.assertFalse(target.entries.filter(contributions__status='pending').exists())
        self.assertEqual(s.reading_item.position,1)
        link=SentenceWord.objects.get(sentence_text=s.current_text)
        self.assertEqual((link.word_entry_id,link.word_text_id),(w.pk,w.current_text_id))
        self.assertEqual(ImageWordLink.objects.get(image=s.selected_image).word_entry_id,w.pk)
        form=s.contributions.get(kind='form');clip=s.contributions.get(kind='audio')
        self.assertEqual(form.provenance['form_basis'],sentence_forms.basis(link))
        self.assertEqual(clip.shared_from_id,form.pk);self.assertTrue(sentence_forms.audio_current(clip))
        from community_dictionary.lemma_images import picture
        self.assertEqual(picture(w)['status'],'none')
        self.client.force_login(self.other);self.assertEqual(self.client.get(r.url).status_code,404)
        self.client.logout();self.assertEqual(self.client.get(reverse('community_dictionary:public-dictionary',args=[target.pk])).status_code,404)

    def test_rendered_token_replay_and_no_provider_consent(self):
        url=reverse('community_dictionary:private-clone',args=[self.source.pk])
        page=self.client.get(url);self.assertContains(page,'name="submission_id"')
        self.assertNotContains(page,'sending the relevant text and language guidance to Google')
        token=str(page.context['submission_id'])
        first=self.clone(submission_id=token);second=self.clone(submission_id=token)
        self.assertEqual(first.status_code,302);self.assertEqual(first.url,second.url)
        self.assertEqual(Dictionary.objects.count(),2)

    def test_permission_and_missing_media_rollback(self):
        Membership.objects.create(dictionary=self.source,user=self.other,role='editor',accepted=True)
        self.client.force_login(self.other);self.assertEqual(self.clone().status_code,404)
        self.client.force_login(self.owner);path_for(self.image.file_path).unlink()
        self.assertContains(self.clone(),'media file is missing');self.assertEqual(Dictionary.objects.count(),1)

    def test_custody_withdrawal_and_independent_edit(self):
        from community_dictionary.collections import withdraw
        target=cloning.create(self.source,self.owner,'Private')
        copied=target.entries.get(entry_type='word');copied.word='Edited';copied.save()
        self.word.refresh_from_db();self.assertEqual(self.word.word,'fumo')
        withdraw(self.owner,[self.image.pk])
        self.assertFalse(Contribution.objects.filter(entry__dictionary=target,kind='image').exists())

    def test_word_picture_and_narration_remain_current_in_rendered_projection(self):
        from community_dictionary.lemma_images import basis, picture
        from community_dictionary.lexicon import outdated_tts
        pic=Contribution.objects.create(entry=self.word,author=self.owner,kind='image',status='accepted',file_path='picture.png')
        self.word.selected_image=pic;self.word.save()
        LemmaImage.objects.filter(entry=self.word).update(image=pic,status='ready',suitability='clue',snapshot=basis(self.word))
        Contribution.objects.create(entry=self.word,author=self.owner,kind='audio',status='accepted',file_path='picture.png',
            shared_from=self.word.current_text,provenance={'origin':'synthetic','source_text':'fumo','language':'Italian','source_meaning_id':self.word.current_meaning_id})
        target=cloning.create(self.source,self.owner,'Private')
        word=target.entries.get(entry_type='word')
        self.assertEqual(picture(word)['status'],'ready')
        self.assertEqual(picture(word)['id'],word.selected_image_id)
        clip=word.contributions.get(kind='audio')
        self.assertFalse(outdated_tts(clip,word,target))
        self.assertEqual(clip.shared_from_id,word.current_text_id)
        self.assertEqual(clip.provenance['source_meaning_id'],word.current_meaning_id)

    def test_completed_vocabulary_does_not_become_a_new_processing_job(self):
        from community_dictionary.models import VocabularyState, PortRun
        from community_dictionary.port_vocabulary import VERSION, sentence_snapshot, current_state
        VocabularyState.objects.create(sentence=self.sentence,recipe=VERSION,accepted_by=self.owner,
            snapshot=sentence_snapshot(self.sentence),words=[{'entry':self.word.pk,'text':self.word.current_text_id,'meaning':self.word.current_meaning_id}])
        target=cloning.create(self.source,self.owner,'Private')
        sentence=target.entries.get(entry_type='sentence')
        self.assertTrue(current_state(sentence))
        self.assertEqual(PortRun.objects.count(),0)

    def test_book_sized_copy_batches_database_writes(self):
        for n in range(200):
            self.entry(f'word {n}')
        with CaptureQueriesContext(connection) as queries:
            target=cloning.create(self.source,self.owner,'Large private copy')
        self.assertEqual(target.entries.count(),202)
        self.assertEqual(target.entries.filter(current_text__isnull=False,current_meaning__isnull=False).count(),202)
        self.assertLess(len(queries),150,'Copying a book must not write each record with individual queries.')
