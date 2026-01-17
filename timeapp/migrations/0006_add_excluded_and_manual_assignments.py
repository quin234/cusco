from django.db import migrations, models
from django.conf import settings
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('timeapp', '0005_add_unit_config_times_per_week'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='TimeAppExcludedUnit',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ('timetable', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='excluded_units', to='timeapp.timeapptimetable')),
                ('unit', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='timeapp_exclusions', to='education.collegeunit')),
            ],
            options={
                'db_table': 'timeapp_excluded_units',
                'verbose_name': 'Time App Excluded Unit',
                'verbose_name_plural': 'Time App Excluded Units',
            },
        ),
        migrations.CreateModel(
            name='TimeAppManualAssignment',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('day', models.CharField(max_length=20)),
                ('time_slot', models.CharField(max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('classroom', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='timeapp.timeappclassroom')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ('timetable', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='manual_assignments', to='timeapp.timeapptimetable')),
                ('unit', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='timeapp_manual_assignments', to='education.collegeunit')),
            ],
            options={
                'db_table': 'timeapp_manual_assignments',
                'verbose_name': 'Time App Manual Assignment',
                'verbose_name_plural': 'Time App Manual Assignments',
            },
        ),
        migrations.AddIndex(
            model_name='timeappexcludedunit',
            index=models.Index(fields=['timetable', 'unit'], name='timeapp_exc_timetab_eb5a23_idx'),
        ),
        migrations.AlterUniqueTogether(
            name='timeappexcludedunit',
            unique_together={('timetable', 'unit')},
        ),
        migrations.AddIndex(
            model_name='timeappmanualassignment',
            index=models.Index(fields=['timetable', 'day', 'time_slot'], name='timeapp_man_timetab_37c6a0_idx'),
        ),
        migrations.AddIndex(
            model_name='timeappmanualassignment',
            index=models.Index(fields=['timetable', 'unit'], name='timeapp_man_timetab_3b0f9f_idx'),
        ),
    ]
