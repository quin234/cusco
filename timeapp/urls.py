from django.urls import path
from . import views, api_views

app_name = 'time'

urlpatterns = [
    path('dashboard/', views.dashboard, name='dashboard'),
    path('api/courses/', api_views.api_courses, name='api_courses'),
    path('api/units/', api_views.api_units, name='api_units'),
    path('api/teachers/', api_views.api_teachers, name='api_teachers'),
    path('api/times/', api_views.api_times, name='api_times'),
    path('api/classrooms/', api_views.api_classrooms, name='api_classrooms'),
    path('api/timetable-units/', api_views.api_timetable_units, name='api_timetable_units'),
    path('api/unit-classrooms/', api_views.api_unit_classrooms, name='api_unit_classrooms'),
    path('api/unit-times-per-week/', api_views.api_unit_times_per_week, name='api_unit_times_per_week'),
    path('api/generate/', api_views.api_generate_timetable, name='api_generate_timetable'),
    path('api/timetable/', api_views.api_get_timetable, name='api_get_timetable'),
    path('api/excluded-units/', api_views.api_excluded_units, name='api_excluded_units'),
    path('api/manual-assign/', api_views.api_manual_assignment, name='api_manual_assignment'),
    path('api/auto-assign-units/', api_views.api_auto_assign_units, name='api_auto_assign_units'),
    path('api/clear-unit-assignments/', api_views.api_clear_unit_assignments, name='api_clear_unit_assignments'),
    path('api/lecturer-assignments/', api_views.api_lecturer_assignments_summary, name='api_lecturer_assignments_summary'),
    path('api/timetable/delete/', api_views.api_delete_timetable, name='api_delete_timetable'),
    path('api/publish/', api_views.api_publish_timetable, name='api_publish_timetable'),
    path('api/required/', api_views.api_required_students, name='api_required_students'),
    path('api/timetable-units-validation/', api_views.api_timetable_units_validation, name='api_timetable_units_validation'),
]
