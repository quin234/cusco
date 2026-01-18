from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.utils import timezone
from django.utils.safestring import mark_safe
import json
from education.middleware import college_required
from .models import TimeAppTimeConfig, TimeAppClassroom, TimeAppTimetable


@login_required
@college_required
def dashboard(request):
    """
    Frontend-only timetable dashboard.
    No backend logic - just renders the UI.
    """
    college = request.user.college
    
    # Get time config for initial grid setup
    time_config, _ = TimeAppTimeConfig.objects.get_or_create(college=college)
    days = time_config.days if time_config.days else ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    
    # Generate default time slots if not set
    time_slots = time_config.time_slots if time_config.time_slots else []
    if not time_slots:
        for hour in range(8, 18):
            time_slots.append({
                'start_time': f"{hour:02d}:00",
                'end_time': f"{hour+1:02d}:00",
                'interval': 60
            })
    
    # Get classrooms for rows
    classrooms = TimeAppClassroom.objects.filter(college=college).order_by('name')
    
    # Get current academic year and semester
    current_academic_year = college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
    current_semester = college.current_semester or 1
    
    # Get available academic year choices dynamically
    # Only show past years if data exists in database
    # Don't allow future years beyond next academic year
    now = timezone.now()
    current_year = now.year
    next_year = current_year + 1
    
    # Get years from existing timetables
    existing_years = set(TimeAppTimetable.objects.filter(
        college=college
    ).values_list('academic_year', flat=True).distinct())
    
    # Build year choices: all past years (if data exists), current year, and only one future year
    academic_year_choices = []
    
    # Current and next year strings
    current_year_str = f"{current_year}/{current_year + 1}"
    next_year_str = f"{next_year}/{next_year + 1}"
    
    # First, add all past years (if they have timetable data)
    past_years = []
    for year_str in sorted(existing_years, reverse=True):
        if year_str not in [current_year_str, next_year_str]:
            # Parse year to check if it's in the past
            try:
                year_parts = year_str.split('/')
                if len(year_parts) == 2:
                    start_year = int(year_parts[0])
                    if start_year < current_year:
                        past_years.append((year_str, year_str))
            except (ValueError, IndexError):
                pass
    
    # Add past years first (sorted descending)
    academic_year_choices.extend(sorted(past_years, key=lambda x: x[0], reverse=True))
    
    # Always include current year
    academic_year_choices.append((current_year_str, current_year_str))
    
    # Include next year (only one future year)
    academic_year_choices.append((next_year_str, next_year_str))
    
    # Get available semester choices
    semesters_per_year = college.semesters_per_year or 2
    semester_choices = [(i, f'Semester {i}') for i in range(1, semesters_per_year + 1)]
    
    context = {
        'api_courses_url': reverse('time:api_courses'),
        'api_units_url': reverse('time:api_units'),
        'api_teachers_url': reverse('time:api_teachers'),
        'api_times_url': reverse('time:api_times'),
        'api_classrooms_url': reverse('time:api_classrooms'),
        'api_timetable_units_url': reverse('time:api_timetable_units'),
        'api_unit_classrooms_url': reverse('time:api_unit_classrooms'),
        'api_unit_times_per_week_url': reverse('time:api_unit_times_per_week'),
        'api_generate_url': reverse('time:api_generate_timetable'),
        'api_get_timetable_url': reverse('time:api_get_timetable'),
        'api_excluded_units_url': reverse('time:api_excluded_units'),
        'api_manual_assign_url': reverse('time:api_manual_assignment'),
        'api_auto_assign_url': reverse('time:api_auto_assign_units'),
        'api_clear_unit_assignments_url': reverse('time:api_clear_unit_assignments'),
        'api_lecturer_assignments_url': reverse('time:api_lecturer_assignments_summary'),
        'api_publish_url': reverse('time:api_publish_timetable'),
        'api_required_url': reverse('time:api_required_students'),
        'api_timetable_units_validation_url': reverse('time:api_timetable_units_validation'),
        'initial_days': mark_safe(json.dumps(days)),
        'initial_time_slots': mark_safe(json.dumps(time_slots)),
        'initial_classrooms': mark_safe(json.dumps([{'id': c.id, 'name': c.name, 'short_name': c.short_name} for c in classrooms])),
        'current_academic_year': current_academic_year,
        'current_semester': current_semester,
        'academic_year_choices': mark_safe(json.dumps(academic_year_choices)),
        'semester_choices': mark_safe(json.dumps(semester_choices)),
        'college_slug': getattr(college, 'slug', '') or '',
        'user': request.user,  # Pass user for role checking
    }
    return render(request, 'timeapp/dashboard.html', context)
