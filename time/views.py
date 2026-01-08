from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from education.middleware import college_required


@login_required
@college_required
def dashboard(request):
    """
    Frontend-only timetable dashboard.
    No backend logic - just renders the UI.
    """
    return render(request, 'time/dashboard.html')
