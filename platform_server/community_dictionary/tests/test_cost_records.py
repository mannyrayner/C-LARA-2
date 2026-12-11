"""Cost evidence survives draft expiry; unknown totals never become zero."""
import json
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

from django.core.management import call_command
from django.test import Client, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from community_dictionary import cost_records as costs, resource_statistics as stats
from community_dictionary.models import AudioStudy, Dictionary, Event, ImageStudy
from projects.models import AIUsageCharge
from . import test_workflow as workflow


class DurableCostTests(TransactionTestCase):
    url = workflow.WorkflowTests.url

    def setUp(self):
        workflow.WorkflowTests.setUp(self)
        self.client.force_login(self.owner)

    def audio(self, dictionary=None, **values):
        return AudioStudy.objects.create(dictionary=dictionary or self.dictionary, user=self.owner,
            expires_at=timezone.now() - timedelta(days=2), source_text_version=1, source_text_id=1,
            **values)

    def test_new_resource_has_complete_coverage_but_legacy_does_not(self):
        self.assertEqual(costs.api_information(self.dictionary)['amount'], Decimal('0'))
        Event.objects.filter(dictionary=self.dictionary, action=costs.COVERAGE).delete()
        result = costs.api_information(self.dictionary)
        self.assertIsNone(result['amount'])
        self.assertEqual(result['basis'], 'unavailable')

    def test_known_attempts_retries_and_failure_cost_survive_expiry(self):
        self.audio(status='discarded', cost_usd='0.12')
        self.audio(status='failed', cost_usd='0.03')
        before = costs.api_information(self.dictionary)
        self.assertEqual(before['amount'], Decimal('0.15'))
        call_command('expire_photo_studies', stdout=BytesIOText())
        self.assertFalse(AudioStudy.objects.exists())
        self.assertEqual(costs.api_information(self.dictionary)['amount'], Decimal('0.15'))

    def test_unknown_and_pending_cost_hide_total_even_after_deletion(self):
        self.audio(status='saved', cost_usd='0.12')
        unknown = self.audio(status='failed')
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])
        unknown.delete()
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])
        self.assertEqual(costs.receipt_summary(self.dictionary)['amount'], Decimal('0.12'))
        self.assertIsNone(stats.information(self.dictionary)['combined'])

    def test_duplicate_mirrors_and_repeated_saves_do_not_double_charge(self):
        row = self.audio(status='saved', cost_usd='0.12')
        for _ in range(2):
            AIUsageCharge.objects.create(user=self.owner, request_type=f'tts:{row.pk}', cost_usd='0.12')
            row.save()
        row.delete()
        self.assertEqual(costs.receipt_summary(self.dictionary)['amount'], Decimal('0.12'))

    def test_placeholder_zero_is_unavailable_and_personal_key_cost_is_retained(self):
        row = ImageStudy.objects.create(dictionary=self.dictionary, user=self.owner,
            expires_at=timezone.now(), status='failed', accounted=True)
        AIUsageCharge.objects.create(user=self.owner, request_type=f'image:{row.pk}', cost_usd=0,
            notes='Usage unavailable; zero is a placeholder, not a zero-cost claim.')
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])
        personal = Dictionary.objects.create(owner=self.owner, name='Personal API resource')
        self.audio(personal, status='saved', cost_usd='0.02', personal_key=True)
        self.assertEqual(costs.api_information(personal)['amount'], Decimal('0.02'))

    def test_picture_planning_and_image_receipts_settle_once(self):
        row = ImageStudy.objects.create(dictionary=self.dictionary, user=self.owner,
            expires_at=timezone.now(), status='processing', usage={'lemma_picture': {
                'started': True, 'finished': False, 'planning_started': True,
                'planning_cost': None, 'image_started': False}})
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])
        row.usage = {'lemma_picture': {'started': True, 'finished': True,
            'planning_started': True, 'planning_cost': '0.003', 'image_started': True, 'image_cost': '0.05'}}
        row.status = 'saved'; row.cost_usd = Decimal('0.05'); row.save()
        self.assertEqual(costs.api_information(self.dictionary)['amount'], Decimal('0.053'))
        row.delete()
        self.assertEqual(costs.api_information(self.dictionary)['amount'], Decimal('0.053'))

    def test_historical_estimate_replaces_covered_subtotal_then_adds_later_requests(self):
        self.audio(status='saved', cost_usd='18.7649')
        cutoff = timezone.now()
        costs.reconcile(self.dictionary, self.owner, previous=0, mode='estimate', value='111.3093',
            through=cutoff, source='Synthetic tranche reconstruction, approximate.')
        self.audio(status='saved', cost_usd='0.02')
        result = costs.api_information(self.dictionary)
        self.assertEqual(result['amount'], Decimal('111.3293'))
        self.assertEqual(result['basis'], 'estimate')
        self.assertEqual(result['known']['amount'], Decimal('18.7849'))
        current = costs.reconciliation(self.dictionary)
        with self.assertRaises(costs.Conflict):
            costs.reconcile(self.dictionary, self.owner, previous=0, mode='unavailable', value=None,
                through=timezone.now(), source='Stale request')
        costs.reconcile(self.dictionary, self.owner, previous=current['id'], mode='unavailable', value=None,
            through=timezone.now(), source='Later evidence cannot support a total.')
        self.assertEqual(Event.objects.filter(action=costs.RECONCILIATION).count(), 2)
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])

    def test_recent_active_request_refuses_reconciliation(self):
        AudioStudy.objects.create(dictionary=self.dictionary, user=self.owner,
            status='processing', expires_at=timezone.now() + timedelta(days=1),
            source_text_version=1, source_text_id=1)
        with self.assertRaises(costs.Conflict):
            costs.reconcile(self.dictionary, self.owner, previous=0, mode='estimate',
                value='1', through=timezone.now(), source='Active work is not historical.')
        self.assertIsNone(costs.reconciliation(self.dictionary))

    def test_historical_interrupted_request_is_bound_to_its_receipt_snapshot(self):
        created = timezone.now() - timedelta(days=2)
        Dictionary.objects.filter(pk=self.dictionary.pk).update(created_at=created)
        self.dictionary.refresh_from_db()
        row = AudioStudy.objects.create(dictionary=self.dictionary, user=self.owner,
            created_at=created + timedelta(hours=1), expires_at=timezone.now() + timedelta(days=10),
            status='processing', source_text_version=1, source_text_id=1)
        cutoff = timezone.now() - timedelta(hours=1)
        record = costs.reconcile(self.dictionary, self.owner, previous=0, mode='estimate',
            value='111.3093', through=cutoff, source='x' * 160)
        self.assertLessEqual(len(record.detail), 400)
        self.assertEqual(costs.api_information(self.dictionary)['amount'], Decimal('111.3093'))
        row.save()  # An identical observation is not a later charge.
        self.assertEqual(costs.api_information(self.dictionary)['amount'], Decimal('111.3093'))
        row.status = 'saved'; row.cost_usd = Decimal('0.02'); row.save()
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])
        current = costs.reconciliation(self.dictionary)
        costs.reconcile(self.dictionary, self.owner, previous=current['id'], mode='estimate',
            value='111.3293', through=cutoff, source='Reviewed late receipt; estimate revised.')
        row.delete()  # Expiry preserves the identical final observation.
        self.assertEqual(costs.api_information(self.dictionary)['amount'], Decimal('111.3293'))

    def test_receipts_are_private_in_history_and_dictionary_export(self):
        self.audio(status='saved', cost_usd='0.12')
        self.dictionary.statistics_public = True
        self.dictionary.public_browsing_enabled = True
        self.dictionary.save()
        page = Client().get(reverse('community_dictionary:public-resource-information', args=[self.dictionary.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'Reconcile historical costs')
        response = self.client.get(self.url('export'))
        with ZipFile(BytesIO(b''.join(response.streaming_content))) as archive:
            rows = json.loads(archive.read('records.json'))
        self.assertFalse(any(r['model'] == 'community_dictionary.event' and
            r['fields']['action'].startswith(costs.PREFIX) for r in rows))

    def test_staff_reconciliation_and_unavailable_rendering(self):
        target = reverse('community_dictionary:resource-reconciliation', args=[self.dictionary.pk])
        self.assertEqual(self.client.get(target).status_code, 404)
        self.owner.is_staff = True; self.owner.save()
        Event.objects.filter(dictionary=self.dictionary, action=costs.COVERAGE).delete()
        info = reverse('community_dictionary:resource-information', args=[self.dictionary.pk])
        self.assertContains(self.client.get(info), 'Cost not available')
        self.assertEqual(self.client.get(target).status_code, 200)
        result = self.client.post(target, {'previous':0, 'mode':'estimate', 'value':'111.3093',
            'through':timezone.now().isoformat(), 'source':'Synthetic reconstruction; not an invoice.'})
        self.assertEqual(result.status_code, 302)
        page = self.client.get(info)
        self.assertContains(page, 'Reconstructed API estimate')
        self.assertContains(page, '111.31')
        self.assertEqual(self.client.post(target, {'previous':0, 'mode':'unavailable',
            'through':timezone.now().isoformat(), 'source':'Stale update'}).status_code, 400)

    def test_read_is_nonmutating_and_other_dictionary_cannot_supply_cost(self):
        other = Dictionary.objects.create(owner=self.owner, name='Other resource')
        row = self.audio(other, status='saved', cost_usd='7')
        AIUsageCharge.objects.create(user=self.member, request_type=f'tts:{row.pk}', cost_usd='99')
        before = Event.objects.count()
        self.assertEqual(costs.api_information(self.dictionary)['amount'], 0)
        self.assertEqual(costs.api_information(other)['amount'], 7)
        self.assertEqual(Event.objects.count(), before)

    def test_many_receipts_use_batched_mirror_reads(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for _ in range(100):
            self.audio(status='saved', cost_usd='0.01')
        with CaptureQueriesContext(connection) as captured:
            result = costs.receipt_summary(self.dictionary)
        self.assertEqual(result['amount'], Decimal('1'))
        self.assertLess(len(captured), 15)

    def test_rolled_back_result_keeps_committed_attempt_unresolved(self):
        from django.db import transaction
        row = self.audio(status='processing')
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                row.status = 'saved'; row.cost_usd = Decimal('0.2'); row.save()
                raise RuntimeError('Result transaction failed after the provider call')
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])
        row.refresh_from_db(); row.delete()
        self.assertIsNone(costs.api_information(self.dictionary)['amount'])

    def test_shared_port_speech_marks_an_otherwise_finished_item_pending(self):
        from community_dictionary.models import Contribution, Entry, LanguagePort, PortItem, PortRun, PortSpeech
        destination = Dictionary.objects.create(owner=self.owner, name='Copy destination', language='English')
        entry = Entry.objects.create(dictionary=self.dictionary, created_by=self.owner)
        word = Contribution.objects.create(entry=entry, author=self.owner, kind='text',
            text_field='word', word='star', status='accepted')
        port = LanguagePort.objects.create(source=self.dictionary, destination=destination,
            user=self.owner, name='Synthetic port', language='English')
        run = PortRun.objects.create(port=port, expires_at=timezone.now(), payer='credits')
        item = PortItem.objects.create(run=run, source_entry=entry, status='ready',
            started_at=timezone.now(), finished_at=timezone.now(), translation_cost='0.001')
        clip = PortSpeech.objects.create(run=run, item=item, entry=entry, text=word,
            started_at=timezone.now(), status='running')
        self.assertIsNone(costs.api_information(destination)['amount'])
        item.audio_cost = Decimal('0.01'); item.save()
        clip.status = 'ready'; clip.report = {'speech_cost_usd':'0.01'}; clip.save()
        self.assertEqual(costs.api_information(destination)['amount'], Decimal('0.011'))


class BytesIOText:
    def write(self, value):
        return len(value)

    def flush(self):
        pass
