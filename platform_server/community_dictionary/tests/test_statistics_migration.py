"""Real schema expansion, preservation and writes through the previous model."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class StatisticsMigrationTests(TransactionTestCase):
    def test_private_default_preserves_content_and_previous_code_can_insert(self):
        previous = [('community_dictionary', '0032_dictionary_presentation')]
        target = [('community_dictionary', '0033_dictionary_statistics_public')]
        executor = MigrationExecutor(connection)
        executor.migrate(previous)
        try:
            old = executor.loader.project_state(previous).apps
            User = old.get_model('auth', 'User')
            user = User.objects.create(username='statistics-migration-fixture')
            OldDictionary = old.get_model('community_dictionary', 'Dictionary')
            dictionary = OldDictionary.objects.create(owner_id=user.pk, name='Private existing resource',
                language='Swedish', presentation_mode='simple', capture_daily_limit=100)
            Entry = old.get_model('community_dictionary', 'Entry')
            entry = Entry.objects.create(dictionary_id=dictionary.pk, created_by_id=user.pk, word='A whole film title')
            before = OldDictionary.objects.values().get(pk=dictionary.pk)
            executor = MigrationExecutor(connection)
            executor.migrate(target)
            apps = executor.loader.project_state(target).apps
            Dictionary = apps.get_model('community_dictionary', 'Dictionary')
            after = Dictionary.objects.values().get(pk=dictionary.pk)
            self.assertFalse(after.pop('statistics_public'))
            self.assertEqual(after, before)
            self.assertEqual(apps.get_model('community_dictionary', 'Entry').objects.get(pk=entry.pk).word,
                'A whole film title')
            inserted = OldDictionary.objects.create(owner_id=user.pk, name='Written by the previous release', language='Swedish')
            self.assertFalse(Dictionary.objects.get(pk=inserted.pk).statistics_public)
            self.assertEqual(MigrationExecutor(connection).migration_plan(target), [])
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
