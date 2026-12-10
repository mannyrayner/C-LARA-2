from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community_dictionary", "0032_dictionary_presentation")]

    operations = [
        migrations.AddField(
            model_name="dictionary",
            name="statistics_public",
            field=models.BooleanField(default=False, db_default=False),
        ),
    ]
