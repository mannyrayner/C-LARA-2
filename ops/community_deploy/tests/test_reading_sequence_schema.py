import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module

helper = load('runner', ROOT / 'runner.py')
prepare = load('reading_sequence_schema', ROOT / 'prepare_reading_sequence_schema.py')
OLD, NEW = 'a'*40, 'b'*40


class FakeController:
    target = 'laptop'
    def __init__(self, path, failure=None, recover=True, paths=None):
        self.state = self.activity = Path(path)
        self.report = {}; self.current = OLD; self.calls = []
        self.failure, self.recover = failure, recover
        self.paths = paths if paths is not None else [prepare.MIGRATION, prepare.SCHEMA_SCRIPT]
    def clean(self): pass
    def head(self): return self.current
    def git(self, *args):
        self.calls.append(args)
        if args[0] == 'remote': return SimpleNamespace(stdout=helper.SOURCE)
        if args[0] == 'diff': return SimpleNamespace(stdout='\n'.join(self.paths))
        if args[0] == 'merge': self.current = NEW
        if args[0] == 'reset': self.current = OLD
        return SimpleNamespace(stdout='')
    def preflight(self): pass
    def port_open(self): return True
    def ready(self, sha):
        if sha == OLD and not self.recover and ('stop',) in self.calls: raise RuntimeError('recovery failed')
    def drain(self): pass
    def stop_server(self): self.calls.append(('stop',))
    def start_server(self): self.calls.append(('start',))
    def manage(self, *args, **kwargs):
        self.calls.append(args)
        if args[0] == self.failure: raise helper.Stop('deliberate failure')


class PreparationTests(unittest.TestCase):
    def run_case(self, **kwargs):
        with tempfile.TemporaryDirectory() as path:
            c = FakeController(path, **kwargs)
            result = prepare.prepare(c, helper, NEW, OLD, Path(path)/'receipt.json')
            return c, result, (Path(path)/'maintenance').exists()
    def test_only_reviewed_schema_prepared_then_service_started(self):
        c, r, gate = self.run_case()
        self.assertEqual(r['status'], 'prepared'); self.assertFalse(gate)
        shell = next(x for x in c.calls if x[0]=='shell')[-1]
        self.assertIn('quick_check', shell)
        self.assertIn('Other migrations are pending', shell)
        self.assertIn('Only the reviewed reading-sequence schema', shell)
        compile(shell, 'migration-command', 'exec')
    def test_unrelated_migrations_dependencies_and_workflows_refused_before_stop(self):
        for path in ['platform_server/projects/migrations/0099_bad.py', 'requirements.txt', '.github/workflows/ci.yml']:
            c, r, gate = self.run_case(paths=[path])
            self.assertEqual(r['status'], 'refused'); self.assertNotIn(('stop',), c.calls); self.assertFalse(gate)
    def test_migration_failure_restores_code_without_reversing_schema(self):
        c, r, gate = self.run_case(failure='shell')
        self.assertEqual(r['status'], 'recovered_previous_release'); self.assertEqual(c.current, OLD)
        self.assertFalse(gate)
        self.assertIn(('reset', '--keep', OLD), c.calls)
    def test_uncertain_recovery_retains_maintenance(self):
        c, r, gate = self.run_case(failure='shell', recover=False)
        self.assertEqual(r['status'], 'recovery_required'); self.assertTrue(gate)


class MigrationBoundaryTests(unittest.TestCase):
    def test_pinned_migration_hash_matches_normalized_source(self):
        import hashlib
        path = ROOT.parents[1] / prepare.MIGRATION
        self.assertEqual(hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest(), prepare.MIGRATION_SHA256)


@unittest.skipUnless(importlib.util.find_spec('django'), 'Requires the application dependencies.')
class SQLiteMigrationTests(unittest.TestCase):
    def test_real_preparation_preserves_content_and_verified_old_schema_backup(self):
        # Only this disposable database is rolled back to create the pre-release
        # fixture. The production helper never reverses a migration.
        with tempfile.TemporaryDirectory() as directory:
            script = '''
import sqlite3
from pathlib import Path
import django
from django.conf import settings
settings.DATABASES['default'] = {'ENGINE': 'django.db.backends.sqlite3', 'NAME': DATABASE}
django.setup()
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
call_command('migrate', verbosity=0, interactive=False)
call_command('migrate', 'community_dictionary', '0030_lemma_images', verbosity=0, interactive=False)
apps = MigrationExecutor(connection).loader.project_state([('community_dictionary', '0030_lemma_images')]).apps
user = apps.get_model('auth', 'User').objects.create(username='schema-fixture')
dictionary = apps.get_model('community_dictionary', 'Dictionary').objects.create(
    owner_id=user.pk, name='Existing Dante', language='Italian')
entry = apps.get_model('community_dictionary', 'Entry').objects.create(
    dictionary_id=dictionary.pk, created_by_id=user.pk, entry_type='sentence',
    word='Nel mezzo del cammin di nostra vita', meaning='Existing explanation')
exec(COMMAND)
from community_dictionary.models import Dictionary, Entry
assert Dictionary.objects.get(pk=dictionary.pk).reading_revision == 0
saved = Entry.objects.get(pk=entry.pk)
assert (saved.word, saved.meaning) == (entry.word, entry.meaning)
assert 'community_dictionary_readingsequence' in connection.introspection.table_names()
assert 'community_dictionary_readingsequenceitem' in connection.introspection.table_names()
backups = list(Path(BACKUPS).glob('*.sqlite3'))
assert len(backups) == 1
with sqlite3.connect(str(backups[0])) as backup:
    assert backup.execute('PRAGMA quick_check').fetchall() == [('ok',)]
    assert backup.execute('SELECT word, meaning FROM community_dictionary_entry').fetchall() == [(entry.word, entry.meaning)]
    assert not backup.execute("SELECT name FROM sqlite_master WHERE name='community_dictionary_readingsequence'").fetchall()
'''
            backup_dir = Path(directory) / 'backups'
            values = {'DATABASE': str(Path(directory) / 'fixture.sqlite3'),
                      'BACKUPS': str(backup_dir), 'COMMAND': prepare.migration_code(backup_dir, 'sqlite')}
            source = '\n'.join(f'{name} = {value!r}' for name, value in values.items()) + '\n' + script
            env = dict(os.environ, DJANGO_SETTINGS_MODULE='platform_server.settings')
            # A developer's PostgreSQL configuration must not select their database.
            env.pop('POSTGRES_HOST', None)
            env.pop('DJANGO_DB_ENGINE', None)
            result = subprocess.run([sys.executable, '-c', source], cwd=ROOT.parents[1] / 'platform_server',
                                    env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__': unittest.main()
