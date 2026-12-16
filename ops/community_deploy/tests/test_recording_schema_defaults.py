"""An older Project model must remain writable after schema expansion."""
from pathlib import Path
import importlib.util
import os
import subprocess
import sys
import textwrap
import unittest


@unittest.skipUnless(importlib.util.find_spec('django'), 'Django is required')
class RecordingSchemaCompatibilityTests(unittest.TestCase):
    def test_old_project_model_inserts_with_new_parallel_fields(self):
        root = Path(__file__).resolve().parents[3]
        code = textwrap.dedent('''
            import json,sys
            sys.path.insert(0,sys.argv[1]+'/platform_server')
            from django.conf import settings
            settings.configure(SECRET_KEY='isolated-schema-regression',USE_TZ=True,
                INSTALLED_APPS=['django.contrib.auth','django.contrib.contenttypes','projects'],
                DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'}},
                DEFAULT_AUTO_FIELD='django.db.models.BigAutoField')
            import django
            django.setup()
            from django.db import connection
            from django.db.migrations.executor import MigrationExecutor
            executor=MigrationExecutor(connection)
            previous=('projects','0044_passwordresetlimit')
            targets=[t for t in executor.loader.graph.leaf_nodes() if t[0]!='projects']+[previous]
            executor.migrate(targets)
            old_apps=executor.loader.project_state(targets).apps
            User=old_apps.get_model('auth','User')
            Project=old_apps.get_model('projects','Project')
            user=User.objects.create(username='schema-regression-only')
            first=Project.objects.create(owner_id=user.pk,title='existing synthetic project')
            executor=MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            # This is deliberately the historical model, which omits the new
            # columns from INSERT. Python defaults in the new model cannot help.
            second=Project.objects.create(owner_id=user.pk,title='old model after expansion')
            with connection.cursor() as cursor:
                cursor.execute('SELECT id,parallel_readings,parallel_readings_history,recorded_import_id '
                               'FROM projects_project ORDER BY id')
                rows=cursor.fetchall()
            assert len(rows)==2 and {r[0] for r in rows}=={first.pk,second.pk},rows
            assert all(json.loads(r[1])=={} and json.loads(r[2])==[] and r[3] is None for r in rows),rows
            print('Historical Project insertion and existing-row defaults verified')
        ''')
        environment=dict(os.environ)
        environment.pop('DJANGO_SETTINGS_MODULE',None)
        result=subprocess.run([sys.executable,'-c',code,str(root)],env=environment,
            capture_output=True,text=True,timeout=90)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=='__main__':
    unittest.main()
