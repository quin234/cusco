from django.db import migrations, models
import django.utils.timezone
import django.core.validators


class Migration(migrations.Migration):
    dependencies = [
        ('education', '0033_student_students_college_3c90fc_idx_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='college',
            name='lecturer_signin_enabled',
            field=models.BooleanField(default=False, help_text='Enable/disable lecturer daily sign-in'),
        ),
        migrations.AddField(
            model_name='college',
            name='lecturer_signin_lat',
            field=models.DecimalField(blank=True, decimal_places=6, help_text='Latitude for lecturer sign-in perimeter', max_digits=9, null=True),
        ),
        migrations.AddField(
            model_name='college',
            name='lecturer_signin_lng',
            field=models.DecimalField(blank=True, decimal_places=6, help_text='Longitude for lecturer sign-in perimeter', max_digits=9, null=True),
        ),
        migrations.AddField(
            model_name='college',
            name='lecturer_signin_radius_m',
            field=models.IntegerField(blank=True, help_text='Allowed radius in meters for lecturer sign-in', null=True, validators=[django.core.validators.MinValueValidator(1)]),
        ),
        migrations.CreateModel(
            name='LecturerSignIn',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sign_in_date', models.DateField(default=django.utils.timezone.localdate)),
                ('signed_in_at', models.DateTimeField(auto_now_add=True)),
                ('latitude', models.DecimalField(decimal_places=6, max_digits=9)),
                ('longitude', models.DecimalField(decimal_places=6, max_digits=9)),
                ('accuracy_m', models.IntegerField(blank=True, null=True)),
                ('distance_m', models.DecimalField(decimal_places=2, max_digits=10)),
                ('status', models.CharField(choices=[('inside', 'Inside Perimeter'), ('outside', 'Outside Perimeter')], max_length=20)),
                ('college', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='lecturer_signins', to='education.college')),
                ('lecturer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='lecturer_signins', to='education.customuser')),
            ],
            options={
                'db_table': 'lecturer_signins',
                'ordering': ['-signed_in_at'],
            },
        ),
        migrations.AlterUniqueTogether(
            name='lecturersignin',
            unique_together={('lecturer', 'sign_in_date')},
        ),
        migrations.AddIndex(
            model_name='lecturersignin',
            index=models.Index(fields=['college', 'sign_in_date'], name='educatio_college_0a3c4f_idx'),
        ),
        migrations.AddIndex(
            model_name='lecturersignin',
            index=models.Index(fields=['lecturer', 'sign_in_date'], name='educatio_lecturer_9c6ed5_idx'),
        ),
    ]
