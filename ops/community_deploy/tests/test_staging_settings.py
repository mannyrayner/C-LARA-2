"""Exercise staging launchers through Django's real management argument parser."""
import ast
import configparser
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / 'ops/community_deploy/staging_runtime'
DJANGO = importlib.util.find_spec('django') is not None
if os.environ.get('CLARA_REQUIRE_DJANGO_SETTINGS_TEST') == '1' and not DJANGO:
    raise RuntimeError('The staging settings regression requires Django in this CI job.')


@unittest.skipUnless(DJANGO, 'Run with application dependencies to exercise Django itself.')
class StagingSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        project = self.root / 'platform_server'
        commands = self.root / 'fixture_app/management/commands'
        commands.mkdir(parents=True)
        project.mkdir()
        for path in (project, commands, commands.parent, commands.parent.parent):
            (path / '__init__.py').write_text('')
        settings = "SECRET_KEY='fixture-only'\nINSTALLED_APPS=['fixture_app']\nMEDIA_ROOT='default-media'\n"
        (project / 'settings.py').write_text(settings)
        (project / 'staging_settings.py').write_text(settings.replace('default-media', 'staging-media'))
        shutil.copyfile(ROOT / 'platform_server/manage.py', self.root / 'manage.py')
        source = '''import json
from django.conf import settings
from django.core.management.base import BaseCommand
class Command(BaseCommand):
    requires_system_checks = []
    def add_arguments(self, parser):
        parser.add_argument('--noinput', action='store_true')
        parser.add_argument('--check', action='store_true')
        parser.add_argument('--dry-run', action='store_true')
        for name in ('activity-dir', 'backend', 'secret-file', 'output'):
            parser.add_argument('--'+name)
    def handle(self, *args, **options):
        self.stdout.write(json.dumps({'media_root': settings.MEDIA_ROOT}))
'''
        for name in ('check', 'makemigrations', 'collectstatic', 'community_deployment_check',
                     'process_project_understanding_queue', 'migrate', 'community_staging_seed'):
            (commands / (name + '.py')).write_text(source)
        self.env = dict(os.environ, DJANGO_SETTINGS_MODULE='platform_server.staging_settings',
                        PYTHONPATH=str(self.root))

    def manage(self, arguments):
        return subprocess.run([sys.executable, 'manage.py', *arguments], cwd=self.root,
                              env=self.env, capture_output=True, text=True, timeout=20)

    def assert_staging(self, reply):
        self.assertEqual(reply.returncode, 0, reply.stderr)
        self.assertEqual(json.loads(reply.stdout), {'media_root': 'staging-media'})

    def test_environment_alone_does_not_override_manage_default(self):
        reply = self.manage(['process_project_understanding_queue'])
        self.assertEqual(reply.returncode, 0, reply.stderr)
        self.assertEqual(json.loads(reply.stdout), {'media_root': 'default-media'})

    def test_worker_unit_selects_staging_after_manage_forces_default(self):
        unit = configparser.ConfigParser(interpolation=None)
        unit.read(RUNTIME / 'understanding-clara-staging.service')
        argv = shlex.split(unit['Service']['ExecStart'])
        self.assertEqual(argv[:2], ['/srv/C-LARA-2-staging/.venv/bin/python', 'manage.py'])
        self.assert_staging(self.manage(argv[2:]))

    @unittest.skipUnless(shutil.which('sh'), 'Shell helper executes on Linux CI.')
    def test_management_helper_selects_staging_for_every_allowed_command(self):
        launcher = self.root / 'fake-systemd-run'
        launcher.write_text('#!' + sys.executable + '\nimport os,sys\n'
                            "i=sys.argv.index('manage.py')\n"
                            "os.execv(sys.executable,[sys.executable,'manage.py',*sys.argv[i+1:]])\n")
        launcher.chmod(0o700)
        helper = self.root / 'manage.sh'
        source = (RUNTIME / 'manage.sh').read_text()
        self.assertEqual(source.count('/usr/bin/systemd-run'), 1)
        helper.write_text(source.replace('/usr/bin/systemd-run', shlex.quote(str(launcher))))
        allowed = [ ['check'], ['makemigrations', '--check', '--dry-run'],
                    ['collectstatic', '--noinput'], ['community_deployment_check', '--activity-dir',
                     '/var/lib/clara-staging-activity', '--backend', 'postgresql'] ]
        for arguments in allowed:
            with self.subTest(arguments=arguments):
                reply = subprocess.run(['sh', str(helper), *arguments], cwd=self.root,
                                       env=self.env, capture_output=True, text=True, timeout=20)
                self.assert_staging(reply)
        for arguments in (['migrate'], ['check', '--settings=platform_server.settings']):
            reply = subprocess.run(['sh', str(helper), *arguments], cwd=self.root,
                                   env=self.env, capture_output=True, text=True, timeout=20)
            self.assertEqual(reply.returncode, 2)
            self.assertEqual(reply.stdout, '')

    def test_actual_bootstrap_management_arguments_select_staging(self):
        tree = ast.parse((ROOT / 'ops/community_deploy/staging_bootstrap_host.py').read_text())
        expressions = [node.args[0] for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'command' and node.args
            and isinstance(node.args[0], ast.BinOp)
            and isinstance(node.args[0].left, ast.Name) and node.args[0].left.id == 'manage']
        self.assertEqual(len(expressions), 3)
        commands = set()
        for expression in expressions:
            arguments = eval(compile(ast.Expression(expression), '<bootstrap argv>', 'eval'),
                             {'manage': [], 'temporary': self.root / 'credentials.json',
                              'fixture': self.root / 'fixture.json'})
            commands.add(arguments[0])
            with self.subTest(command=arguments[0]):
                self.assert_staging(self.manage(arguments))
        self.assertEqual(commands, {'migrate', 'collectstatic', 'community_staging_seed'})


if __name__ == '__main__':
    unittest.main()

