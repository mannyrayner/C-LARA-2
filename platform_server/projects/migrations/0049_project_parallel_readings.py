from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('projects', '0048_selected_recording')]
    operations = [migrations.AddField(model_name='project', name='parallel_readings',
                                    field=models.JSONField(blank=True, default=dict)),
                  migrations.AddField(model_name='project', name='parallel_readings_history',
                                      field=models.JSONField(blank=True, default=list))]
