from datetime import timedelta
from decimal import Decimal
import io
from pathlib import Path
import tempfile
from unittest.mock import patch
import uuid

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from community_dictionary import image_batches as batches
from community_dictionary.models import Contribution, Dictionary, Entry, ImageStudy
from community_dictionary.storage import write_upload


@override_settings(OPENAI_API_KEY='fixture-key', CREDITS_ENABLED=False,
    COMMUNITY_DICTIONARY_IMAGE_MODEL='gpt-image-2.5-sunburst',
    COMMUNITY_DICTIONARY_IMAGE_ALLOWANCE_USD='0.50', COMMUNITY_DICTIONARY_IMAGE_DAILY_LIMIT=20,
    COMMUNITY_DICTIONARY_IMAGE_CONCURRENCY=2)
class ImageBatchTests(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        media = override_settings(COMMUNITY_DICTIONARY_MEDIA_ROOT=Path(temporary.name))
        media.enable()
        self.addCleanup(media.disable)
        users = get_user_model().objects
        self.owner = users.create_user('batch-owner')
        self.outsider = users.create_user('batch-outsider')
        self.dictionary = Dictionary.objects.create(owner=self.owner, name='Fixture', language='Italian',
            image_generation_enabled=True)
        self.entries = [Entry.objects.create(dictionary=self.dictionary, created_by=self.owner, word=word)
                        for word in ('Plum', 'Pear', 'Fig')]
        data = io.BytesIO()
        Image.new('RGB', (40, 40), '#987345').save(data, 'JPEG')
        self.prepared = (data.getvalue(), 'image/jpeg', '.jpg')
        hidden = Entry.objects.create(dictionary=self.dictionary, created_by=self.owner, archived=True)
        style = Contribution.objects.create(entry=hidden, author=self.owner, kind='image',
            status='accepted', body='Watercolour', provenance={'role': 'dictionary_style'},
            **write_upload(self.prepared, self.dictionary.pk, []))
        self.dictionary.image_style = style
        self.dictionary.save(update_fields=['image_style'])
        self.client.force_login(self.owner)

    def url(self, name, *extra):
        return reverse('community_dictionary:'+name, args=[self.dictionary.pk, *extra])

    def submit(self, **override):
        data = {'submission_id': str(uuid.uuid4()), 'style_id': self.dictionary.image_style_id,
                'policy_revision': self.dictionary.image_generation_revision, 'image_consent': 'on',
                'ceiling': '1.50', 'instructions': '\n'.join(
                    f'{entry.pk} | Show a {entry.word}' for entry in self.entries)}
        data.update(override)
        return self.client.post(self.url('image-batches'), data)

    def batch(self):
        return uuid.UUID(batches.metadata(ImageStudy.objects.order_by('created_at').first())['id'])

    def rows(self, batch):
        return sorted(batches.studies(self.dictionary, self.owner, batch),
                      key=lambda row: batches.metadata(row)['position'])

    def action(self, batch, action):
        return self.client.post(self.url('image-batch-action', batch), {'action': action})

    def test_durable_queue_replay_and_pause_cancel_only_unstarted(self):
        token = uuid.uuid4()
        with patch.object(batches, 'queue') as enqueue, self.captureOnCommitCallbacks(execute=True):
            result = self.submit(submission_id=token)
            self.assertEqual(result.status_code, 302)
            self.assertEqual(self.submit(submission_id=token).url, result.url)
        batch = self.batch()
        enqueue.assert_called_once_with(batch)
        self.assertEqual(batches.images.started_studies().count(), 0)
        first = batches.claim(batch)
        self.assertIsNotNone(first)
        self.action(batch, 'pause')
        self.assertIsNone(batches.claim(batch))
        self.action(batch, 'resume')
        second = batches.claim(batch)
        self.assertNotEqual(first[0], second[0])
        self.assertIsNone(batches.claim(batch))
        self.action(batch, 'cancel')
        self.assertEqual([batches.status(row) for row in self.rows(batch)],
                         ['generating', 'generating', 'cancelled'])
        self.assertIsNone(batches.claim(batch))

    def test_preview_review_is_private_and_saves_pending(self):
        original = Contribution.objects.create(entry=self.entries[0], author=self.owner, kind='image',
            status='accepted', **write_upload(self.prepared, self.dictionary.pk, []))
        Entry.objects.filter(pk=self.entries[0].pk).update(selected_image=original)
        self.submit()
        batch = self.batch()
        with patch.object(batches.images, 'generate',
                return_value=(self.prepared, {'prompt_tokens': 100, 'completion_tokens': 1000}, '')) as generate:
            batches.run(batch)
        generate.assert_called_once()
        study = self.rows(batch)[0]
        self.assertEqual(batches.status(study), 'ready')
        self.assertIn('generated_at', batches.metadata(study))
        self.assertEqual(study.cost_usd, Decimal('0.030500'))
        self.assertEqual(self.entries[0].contributions.count(), 1)
        self.assertContains(self.client.get(self.url('image-batch', batch)), 'Review preview')
        self.assertContains(self.client.get(self.url('image-study', study.pk)), 'Save as a pending picture')
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url('image-batch', batch)).status_code, 404)
        self.assertEqual(self.client.get(self.url('image-media', study.pk)).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.url('image-action', study.pk),
            {'action': 'save', 'consent': 'on', 'publish_now': 'on'}).status_code, 302)
        study.refresh_from_db()
        self.assertEqual(study.saved_contribution.status, 'pending')
        self.entries[0].refresh_from_db()
        self.assertEqual(self.entries[0].selected_image, original)

    def test_changed_entry_and_interrupted_attempt_are_never_resent(self):
        self.submit()
        batch = self.batch()
        receipt, _ = batches.claim(batch)
        cutoff = timezone.now() - batches.ORPHAN_AFTER - timedelta(seconds=1)
        ImageStudy.objects.filter(pk=receipt.pk).update(created_at=cutoff)
        Entry.objects.filter(pk=self.entries[1].pk).update(text_version=2)
        with patch.object(batches.images, 'generate', return_value=(None, {}, 'provider_or_image_error')) as generate:
            batches.run(batch)
            batches.run(batch)
        generate.assert_called_once()
        items = self.rows(batch)
        self.assertEqual([batches.status(item) for item in items], ['interrupted', 'stale', 'failed'])
        self.assertEqual(batches.costs(items), (Decimal('0'), Decimal('1.000000'), 2))
        self.assertContains(self.client.get(self.url('image-batch', batch)), 'New attempts require a fresh spending approval')
        state = self.client.get(self.url('image-batches'), {'retry': batch})
        self.assertContains(state, f'{self.entries[0].pk} | Show a Plum')
        self.assertContains(state, f'{self.entries[2].pk} | Show a Fig')

    def test_retry_prefill_round_trips_saved_multiline_guidance(self):
        self.submit(guidance='Keep the same clothes.')
        batch = self.batch()
        receipt, _ = batches.claim(batch)
        ImageStudy.objects.filter(pk=receipt.pk).update(
            created_at=timezone.now() - batches.ORPHAN_AFTER - timedelta(seconds=1))
        response = self.client.get(self.url('image-batches'), {'retry': batch})
        form = response.context['form']
        self.assertIn('Reviewed guidance:', form.initial['instructions'])
        self.assertEqual(len(form.initial['instructions'].splitlines()), 1)
        from community_dictionary.image_batch_views import BatchForm
        parsed = BatchForm({'instructions': form.initial['instructions'],
            'ceiling': '0.50', 'style_id': self.dictionary.image_style_id,
            'policy_revision': self.dictionary.image_generation_revision,
            'image_consent': 'on'})
        self.assertTrue(parsed.is_valid(), parsed.errors)
        self.assertEqual(list(parsed.cleaned_data['instructions']), [receipt.entry_id])
        self.assertEqual(ImageStudy.objects.count(), 3)

    def test_budget_checked_on_creation_and_after_provider_usage(self):
        self.assertContains(self.submit(ceiling='1.49'), 'require at least')
        self.assertFalse(ImageStudy.objects.exists())
        self.submit()
        batch = self.batch()
        with patch.object(batches.images, 'generate',
                return_value=(self.prepared, {'completion_tokens': 40000}, '')) as generate:
            batches.run(batch)
            batches.run(batch)
        generate.assert_called_once()
        waiting = self.rows(batch)[1]
        self.assertIn('spending ceiling', batches.metadata(waiting)['paused'])

    def test_preview_expiration_keeps_native_attempt_and_cost(self):
        self.submit()
        batch = self.batch()
        with patch.object(batches.images, 'generate',
                return_value=(self.prepared, {'completion_tokens': 1000}, '')):
            batches.run(batch)
        first = self.rows(batch)[0]
        ImageStudy.objects.filter(pk=first.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
        call_command('expire_photo_studies')
        first.refresh_from_db()
        self.assertFalse(first.file_path)
        self.assertFalse(first.subject)
        self.assertEqual(batches.status(first), 'ready')
        self.assertEqual(first.cost_usd, Decimal('0.030000'))

    def review_item(self, batch, item, **override):
        item.entry.refresh_from_db()
        data = {'review_token': str(uuid.uuid4()), 'snapshot': batches.snapshot(item.entry),
                'preference': 'candidate', 'comment': 'Clearer action', 'reusable': 'on'}
        data.update(override)
        return self.client.post(self.url('image-batch-review', batch, item.pk), data)

    def test_pilot_holds_unstarted_requests_until_review_and_explicit_release(self):
        self.submit(pilot_size=1)
        batch = self.batch()
        with patch.object(batches.images, 'generate', return_value=(self.prepared, {}, '')) as generate:
            batches.run(batch)
            self.action(batch, 'resume')
            batches.run(batch)
        generate.assert_called_once()
        self.assertEqual(self.action(batch, 'release-pilot').status_code, 409)
        first = self.rows(batch)[0]
        response = self.client.get(self.url('image-batch', batch))
        self.assertContains(response, 'Current main picture')
        self.assertContains(response, 'Candidate')
        self.assertContains(response, 'Save private review')
        self.assertEqual(self.review_item(batch, first).status_code, 302)
        self.assertEqual(self.action(batch, 'release-pilot').status_code, 302)
        self.assertIsNotNone(batches.claim(batch))
        self.assertFalse(Contribution.objects.filter(entry__in=self.entries).exists())

    def test_reviews_are_private_idempotent_versioned_and_do_not_publish(self):
        self.submit()
        batch = self.batch()
        with patch.object(batches.images, 'generate', return_value=(self.prepared, {}, '')):
            batches.run(batch)
        first = self.rows(batch)[0]
        token = str(uuid.uuid4())
        self.assertEqual(self.review_item(batch, first, review_token=token).status_code, 302)
        self.assertEqual(self.review_item(batch, first, review_token=token).status_code, 302)
        self.assertEqual(self.review_item(batch, first, preference='current', comment='').status_code, 400)
        self.assertEqual(self.review_item(batch, first, preference='current', comment='Wrong person').status_code, 302)
        first.refresh_from_db()
        history = batches.metadata(first)['reviews']
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]['candidate_study_id'], str(first.pk))
        self.assertIsNone(history[0]['current_image_id'])
        self.assertFalse(Contribution.objects.filter(entry__in=self.entries).exists())
        self.client.force_login(self.outsider)
        self.assertEqual(self.review_item(batch, first).status_code, 404)
        self.client.force_login(self.owner)
        stale = batches.snapshot(first.entry)
        Entry.objects.filter(pk=first.entry_id).update(text_version=9)
        self.assertEqual(self.review_item(batch, first, snapshot=stale).status_code, 409)
        ImageStudy.objects.filter(pk=first.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
        call_command('expire_photo_studies')
        first.refresh_from_db()
        self.assertEqual(batches.metadata(first)['reviews'], history)

    def test_pilot_guidance_requires_consent_and_changes_only_held_prompts(self):
        self.submit(pilot_size=1)
        batch = self.batch()
        with patch.object(batches.images, 'generate', return_value=(self.prepared, {}, '')):
            batches.run(batch)
        first = self.rows(batch)[0]
        self.review_item(batch, first)
        url = self.url('image-batch-action', batch)
        data = {'action': 'release-pilot', 'guidance': 'Keep the same character clothing.'}
        self.assertEqual(self.client.post(url, data).status_code, 400)
        data['guidance_consent'] = 'on'
        self.assertEqual(self.client.post(url, data).status_code, 302)
        rows = self.rows(batch)
        self.assertNotIn(data['guidance'], rows[0].prompt)
        self.assertIn(data['guidance'], rows[1].prompt)
        self.assertEqual(batches.metadata(rows[1])['guidance_approved_by'], self.owner.pk)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.rows(batch)[1].subject.count(data['guidance']), 1)

    def test_pilot_deferral_and_stale_review_do_not_release_requests(self):
        self.submit(pilot_size=1)
        batch = self.batch()
        with patch.object(batches.images, 'generate', return_value=(self.prepared, {}, '')):
            batches.run(batch)
        first = self.rows(batch)[0]
        self.review_item(batch, first, preference='defer')
        self.assertEqual(self.action(batch, 'release-pilot').status_code, 409)
        self.review_item(batch, first)
        Entry.objects.filter(pk=first.entry_id).update(text_version=2)
        self.assertEqual(self.action(batch, 'release-pilot').status_code, 409)
        self.assertIsNone(batches.claim(batch))

    def test_failure_diagnostic_is_private_and_omits_unapproved_exception_names(self):
        class PrivateProviderDetail(Exception):
            pass
        self.submit(pilot_size=1)
        batch = self.batch()
        with patch.object(batches.images, 'generate', side_effect=PrivateProviderDetail('PRIVATE BODY')):
            with self.assertRaises(PrivateProviderDetail):
                batches.run(batch)
        row = self.rows(batch)[0]
        self.assertEqual(batches.metadata(row)['worker_failure']['category'], 'Unclassified worker failure')
        self.assertEqual(batches.metadata(row)['worker_failure']['phase'], 'provider_call')
        response = self.client.get(self.url('image-batch', batch))
        self.assertContains(response, 'Recorded worker failure')
        self.assertNotContains(response, 'PrivateProviderDetail')
        self.assertNotContains(response, 'PRIVATE BODY')
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url('image-batch', batch)).status_code, 404)

    def test_accounting_failure_retains_safe_phase_and_usage_without_replay(self):
        self.submit(pilot_size=1)
        batch = self.batch()
        with patch.object(batches.images, 'generate', return_value=(self.prepared,
                {'completion_tokens': 1000, 'secret': 'PRIVATE'}, '')) as generate, \
                patch.object(batches.images, 'account', side_effect=RuntimeError('PRIVATE ERROR')):
            with self.assertRaises(RuntimeError):
                batches.run(batch)
            batches.run(batch)
        generate.assert_called_once()
        row = self.rows(batch)[0]
        failure = batches.metadata(row)['worker_failure']
        self.assertEqual(failure['phase'], 'accounting')
        self.assertEqual(failure['category'], 'RuntimeError')
        self.assertEqual(failure['returned_usage'], {'completion_tokens': 1000})
        self.assertFalse(row.accounted)
        self.assertIsNone(row.cost_usd)
        self.assertEqual(batches.metadata(row)['state'], 'generating')
        self.assertTrue(batches.metadata(self.rows(batch)[1])['pilot_hold'])
        self.assertNotIn('PRIVATE', str(row.usage))

    def test_diagnostic_storage_failure_is_best_effort(self):
        self.submit(pilot_size=1)
        batch = self.batch()
        with patch.object(batches.ImageStudy.objects, 'select_for_update', side_effect=ValueError):
            # claim also locks rows, so exercise the best-effort recorder directly.
            batches.record_worker_failure(self.rows(batch)[0].pk, 'provider_call', RuntimeError('private'), {})

    def test_installed_synthetic_smoke_rolls_back_diagnostic_fixture(self):
        from community_dictionary.staging_image_batch_check import check
        users_before = get_user_model().objects.count()
        studies_before = ImageStudy.objects.count()
        check()
        self.assertEqual(get_user_model().objects.count(), users_before)
        self.assertEqual(ImageStudy.objects.count(), studies_before)
