"""
Django management command to delete all records from student_semester_signins table.
"""

from django.core.management.base import BaseCommand
from django.db import transaction, connection
from education.models import StudentSemesterSignIn


class Command(BaseCommand):
    help = 'Delete all records from student_semester_signins table'

    def add_arguments(self, parser):
        parser.add_argument(
            '--confirm',
            action='store_true',
            help='Confirm deletion (required to actually delete)',
        )

    def handle(self, *args, **options):
        if not options['confirm']:
            count = StudentSemesterSignIn.objects.count()
            self.stdout.write(
                self.style.WARNING(
                    f'Found {count} records in student_semester_signins table.'
                )
            )
            self.stdout.write(
                self.style.WARNING(
                    'To delete all records, run with --confirm flag:'
                )
            )
            self.stdout.write(
                self.style.WARNING(
                    '  python manage.py delete_all_signins --confirm'
                )
            )
            return

        count = StudentSemesterSignIn.objects.count()
        self.stdout.write(f'Found {count} records in student_semester_signins table.')
        
        if count == 0:
            self.stdout.write(self.style.SUCCESS('No records to delete.'))
            return
        
        # Use raw SQL to avoid ORM locking issues
        self.stdout.write('Deleting all records using raw SQL...')
        
        try:
            with connection.cursor() as cursor:
                # Use raw SQL DELETE which can be faster and avoid some locking issues
                cursor.execute("DELETE FROM student_semester_signins")
                deleted_count = cursor.rowcount
            
            self.stdout.write(
                self.style.SUCCESS(
                    f'Successfully deleted {deleted_count} record(s) from student_semester_signins table.'
                )
            )
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(
                    f'Error deleting records: {str(e)}'
                )
            )
            self.stdout.write(
                self.style.WARNING(
                    'If you encounter lock timeout errors, try:'
                )
            )
            self.stdout.write(
                self.style.WARNING(
                    '  1. Stop any running Django processes'
                )
            )
            self.stdout.write(
                self.style.WARNING(
                    '  2. Check for active database connections'
                )
            )
            self.stdout.write(
                self.style.WARNING(
                    '  3. Try again after a few seconds'
                )
            )
            raise