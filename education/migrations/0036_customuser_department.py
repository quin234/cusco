from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0015_alter_coursefeestructure_options_and_more'),
        ('education', '0035_rename_educatio_college_0a3c4f_idx_lecturer_si_college_da9b18_idx_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='customuser',
            name='department',
            field=models.ForeignKey(
                blank=True,
                help_text='Department for lecturer accounts',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='lecturers',
                to='accounts.department'
            ),
        ),
    ]
