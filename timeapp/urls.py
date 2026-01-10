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
    path('api/generate/', api_views.api_generate_timetable, name='api_generate_timetable'),
    path('api/timetable/', api_views.api_get_timetable, name='api_get_timetable'),
    path('api/timetable/delete/', api_views.api_delete_timetable, name='api_delete_timetable'),
    path('api/publish/', api_views.api_publish_timetable, name='api_publish_timetable'),
    path('api/required/', api_views.api_required_students, name='api_required_students'),
]
