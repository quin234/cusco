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
]
