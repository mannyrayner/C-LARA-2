from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone

from projects.models import AIUsageCharge, CreditAccount, CreditLedgerEntry, Profile
from community_dictionary import picture_practice as practice, practice_fund as pool
from community_dictionary.models import PracticeFund, PracticeReservation, CaptureSpeech
from community_dictionary.services import Conflict
from . import test_picture_practice as base, test_practice_recognition_help as recognition


@override_settings(OPENAI_API_KEY='server-only-test', CREDITS_ENABLED=True,
    COMMUNITY_DICTIONARY_PHOTO_MODEL='gpt-6-sol',
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SponsoredPracticeTests(TestCase):
    url = base.PicturePracticeTests.url
    word = base.PicturePracticeTests.word
    image = base.PicturePracticeTests.image
    start = base.PicturePracticeTests.start
    attempt = base.PicturePracticeTests.attempt
    act = base.PicturePracticeTests.act
    feedback = base.PicturePracticeTests.feedback
    unclear = recognition.RecognitionHelpWorkflowTests.unclear
    confirmation = recognition.RecognitionHelpWorkflowTests.confirmation

    def command(self, action='status'):
        out = StringIO()
        call_command('picture_practice_trial', action, stdout=out)
        return out.getvalue()

    def setUp(self):
        base.PicturePracticeTests.setUp(self)
        expiry = patch.object(pool, 'END', timezone.now() + timedelta(days=1))
        expiry.start()
        self.addCleanup(expiry.stop)
        self.account, _ = CreditAccount.objects.update_or_create(
            user=self.user, defaults={'balance_usd': '0'})
        self.command('enable')

    def assert_free(self):
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance_usd, 0)
        self.assertFalse(CreditLedgerEntry.objects.exists())
        self.assertFalse(AIUsageCharge.objects.exists())

    def test_member_and_visitor_menus_share_the_current_trial_state(self):
        from django.test import Client
        self.d.public_browsing_enabled = True
        self.d.save()
        guest = Client()
        visitor = Client()
        visitor.force_login(self.outsider)
        for action, mode in [('enable', 'sponsored'), ('pause', 'paused'), ('paid', 'paid')]:
            self.command(action)
            for client, name in [(guest, 'public-practice'), (visitor, 'public-practice'),
                                 (self.client, 'practice')]:
                with self.subTest(mode=mode, name=name):
                    page = client.get(self.url(name))
                    self.assertEqual(page.context['practice_payment'], mode)
                    self.assertContains(page, 'Start flashcards')
                    self.assertNotContains(page, 'any charges')
        self.assertFalse(PracticeReservation.objects.exists())
        self.assert_free()

    def test_voice_at_zero_credit_with_personal_key_and_repeat_delivery(self):
        Profile.objects.update_or_create(user=self.user, defaults={
            'use_personal_openai_key': True, 'openai_api_key': 'personal-test'})
        self.assertContains(self.client.get(self.url('practice')), 'Free during the trial')
        page = self.client.get(self.url('picture-practice'), follow=True)
        self.assertContains(page, 'recording to OpenAI')
        self.assertNotContains(page, 'estimated charges')
        with patch('community_dictionary.photo_ai.api_credentials',
                   side_effect=AssertionError('personal route')):
            study = self.attempt('voice')
            practice.run(study.pk)
            practice.run(study.pk)
        study.refresh_from_db()
        self.assertEqual(study.status, 'feedback')
        self.assertEqual(CaptureSpeech.objects.get().status, 'ready')
        for provider in (self.asr, self.review, self.tts):
            self.assertEqual(provider.call_count, 1)
        self.assertEqual(self.asr.call_args.args[-1], 'server-only-test')
        self.assertEqual(self.review.call_args.kwargs['api_key'], 'server-only-test')
        self.assertEqual(self.tts.call_args.kwargs['api_key'], 'server-only-test')
        self.assertEqual(pool.current().committed, 315 + 5000 + pool.TAKE)
        self.assertEqual(PracticeReservation.objects.count(), 3)
        self.assertNotContains(self.client.get(self.url('picture-practice-detail', study.pk)), 'US$')
        self.assert_free()

    def test_automatic_prompts_and_confirmation_all_sponsored(self):
        study = self.unclear()
        self.assertEqual(self.tts.call_count, 4)
        self.review.return_value = recognition.result(recognition.PROPOSED)
        self.assertEqual(self.act(study, 'use_suggestion', **self.confirmation()).status_code, 302)
        practice.run(study.pk)
        self.assertEqual(PracticeReservation.objects.filter(stage='speech').count(), 5)
        self.assertEqual(PracticeReservation.objects.filter(stage='confirmed').count(), 1)
        self.assert_free()

    def test_last_slot_cannot_be_spent_twice_or_reopened_by_clearing(self):
        first, second = self.attempt(), self.attempt()
        PracticeFund.objects.update(committed=pool.LIMIT - pool.REVIEW)
        self.review.side_effect = TimeoutError
        practice.run(first.pk)
        practice.run(second.pk)
        practice.run(first.pk)
        self.assertEqual(self.review.call_count, 1)
        self.assertEqual(pool.current().committed, pool.LIMIT)
        self.assertIsNone(PracticeReservation.objects.get().settled)
        self.assertEqual(self.act(first, 'discard').status_code, 302)
        self.command('pause')
        with self.assertRaises(CommandError):
            self.command('enable')
        self.assertEqual(pool.current().committed, pool.LIMIT)
        self.assertContains(self.client.get(self.url('picture-practice'), follow=True), 'paused')
        self.assert_free()

    def test_voice_does_not_begin_when_only_recognition_would_fit(self):
        study = self.attempt('voice')
        PracticeFund.objects.update(committed=pool.LIMIT - pool.ASR)
        practice.run(study.pk)
        self.asr.assert_not_called()
        self.review.assert_not_called()
        self.assert_free()

    def test_unknown_usage_and_no_room_for_optional_speech(self):
        study = self.attempt()
        PracticeFund.objects.update(committed=pool.LIMIT - pool.REVIEW)
        self.review.return_value.usage = None
        practice.run(study.pk)
        self.assertEqual(pool.current().committed, pool.LIMIT)
        self.assertEqual(CaptureSpeech.objects.get().status, 'failed')
        self.tts.assert_not_called()
        self.assert_free()

    def test_pause_and_return_to_paid_invalidate_earlier_consent(self):
        study = self.attempt()
        self.command('pause')
        practice.run(study.pk)
        self.command('enable')
        second = self.attempt()
        self.command('paid')
        self.account.balance_usd = 10
        self.account.save()
        practice.run(second.pk)
        self.review.assert_not_called()
        self.assertFalse(AIUsageCharge.objects.exists())
        self.assertNotIn('sponsored', practice.quote(self.user, self.d))
        self.assertContains(self.client.get(self.url('picture-practice'), follow=True), 'estimated charges')

    def test_no_fallback_on_missing_server_key_expiry_or_unknown_model(self):
        with self.settings(OPENAI_API_KEY=''), self.assertRaises(Conflict):
            practice.quote(self.user, self.d)
        with self.settings(COMMUNITY_DICTIONARY_PHOTO_MODEL='other'), self.assertRaises(Conflict):
            practice.quote(self.user, self.d)
        with patch.object(pool, 'END', timezone.now()), self.assertRaises(Conflict):
            practice.quote(self.user, self.d)

    def test_discard_during_call_and_uncertain_speech_keep_accounting(self):
        study = self.attempt()
        def finish(*args, **kwargs):
            self.act(study, 'discard')
            return base.fixtures.response(base.FEEDBACK)
        self.review.side_effect = finish
        practice.run(study.pk)
        self.assertEqual(pool.current().committed, 5000)
        self.review.side_effect = None
        self.tts.side_effect = TimeoutError
        self.feedback()
        self.assertEqual(pool.current().committed, 10000 + pool.HOLDS['speech'])
        self.assert_free()

    def test_cross_dictionary_holds_duplicate_delivery_and_single_refund(self):
        study = self.attempt()
        second = SimpleNamespace(pk='other', dictionary_id=self.d.pk+1, user_id=self.owner.pk,
                                 input_mode='practice', result=study.result)
        PracticeFund.objects.update(committed=pool.LIMIT - 2 * pool.REVIEW)
        ticket = pool.reserve(study, 'review')
        with self.assertRaises(IntegrityError):
            pool.reserve(study, 'review')
        pool.reserve(second, 'review')
        with self.assertRaises(Conflict):
            pool.reserve(study, 'transcribe')
        pool.settle(ticket, 2000)
        pool.settle(ticket, 2000)
        self.assertEqual(pool.current().committed, pool.LIMIT - pool.REVIEW + 2000)

    def test_silent_retry_guidance_and_unexpected_cost_fail_closed(self):
        study = self.attempt()
        ticket = pool.reserve(study, 'speech', 5)
        pool.speech(ticket, {'attempts': [{'outcome': 'near_silent'}, {'outcome': 'usable'}],
                             'english_homographs': ['read']})
        self.assertEqual(pool.current().committed, pool.HOLDS['speech'])
        ticket = pool.reserve(study, 'review')
        pool.settle(ticket, pool.REVIEW + 1)
        self.assertEqual(pool.current().mode, 'blocked')
        with self.assertRaises(CommandError):
            self.command('enable')

    def test_reactivation_does_not_reset_and_report_uses_distinct_days(self):
        self.feedback()
        amount = pool.current().committed
        self.command('pause')
        self.command('enable')
        self.assertEqual(pool.current().committed, amount)
        PracticeReservation.objects.update(created_at=timezone.now()-timedelta(days=2))
        self.feedback()
        summary = self.command()
        self.assertIn('participants 1, returning 1', summary)
        self.assertNotIn(self.user.username, summary)
