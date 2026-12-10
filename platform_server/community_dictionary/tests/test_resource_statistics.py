"""Accounting estimates never grant access, change content or call providers."""
import json
from datetime import datetime, timezone as tz
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from django.core import serializers
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from community_dictionary import overheads, resource_statistics as stats
from community_dictionary.models import AudioStudy, Contribution, Dictionary, Entry, Event, ImageStudy, Membership
from projects.models import AIUsageCharge
from . import test_workflow as workflow


class ResourceStatisticsTests(TestCase):
    url = workflow.WorkflowTests.url

    def setUp(self):
        workflow.WorkflowTests.setUp(self)
        self.client.force_login(self.owner)
        self.dictionary.created_at = datetime(2026, 11, 1, tzinfo=tz.utc)
        self.dictionary.presentation_mode = 'simple'
        self.dictionary.save()

    def info(self, name='resource-information', client=None, dictionary=None):
        return (client or self.client).get(reverse('community_dictionary:' + name,
            args=[(dictionary or self.dictionary).pk]))

    def card(self, dictionary=None, word='The Seventh Seal', day=2, status='accepted', events=True):
        d = dictionary or self.dictionary
        at = datetime(2026, 12, day, tzinfo=tz.utc)
        entry = Entry.objects.create(dictionary=d, created_by=self.owner, entry_type='word', word=word)
        part = Contribution.objects.create(entry=entry, author=self.owner, kind='text',
            text_field='word', word=word, status=status, created_at=at)
        if events:
            Event.objects.create(dictionary=d, entry=entry, actor=self.owner, action='accept',
                detail=f'Contribution {part.pk}', created_at=at)
        return entry, part

    def row(self):
        return {'pro_usd': '100', 'aws_aud': '100', 'usd_per_aud': '0.5',
            'rate_date': '2026-12-01', 'rate_source': 'Synthetic test rate'}

    def test_private_default_owner_coowner_and_nonowner_boundaries(self):
        self.assertFalse(Dictionary().statistics_public)
        self.assertEqual(self.info().status_code, 200)
        Membership.objects.filter(dictionary=self.dictionary, user=self.third).update(
            role='co_owner', accepted=True, status='active')
        coowner = Client(); coowner.force_login(self.third)
        self.assertEqual(self.info(client=coowner).status_code, 200)
        member = Client(); member.force_login(self.member)
        with patch('community_dictionary.resource_statistics.information') as aggregate:
            self.assertEqual(self.info(client=member).status_code, 404)
            self.assertEqual(self.info('public-resource-information', Client()).status_code, 404)
            aggregate.assert_not_called()
        page = member.get(self.url('dictionary'))
        self.assertNotContains(page, 'Resource information')

    def test_optin_never_changes_dictionary_privacy_and_posts_require_owner(self):
        before = Dictionary.objects.values().get(pk=self.dictionary.pk)
        target = reverse('community_dictionary:resource-information-visibility', args=[self.dictionary.pk])
        member = Client(); member.force_login(self.member)
        self.assertEqual(member.post(target, {'previous': 'private', 'statistics_public': 'on'}).status_code, 404)
        result = self.client.post(target, {'previous': 'private', 'statistics_public': 'on'})
        self.assertEqual(result.status_code, 302)
        after = Dictionary.objects.values().get(pk=self.dictionary.pk)
        self.assertTrue(after.pop('statistics_public')); before.pop('statistics_public')
        self.assertEqual(before, after)
        self.assertEqual(self.info(client=member).status_code, 200)
        self.assertEqual(self.info('public-resource-information', Client()).status_code, 404)
        self.assertEqual(self.client.post(target, {'previous': 'private'}).status_code, 409)
        self.assertEqual(self.client.get(target).status_code, 405)

    def test_public_flag_still_requires_public_dictionary_and_no_private_details(self):
        self.dictionary.statistics_public = True
        self.dictionary.public_browsing_enabled = True
        self.dictionary.save()
        page = self.info('public-resource-information', Client())
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Recorded API spend')
        self.assertNotContains(page, 'Save information visibility')
        self.assertNotContains(page, 'Manage monthly overhead')
        self.assertIn('no-store', page['Cache-Control'])
        self.dictionary.hidden = True; self.dictionary.save()
        self.assertEqual(self.info('public-resource-information', Client()).status_code, 404)

    def test_views_and_accounting_changes_do_not_change_content_timestamp(self):
        entry, part = self.card()
        before = stats.information(self.dictionary)['updated']
        self.info(); self.info()
        Event.objects.create(dictionary=self.dictionary, actor=self.owner, action='statistics_visibility')
        Event.objects.create(dictionary=self.dictionary, actor=self.owner, action='dictionary_settings')
        overheads.save_month('2026-12', self.row(), revision=0, actor=self.owner.pk)
        self.assertEqual(stats.information(self.dictionary)['updated'], before)
        at = datetime(2026, 12, 3, tzinfo=tz.utc)
        Event.objects.create(dictionary=self.dictionary, entry=entry, actor=self.owner,
            action='withdraw_contribution', created_at=at)
        self.assertEqual(stats.information(self.dictionary)['updated'], at)

    def test_monthly_proportion_first_acceptance_and_withdrawal_retention(self):
        other = Dictionary.objects.create(owner=self.owner, name='Other', language='English')
        personal = Dictionary.objects.create(owner=self.owner, name='Personal', personal=True)
        entry, part = self.card()
        self.card(other); self.card(other, day=3); self.card(personal)
        self.card(status='pending', events=False)
        revised = Contribution.objects.create(entry=entry, author=self.owner, kind='text',
            text_field='word', word='A later wording', status='accepted', created_at=timezone.now())
        Event.objects.create(dictionary=self.dictionary, entry=entry, actor=self.owner,
            action='accept', detail=f'Contribution {revised.pk}')
        part.status = 'withdrawn'; part.save(); entry.archived = True; entry.save()
        data = {'months': {'2026-12': self.row()}}
        result = stats.allocation(self.dictionary, data, now=datetime(2026, 12, 10, tzinfo=tz.utc))
        self.assertEqual(result['amount'], Decimal('50'))
        self.assertEqual(result['rows'][0]['cards'], 1)
        self.assertTrue(result['rows'][0]['provisional'])

    def test_legacy_and_missing_months_remain_explicit_and_no_output_unallocated(self):
        self.card(events=False)
        missing = stats.allocation(self.dictionary, {'months': {}})
        self.assertEqual(missing['unconfigured'], 1)
        self.assertTrue(missing['rows'][0]['approximate'])
        configured = stats.allocation(self.dictionary, {'months': {'2026-11': self.row()}})
        row = configured['rows'][0]
        self.assertTrue(row['unallocated']); self.assertEqual(row['amount'], 0)

    def test_real_withdrawal_to_private_collection_keeps_original_card_count(self):
        from community_dictionary.collections import withdraw
        entry, part = self.card()
        before, _ = stats.card_history()
        withdraw(self.owner, [part.pk])
        part.refresh_from_db()
        self.assertTrue(part.entry.dictionary.personal)
        after, _ = stats.card_history()
        self.assertEqual(before, after)

    def test_retained_api_attempts_are_not_counted_again_through_charge_mirrors(self):
        expires = timezone.now()
        audio = AudioStudy.objects.create(dictionary=self.dictionary, user=self.owner,
            expires_at=expires, source_text_version=1, source_text_id=1,
            status='discarded', cost_usd='0.12')
        for _ in range(2):
            AIUsageCharge.objects.create(user=self.owner, request_type=f'tts:{audio.pk}', cost_usd='0.12')
        image = ImageStudy.objects.create(dictionary=self.dictionary, user=self.owner,
            expires_at=expires, status='failed', cost_usd='0.4', usage={'lemma_picture': {
                'planning_started': True, 'planning_cost': '0.03', 'image_started': True, 'image_cost': '0.4'}})
        AIUsageCharge.objects.create(user=self.owner, request_type=f'image:{image.pk}', cost_usd='0.4')
        AudioStudy.objects.create(dictionary=self.dictionary, user=self.owner, expires_at=expires,
            source_text_version=1, source_text_id=1, status='failed')
        cost = stats.recorded_spend(self.dictionary)
        self.assertEqual(cost['amount'], Decimal('0.55'))
        self.assertEqual(cost['missing'], 1)

    def test_overhead_staff_permissions_revision_history_and_private_file(self):
        target = reverse('community_dictionary:resource-overheads')
        self.assertEqual(self.client.get(target).status_code, 404)
        self.owner.is_staff = True; self.owner.save()
        self.assertEqual(self.client.get(target).status_code, 200)
        result = self.client.post(target, {'revision': 0, 'month': '2026-12', **self.row()})
        self.assertEqual(result.status_code, 302)
        data = overheads.load()
        self.assertEqual(data['revision'], 1)
        self.assertEqual(overheads.pool(data['months']['2026-12']), Decimal('150'))
        self.assertEqual(len(data['history']), 1)
        self.assertEqual(overheads.path().stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.client.post(target, {'revision': 0, 'month': '2026-12', **self.row()}).status_code, 400)
        self.assertEqual(overheads.load()['revision'], 1)

    def test_bad_inputs_and_corrupt_schedule_are_not_overwritten(self):
        for bad in ('NaN', 'Infinity', '-1'):
            with self.assertRaises(overheads.Unavailable):
                overheads.save_month('2026-12', {**self.row(), 'aws_aud': bad}, revision=0, actor=1)
        target = overheads.path(); target.parent.mkdir(parents=True)
        target.write_text('{broken')
        with self.assertRaises(overheads.Unavailable):
            overheads.save_month('2026-12', self.row(), revision=0, actor=1)
        self.assertEqual(target.read_text(), '{broken')
        self.assertTrue(stats.information(self.dictionary)['overhead_unavailable'])

    def test_export_restore_preserves_optin_legacy_defaults_private(self):
        self.dictionary.statistics_public = True; self.dictionary.save()
        response = self.client.get(self.url('export'))
        with ZipFile(BytesIO(b''.join(response.streaming_content))) as archive:
            rows = json.loads(archive.read('records.json'))
        row = next(r for r in rows if r['model'] == 'community_dictionary.dictionary')
        self.assertTrue(row['fields']['statistics_public'])
        restored = list(serializers.deserialize('json', json.dumps([row])))[0].object
        self.assertTrue(restored.statistics_public)
        del row['fields']['statistics_public']
        legacy = list(serializers.deserialize('json', json.dumps([row])))[0].object
        self.assertFalse(legacy.statistics_public)


