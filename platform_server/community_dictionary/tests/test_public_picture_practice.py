"""Signed-in practice with public material is separate from contribution access."""
from contextlib import closing
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from community_dictionary import picture_practice as practice
from community_dictionary.models import (
    Contribution, Entry, Membership, Participation, PictureCapture, WithdrawalHold,
)
from . import test_picture_practice as base, test_practice_hints as hints
from .test_workflow import recording


@override_settings(OPENAI_API_KEY='test-only', CREDITS_ENABLED=False,
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class PublicPicturePracticeTests(TestCase):
    url = base.PicturePracticeTests.url
    word = base.PicturePracticeTests.word
    image = base.PicturePracticeTests.image
    act = base.PicturePracticeTests.act
    clip = hints.PracticeHintsTests.clip
    inflected = hints.PracticeHintsTests.inflected
    page = hints.PracticeHintsTests.page

    def setUp(self):
        hints.PracticeHintsTests.setUp(self)
        self.d.public_browsing_enabled = True
        self.d.save()
        self.client.force_login(self.outsider)

    def form(self, mode='text'):
        page = self.page()
        self.assertEqual(page.status_code, 200)
        data = {'submission_id': str(page.context['submission_id']), 'image': self.photo.pk,
                'mode': mode, 'feedback_language': 'English', 'voice': 'marin',
                'permission': 'on', 'quote': page.context['form'].initial['quote']}
        data.update({'description': base.ORIGINAL} if mode == 'text' else {'audio': recording()})
        return data

    def submit(self, mode='text'):
        response = self.client.post(self.url('picture-practice'), self.form(mode))
        self.assertEqual(response.status_code, 302, response.content[:300])
        return PictureCapture.objects.get(user=self.outsider)

    def test_guest_can_discover_but_must_log_in_and_returns_to_picture(self):
        anonymous = Client()
        link = self.url('picture-practice') + '?category=animals'
        page = anonymous.get(self.url('public-practice'), {'category': 'animals'})
        self.assertContains(page, link)
        self.assertContains(page, 'without joining')
        self.assertContains(page, 'Start flashcards')
        login = anonymous.get(link)
        self.assertEqual(login.status_code, 302)
        self.assertEqual(urlsplit(login.url).path, reverse('community_dictionary:login'))
        self.assertEqual(parse_qs(urlsplit(login.url).query)['next'], [link])
        self.assertEqual(anonymous.post(link, {}).status_code, 302)
        self.assertFalse(PictureCapture.objects.exists())
        self.review.assert_not_called()

    def test_visitor_menu_distinguishes_sign_in_from_payment(self):
        from community_dictionary import practice_views
        page_data = practice_views.page_data
        link = self.url('picture-practice')
        for mode in ['paid', 'sponsored', 'paused']:
            def menu(*args, **kwargs):
                return dict(page_data(*args, **kwargs), practice_payment=mode)
            with patch.object(practice_views, 'page_data', side_effect=menu):
                for client, signed_in in [(Client(), False), (self.client, True)]:
                    with self.subTest(mode=mode, signed_in=signed_in):
                        page = client.get(self.url('public-practice'))
                        self.assertContains(page, 'Start flashcards')
                        self.assertNotContains(page, 'any charges')
                        if mode == 'paused':
                            self.assertContains(page, 'Free picture practice is paused')
                            self.assertNotContains(page, link)
                        else:
                            self.assertContains(page, link)
                            self.assertContains(page, 'You can practise without joining' if signed_in
                                                else 'Log in to practise without joining')
                        self.assertEqual(b'Free during the trial.' in page.content, mode == 'sponsored')
                        self.assertEqual(b'estimated cost' in page.content, signed_in and mode == 'paid')
        self.assertFalse(PictureCapture.objects.exists())
        self.review.assert_not_called()

    def test_visitor_without_membership_can_practise_privately_and_cannot_contribute(self):
        self.assertContains(self.client.get(self.url('public-practice')), self.url('picture-practice'))
        page = self.client.get(self.url('picture-practice'), follow=True)
        for text in ['Visitor view', 'recorder.js', 'app.js', 'Get feedback', 'data-picture-practice',
                     self.url('public-media', self.photo.pk), self.url('public-practice')]:
            self.assertContains(page, text)
        for text in ['+ Contribute', 'Dictionary settings', 'For our group', 'Member view']:
            self.assertNotContains(page, text)
        before = (Entry.objects.count(), Contribution.objects.count())
        data = self.form()
        response = self.client.post(self.url('picture-practice'), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.post(self.url('picture-practice'), data).url, response.url)
        study = PictureCapture.objects.get()
        practice.run(study.pk)
        self.review.assert_called_once()
        self.assertContains(self.client.get(response.url), base.CORRECTED)
        self.assertEqual(self.client.post(self.url('picture-practice-report', study.pk),
            {'problem':'helpful'}).status_code, 302)
        self.assertContains(self.client.get(self.url('picture-practice-log')), str(study.pk))
        self.assertEqual(self.client.get(self.url('picture-practice-log'), {'shared':'1'}).status_code, 404)
        self.assertEqual(self.client.post(self.url('capture-action', study.pk),
            {'action':'confirm', 'permission':'yes'}).status_code, 404)
        for name in ('people', 'new', 'settings', 'practice', 'capture-start'):
            self.assertEqual(self.client.get(self.url(name)).status_code, 404, name)
        self.assertFalse(Membership.objects.filter(user=self.outsider).exists())
        self.assertEqual(before, (Entry.objects.count(), Contribution.objects.count()))
        self.assertRedirects(self.client.post(self.url('picture-practice-end')),
            self.url('public-practice'), fetch_redirect_response=False)

    def test_voice_and_feedback_media_are_private_and_revocable(self):
        study = self.submit('voice')
        practice.run(study.pk)
        self.asr.assert_called_once()
        urls = [self.url('capture-media', study.pk, kind) for kind in ('picture', 'recording', 'feedback')]
        for url in urls:
            with closing(self.client.get(url)) as response:
                self.assertEqual(response.status_code, 200, url)
                self.assertIn('no-store', response['Cache-Control'])
        for other in (self.owner, self.user):
            self.client.force_login(other)
            for url in [*urls, self.url('picture-practice-detail', study.pk)]:
                self.assertEqual(self.client.get(url).status_code, 404)
            self.assertNotContains(self.client.get(self.url('picture-practice-log')), str(study.pk))
        self.client.force_login(self.outsider)
        self.d.public_browsing_enabled = False
        self.d.save()
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.act(study, 'continue').status_code, 404)

    def test_hints_use_public_words_meanings_and_audio_including_inflections(self):
        self.inflected()
        page = self.page()
        self.assertContains(page, 'I gatti dormono sulle sedie.')
        words = page.context['hints']['words']
        self.assertEqual({row['text']:row['meaning'] for row in words},
            {'gatti':'cats', 'sedie':'chairs', 'dormono':'are sleeping'})
        for row in words:
            url = self.url('public-media', row['audio']['pk'])
            self.assertContains(page, url)
            with closing(self.client.get(url)) as response:
                self.assertEqual(response.status_code, 200)

    def test_holds_unapproved_text_and_stale_categories_cannot_leak(self):
        self.sentence.word = 'SECRET DRAFT'
        self.sentence.category = 'SECRET CATEGORY'
        self.sentence.save()
        participation = Participation.objects.create(dictionary=self.d, user=self.user)
        for part in (self.words[0].current_meaning, self.words[1].current_text, self.clips[0]):
            WithdrawalHold.objects.create(participation=participation, contribution=part)
        page = self.page()
        self.assertContains(page, 'Il gatto è sotto la sedia.')
        self.assertNotContains(page, 'SECRET DRAFT')
        self.assertEqual([(w['text'], w['meaning']) for w in page.context['hints']['words']], [('gatto', '')])
        self.assertFalse(page.context['hints']['sentence']['audio'])
        self.assertEqual(self.client.get(self.url('picture-practice'),
            {'image':self.photo.pk, 'category':'SECRET CATEGORY'}).status_code, 404)
        data = self.form()
        WithdrawalHold.objects.create(participation=participation, contribution=self.photo)
        self.assertEqual(self.page().status_code, 404)
        self.assertEqual(self.client.post(self.url('picture-practice'), data).status_code, 404)
        self.assertFalse(PictureCapture.objects.exists())

    def test_no_access_to_disabled_simple_hidden_private_personal_or_archived_dictionary(self):
        for field, value in [('public_browsing_enabled',False), ('hidden',True), ('personal',True),
                             ('archived',True), ('sentence_capture_enabled',False), ('presentation_mode','simple')]:
            with self.subTest(field=field):
                old = getattr(self.d,field)
                setattr(self.d,field,value)
                self.d.save()
                self.assertEqual(self.page().status_code, 404)
                setattr(self.d,field,old)
                self.d.save()
        self.d.discoverable = False
        self.d.save()
        self.assertEqual(self.page().status_code, 200)
        Membership.objects.create(user=self.outsider, dictionary=self.d, status='inactive')
        self.assertEqual(self.page().status_code, 404)
        Membership.objects.filter(user=self.outsider).delete()
        Participation.objects.create(user=self.outsider, dictionary=self.d, withdrawn=True)
        self.assertEqual(self.page().status_code, 404)

    def test_withdrawal_after_submission_stops_worker_and_hides_private_copy(self):
        study = self.submit()
        Participation.objects.create(user=self.owner, dictionary=self.d, withdrawn=True)
        practice.run(study.pk)
        self.review.assert_not_called()
        self.assertEqual(self.client.get(self.url('capture-media', study.pk, 'picture')).status_code, 404)
        self.assertNotContains(self.client.get(self.url('picture-practice-log')), str(study.pk))

    def test_visibility_revision_invalidates_consent_and_inflight_work(self):
        study = self.submit()
        self.d.public_browsing_revision += 2
        self.d.save()
        self.assertTrue(self.page().context['needs_permission'])
        practice.run(study.pk)
        self.review.assert_not_called()
        self.assertEqual(self.client.get(self.url('capture-media', study.pk, 'picture')).status_code, 404)

    def test_no_work_before_consent_or_when_limits_or_credit_block_it(self):
        data = self.form()
        for field, value in [('permission',''), ('quote','bad')]:
            self.client.post(self.url('picture-practice'), {**data, field:value})
        with override_settings(COMMUNITY_DICTIONARY_CAPTURE_DAILY_LIMIT=0):
            self.client.post(self.url('picture-practice'), data)
        with patch.object(practice, 'has_minimum_balance_for_compile', return_value=False):
            self.client.post(self.url('picture-practice'), data)
        self.assertFalse(PictureCapture.objects.exists())
        self.review.assert_not_called()
        self.enqueue.assert_not_called()

    def test_spoken_clarification_help_revise_and_clear_remain_private(self):
        from . import test_practice_recognition_help as recognition
        self.asr.return_value.text = recognition.RAW
        self.review.return_value = recognition.uncertain()
        study = self.submit('voice')
        practice.run(study.pk)
        detail = self.url('picture-practice-detail', study.pk)
        self.assertContains(self.client.get(detail), 'Yes, use these words')
        help_url = self.url('picture-practice-help-audio', study.pk, study.speech.first().pk)
        with closing(self.client.get(help_url)) as response:
            self.assertEqual(response.status_code, 200)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(help_url).status_code, 404)
        self.client.force_login(self.outsider)
        self.review.return_value = recognition.result(recognition.PROPOSED)
        data = self.form()
        data.pop('submission_id')
        self.assertEqual(self.act(study, 'use_suggestion', **data).status_code, 302)
        practice.run(study.pk)
        study.refresh_from_db()
        self.assertEqual(study.status, 'feedback')
        self.assertEqual(self.act(study, 'revise', **data).status_code, 302)
        self.assertEqual(PictureCapture.objects.filter(user=self.outsider).count(), 2)
        self.assertEqual(self.act(study, 'discard').status_code, 302)
        self.assertEqual(self.client.get(detail).status_code, 404)

    def test_invitations_remain_unaccepted_and_member_only_attempts_stay_restricted(self):
        invite = Membership.objects.create(dictionary=self.d, user=self.outsider)
        study = self.submit()
        invite.refresh_from_db()
        self.assertFalse(invite.accepted)
        self.assertEqual(invite.status, 'invited')
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url('picture-practice-detail', study.pk)).status_code, 404)
        response = self.client.post(self.url('picture-practice'), self.form())
        self.assertEqual(response.status_code, 302)
        old = PictureCapture.objects.get(user=self.user)
        Membership.objects.filter(user=self.user).delete()
        self.assertEqual(self.page().status_code, 200)
        self.assertEqual(self.client.get(self.url('capture-media', old.pk, 'picture')).status_code, 404)
        self.assertNotContains(self.page(), str(old.pk))
        practice.run(old.pk)
        self.review.assert_not_called()
