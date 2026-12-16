from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('projects', '0049_project_parallel_readings')]

    operations = [
        migrations.AlterField(
            model_name='project',
            name='parallel_readings',
            field=models.JSONField(blank=True, db_default={}, default=dict),
        ),
        migrations.AlterField(
            model_name='project',
            name='parallel_readings_history',
            field=models.JSONField(blank=True, db_default=[], default=list),
        ),
    ]
