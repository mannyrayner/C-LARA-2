import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('community_dictionary', '0033_dictionary_statistics_public'),
    ]

    operations = [
        migrations.CreateModel(
            name='PracticeFund',
            fields=[
                ('id', models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ('mode', models.CharField(default='paid', max_length=12)),
                ('revision', models.PositiveIntegerField(default=0)),
                ('committed', models.PositiveIntegerField(default=0)),
            ],
            options={
                'constraints': [models.CheckConstraint(check=models.Q(('committed__lte', 100000000), ('id', 1)), name='cd_single_practice_fund')],
            },
        ),
        migrations.CreateModel(
            name='PracticeReservation',
            fields=[
                ('key', models.CharField(max_length=100, primary_key=True, serialize=False)),
                ('participant', models.CharField(max_length=64)),
                ('stage', models.CharField(max_length=20)),
                ('reserved', models.PositiveIntegerField()),
                ('settled', models.PositiveIntegerField(null=True)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('fund', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='community_dictionary.practicefund')),
            ],
        ),
    ]
