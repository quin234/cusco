#!/usr/bin/env python
"""
Script to populate year and semester for CollegeUnit objects
based on their first occurrence in CollegeCourseUnit.

This script is idempotent and can be run multiple times safely.
"""

import os
import sys
import django

# Setup Django environment
if __name__ == "__main__":
    # Add the project directory to the Python path
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, BASE_DIR)
    
    # Set the Django settings module
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'smartcampus.settings')
    
    # Setup Django
    django.setup()

from education.models import CollegeUnit, CollegeCourseUnit
from django.db import transaction


def populate_year_semester():
    """
    Populate year and semester for all CollegeUnit objects
    based on their first occurrence in CollegeCourseUnit.
    """
    # Get all units
    all_units = CollegeUnit.objects.all().select_related('college')
    total_units = all_units.count()
    
    print(f"\n{'='*60}")
    print(f"Starting year/semester population for {total_units} units")
    print(f"{'='*60}\n")
    
    processed_count = 0
    updated_count = 0
    skipped_count = 0
    already_set_count = 0
    no_course_unit_count = 0
    
    # Track processed units to avoid duplicates
    processed_unit_ids = set()
    
    with transaction.atomic():
        for unit in all_units:
            processed_count += 1
            
            # Skip if we've already processed this unit (idempotency)
            if unit.id in processed_unit_ids:
                skipped_count += 1
                print(f"[SKIP] Unit {unit.code} ({unit.name}) - Already processed (duplicate)")
                continue
            
            # Find first occurrence in CollegeCourseUnit
            course_unit = CollegeCourseUnit.objects.filter(
                unit=unit
            ).order_by('id').first()  # Get first occurrence by ID
            
            if not course_unit:
                no_course_unit_count += 1
                print(f"[SKIP] Unit {unit.code} ({unit.name}) - No course assignment found")
                processed_unit_ids.add(unit.id)  # Mark as processed to avoid checking again
                continue
            
            # Get year and semester from course_unit
            year = course_unit.year_of_study
            semester = course_unit.semester
            
            # Check if unit already has the correct year/semester (idempotency check)
            if unit.year == year and unit.semester == semester:
                already_set_count += 1
                processed_unit_ids.add(unit.id)
                print(f"[SKIP] Unit {unit.code} ({unit.name}) - Year/Semester already correct: Year={unit.year}, Semester={unit.semester}")
                continue
            
            # Update the unit only if values are different
            old_year = unit.year
            old_semester = unit.semester
            unit.year = year
            unit.semester = semester
            
            # Save the unit (this will trigger validation)
            try:
                unit.save()
                updated_count += 1
                processed_unit_ids.add(unit.id)
                print(f"[UPDATED] Unit {unit.code} ({unit.name}) - Year: {old_year}→{year}, Semester: {old_semester}→{semester} (from course: {course_unit.course.code})")
            except Exception as e:
                print(f"[ERROR] Unit {unit.code} ({unit.name}) - Failed to save: {str(e)}")
                continue
            
            # Progress indicator
            if processed_count % 50 == 0:
                print(f"\nProgress: {processed_count}/{total_units} units processed...\n")
    
    # Print summary
    print(f"\n{'='*60}")
    print(f"SUMMARY")
    print(f"{'='*60}")
    print(f"Total units processed: {processed_count}")
    print(f"Units updated: {updated_count}")
    print(f"Units skipped (already set): {already_set_count}")
    print(f"Units skipped (duplicates): {skipped_count}")
    print(f"Units skipped (no course assignment): {no_course_unit_count}")
    print(f"{'='*60}\n")
    
    return {
        'processed': processed_count,
        'updated': updated_count,
        'already_set': already_set_count,
        'duplicates': skipped_count,
        'no_course_unit': no_course_unit_count
    }


if __name__ == "__main__":
    try:
        results = populate_year_semester()
        print(f"\n✓ Script completed successfully!")
        sys.exit(0)
    except KeyboardInterrupt:
        print(f"\n\n✗ Script interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n\n✗ Error: {str(e)}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
