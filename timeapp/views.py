from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.utils.safestring import mark_safe
import json
from education.middleware import college_required
from .models import TimeAppTimeConfig, TimeAppClassroom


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
    
    context = {
        'api_courses_url': reverse('time:api_courses'),
        'api_units_url': reverse('time:api_units'),
        'api_teachers_url': reverse('time:api_teachers'),
        'api_times_url': reverse('time:api_times'),
        'api_classrooms_url': reverse('time:api_classrooms'),
        'api_generate_url': reverse('time:api_generate_timetable'),
        'initial_days': mark_safe(json.dumps(days)),
        'initial_time_slots': mark_safe(json.dumps(time_slots)),
        'initial_classrooms': mark_safe(json.dumps([{'id': c.id, 'name': c.name, 'short_name': c.short_name} for c in classrooms])),
    }
    return render(request, 'timeapp/dashboard.html', context)
