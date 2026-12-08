"""Exercise the real additive migration and old-code writes after expansion."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class SimplePresentationMigrationTests(TransactionTestCase):
    def test_defaults_content_preservation_old_code_insert_and_idempotent_plan(self):
        executor = MigrationExecutor(connection)
        old_target = [('community_dictionary', '0031_reading_sequences')]
        executor.migrate(old_target)
        try:
            old_apps = executor.loader.project_state(old_target).apps
            User = old_apps.get_model('auth', 'User')
            user = User.objects.create(username='presentation-migration-fixture')
            OldDictionary = old_apps.get_model('community_dictionary', 'Dictionary')
            before = OldDictionary.objects.create(owner_id=user.pk, name='Existing private dictionary', language='Swedish')
            Entry = old_apps.get_model('community_dictionary', 'Entry')
            entry = Entry.objects.create(dictionary_id=before.pk, created_by_id=user.pk, word='A complete title')
            executor = MigrationExecutor(connection)
            target = [('community_dictionary', '0032_dictionary_presentation')]
            executor.migrate(target)
            new_apps = executor.loader.project_state(target).apps
            Dictionary = new_apps.get_model('community_dictionary', 'Dictionary')
            current = Dictionary.objects.get(pk=before.pk)
            self.assertEqual(current.presentation_mode, 'full')
            self.assertFalse(current.public_browsing_enabled or current.discoverable)
            self.assertEqual(new_apps.get_model('community_dictionary', 'Entry').objects.get(pk=entry.pk).word, entry.word)
            # The previous application can create dictionaries during schema-first
            # preparation or after a code rollback. Python defaults alone fail here.
            old_insert = OldDictionary.objects.create(owner_id=user.pk, name='Created by previous code', language='Swedish')
            self.assertEqual(Dictionary.objects.get(pk=old_insert.pk).presentation_mode, 'full')
            self.assertEqual(MigrationExecutor(connection).migration_plan(target), [])
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
