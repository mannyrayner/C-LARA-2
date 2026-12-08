from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from community_dictionary import reading
from community_dictionary.models import Contribution, Dictionary, Entry, ReadingSequence
from community_dictionary.staging_review_fixture import FixtureChanged, prepare


class ReadingReviewFixtureTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username='staging-owner')
        self.other = get_user_model().objects.create_user(username='other')

    def test_repeatable_private_single_and_multiple_story_fixtures_without_providers(self):
        with patch('projects.views._build_ai_client', side_effect=AssertionError('No provider')):
            first = prepare(self.owner)
            self.assertEqual(first, prepare(self.owner))
        self.assertEqual(Dictionary.objects.count(), 2)
        self.assertEqual(Entry.objects.count(), 6)
        self.assertEqual(Contribution.objects.count(), 6)
        self.assertEqual(ReadingSequence.objects.count(), 3)
        self.client.force_login(self.owner)
        for key, fixture in first['fixtures'].items():
            home = self.client.get(fixture['dictionary_url'])
            self.assertContains(home, 'Start reading')
            if key == 'multiple':
                self.assertContains(home, '<summary>Start reading</summary>')
            else:
                self.assertNotContains(home, '<summary>Start reading</summary>')
            for start in fixture['starts']:
                self.assertContains(self.client.get(start), '1 of 2')
            dictionary = Dictionary.objects.get(name='Staging browser review: ' + key)
            self.assertEqual(len(reading.paths(dictionary)), fixture['story_count'])
            self.assertFalse(dictionary.public_browsing_enabled or dictionary.discoverable
                             or dictionary.photo_ai_enabled or dictionary.tts_enabled
                             or dictionary.image_generation_enabled)
        self.client.force_login(self.other)
        for fixture in first['fixtures'].values():
            self.assertIn(self.client.get(fixture['dictionary_url']).status_code, (403, 404))

    def test_changed_fixture_refuses_without_repair_or_partial_creates(self):
        prepare(self.owner)
        entry = Entry.objects.first()
        entry.word = 'Human correction'
        entry.save(update_fields=['word'])
        with self.assertRaises(FixtureChanged):
            prepare(self.owner)
        entry.refresh_from_db()
        self.assertEqual(entry.word, 'Human correction')
        self.assertEqual(Entry.objects.count(), 6)

    def test_wrong_identity_cannot_create_fixture(self):
        for user in (self.other, get_user_model().objects.create_user(username='staging-admin', is_staff=True)):
            with self.assertRaises(FixtureChanged):
                prepare(user)
        self.assertFalse(Dictionary.objects.exists())

    def test_fixture_endpoint_is_absent_from_production_urls(self):
        with self.assertRaises(NoReverseMatch):
            reverse('staging-review-fixture')
        self.assertEqual(self.client.post('/community-dictionaries/staging-review-fixture/', {'schema': '1'}).status_code, 404)

    @override_settings(ROOT_URLCONF='platform_server.staging_urls')
    def test_endpoint_refuses_nonstaging_before_authentication_or_database_access(self):
        with self.assertNumQueries(0):
            response = self.client.post('/community-dictionaries/staging-review-fixture/', {'schema': '1'})
        self.assertEqual(response.status_code, 404)

    @override_settings(ROOT_URLCONF='platform_server.staging_urls')
    @patch('community_dictionary.staging_review_fixture.isolated_staging', return_value=True)
    def test_endpoint_authentication_fixed_input_csrf_and_private_return(self, _guard):
        url = reverse('staging-review-fixture')
        self.assertEqual(self.client.post(url, {'schema': '1'}).status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {'schema': '1'}).status_code, 403)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {'schema': '1', 'dictionary': '52'}).status_code, 400)
        self.assertEqual(self.client.post(url, {'schema': '1'}).status_code, 200)
        from django.test import Client
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.post(url, {'schema': '1'}).status_code, 403)


class SimpleReviewFixtureTests(TestCase):
    setUp = ReadingReviewFixtureTests.setUp

    def test_fixed_synthetic_media_and_content_are_repeatable_without_generation(self):
        from community_dictionary.simple_staging_fixture import prepare
        from community_dictionary.models import LemmaImage
        first = prepare(self.owner)
        self.assertEqual(first, prepare(self.owner))
        self.assertEqual(Dictionary.objects.count(), 2)
        self.assertEqual(Entry.objects.count(), 6)
        self.assertEqual(Contribution.objects.count(), 24)
        self.assertEqual(LemmaImage.objects.count(), 2)
        self.assertFalse(first['provider_calls'])
        self.client.force_login(self.owner)
        self.assertTemplateUsed(self.client.get(first['fixtures']['simple']['dictionary_url']), 'community_dictionary/simple_collection.html')

    def test_changed_fixture_is_preserved_and_refused(self):
        from community_dictionary.simple_staging_fixture import prepare
        prepare(self.owner)
        entry = Entry.objects.first()
        entry.word = 'Human correction'; entry.save(update_fields=['word'])
        with self.assertRaises(FixtureChanged):
            prepare(self.owner)
        entry.refresh_from_db(); self.assertEqual(entry.word, 'Human correction')
        self.assertEqual(Dictionary.objects.count(), 2)

    def test_wrong_identity_and_production_url_are_denied(self):
        from community_dictionary.simple_staging_fixture import prepare
        with self.assertRaises(FixtureChanged): prepare(self.other)
        self.assertFalse(Dictionary.objects.exists())
        with self.assertRaises(NoReverseMatch): reverse('staging-simple-fixture')
        self.assertEqual(self.client.post('/community-dictionaries/staging-simple-fixture/', {'schema':'1'}).status_code, 404)

    @override_settings(ROOT_URLCONF='platform_server.staging_urls')
    @patch('community_dictionary.staging_review_fixture.isolated_staging', return_value=True)
    def test_fixed_post_owner_and_no_arbitrary_dictionary_parameters(self, _guard):
        url = reverse('staging-simple-fixture')
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {'schema':'1'}).status_code, 403)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {'schema':'1','dictionary':'55'}).status_code, 400)
        self.assertEqual(self.client.post(url, {'schema':'1'}).status_code, 200)
