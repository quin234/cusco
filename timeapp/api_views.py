from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Q
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from education.middleware import college_required
from education.models import CollegeCourse, CollegeUnit, CollegeCourseUnit, Student, CustomUser, College, StudentSemesterSignIn
from .models import (
    TimeAppTimeConfig,
    TimeAppClassroom,
    TimeAppTimetable,
    TimeAppUnitClassroom,
    TimeAppUnitConfig,
    TimeAppExcludedUnit,
    TimeAppManualAssignment,
)
import json
from collections import defaultdict


def get_eligible_semesters_for_student(year, semester, semesters_per_year=3):
    """
    Get eligible semesters for a student for timetable generation / display.

    Rules:
    - Always include current semester (Year Y, Semester S)
    - Include at most one previous semester:
      - If S > 1 → include (Year Y, Semester S-1)
      - If S = 1 and Year > 1 → include (Year Y-1, Semester last)

    Returns: List of tuples (year_of_study, semester)
    """
    eligible = []
    
    # Always include current semester
    eligible.append((year, semester))
    
    # OLD LOGIC (COMMENTED - KEPT FOR REFERENCE):
    # # Include immediate previous semester
    # if semester > 1:
    #     # Previous semester in same year
    #     eligible.append((year, semester - 1))

    # NEW LOGIC: Include immediate previous semester
    if semester > 1:
        eligible.append((year, semester - 1))
    elif year > 1:
        # If semester 1, include previous year's last semester
        eligible.append((year - 1, semesters_per_year))
    
    return eligible


def resolve_units_for_student_new_logic(college, student, academic_year):
    """
    NEW LOGIC: Resolve units for a student using the new semester resolution rules.
    Fetches units from Study Section exclusively.
    
    Returns: List of course_unit objects that are eligible for this student.
    """
    eligible_semesters = get_eligible_semesters_for_student(
        student.year_of_study,
        student.current_semester,
        college.semesters_per_year or 3
    )
    
    # Fetch course units for all eligible semesters
    course_units = CollegeCourseUnit.objects.filter(
        college=college,
        course=student.course
    ).select_related('unit', 'course').distinct()
    
    # Filter to only include units from eligible semesters (current + immediate previous only)
    # Never include future semesters beyond student's current semester.
    eligible_units = []
    for course_unit in course_units:
        # Safety check: exclude any future semesters beyond the student's current semester/year
        if (course_unit.year_of_study > student.year_of_study) or (
            course_unit.year_of_study == student.year_of_study and course_unit.semester > student.current_semester
        ):
            continue
        if (course_unit.year_of_study, course_unit.semester) in eligible_semesters:
            eligible_units.append(course_unit)
    
    return eligible_units


@login_required
@college_required
@require_http_methods(["POST"])
def api_auto_assign_units(request):
    """Auto-assign eligible timetable units to teachers by department."""
    if not request.user.is_registrar():
        return JsonResponse({
            'success': False,
            'error': 'Only users with Registrar role can auto-assign units.'
        }, status=403)

    try:
        college = request.user.college
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, TypeError):
            data = {}

        academic_year = data.get('academic_year') or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        semester = data.get('semester') or college.current_semester or 1
        try:
            semester = int(semester)
        except (TypeError, ValueError):
            semester = college.current_semester or 1

        lecturers = CustomUser.objects.filter(
            college=college,
            role='lecturer',
            is_active=True
        ).select_related('department').order_by('id')

        if not lecturers.exists():
            return JsonResponse({
                'success': False,
                'error': 'No available teachers found for assignment.'
            }, status=400)

        teachers_by_department = defaultdict(list)
        for lecturer in lecturers:
            if lecturer.department_id:
                teachers_by_department[lecturer.department_id].append(lecturer)

        if not teachers_by_department:
            return JsonResponse({
                'success': False,
                'error': 'No available teachers with departments found for assignment.'
            }, status=400)

        students_signed_in = StudentSemesterSignIn.objects.filter(
            academic_year=academic_year,
            student__college=college,
            student__status='active'
        ).select_related('student', 'student__course').distinct()

        units_map = {}
        for sign_in in students_signed_in:
            student = sign_in.student
            if not student.course:
                continue
            eligible_course_units = resolve_units_for_student_new_logic(college, student, academic_year)
            for course_unit in eligible_course_units:
                unit = course_unit.unit
                entry = units_map.setdefault(unit.id, {
                    'unit': unit,
                    'courses': set()
                })
                if course_unit.course:
                    entry['courses'].add(course_unit.course)

        if not units_map:
            return JsonResponse({
                'success': False,
                'error': 'No eligible units found for auto-assignment.'
            }, status=400)

        units_to_update = []
        assigned_count = 0
        skipped_existing = 0
        missing_department_units = []
        skipped_no_teacher = []
        department_indices = defaultdict(int)

        for unit_id, entry in sorted(units_map.items(), key=lambda item: item[1]['unit'].code):
            unit = entry['unit']
            if unit.assigned_lecturer_id:
                skipped_existing += 1
                continue

            courses = set(entry['courses'])
            if unit.course_id:
                courses.add(unit.course)

            missing_department = any(course.department_id is None for course in courses)
            department_ids = {course.department_id for course in courses if course.department_id}

            if missing_department or not department_ids:
                missing_department_units.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name
                })
                continue

            department_id = sorted(department_ids)[0]
            available_teachers = teachers_by_department.get(department_id, [])
            if not available_teachers:
                skipped_no_teacher.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name
                })
                continue

            teacher_index = department_indices[department_id] % len(available_teachers)
            assigned_teacher = available_teachers[teacher_index]
            department_indices[department_id] += 1

            unit.assigned_lecturer = assigned_teacher
            units_to_update.append(unit)
            assigned_count += 1

        if units_to_update:
            CollegeUnit.objects.bulk_update(units_to_update, ['assigned_lecturer'])

        from django.core.cache import cache
        cache.delete(f'units:{college.id}:{academic_year}:{semester}')
        cache.delete(f'teachers:{college.id}:{academic_year}:{semester}')

        return JsonResponse({
            'success': True,
            'assigned_units': assigned_count,
            'skipped_existing': skipped_existing,
            'missing_department_units': missing_department_units,
            'skipped_no_teacher': skipped_no_teacher,
            'message': f'Assigned {assigned_count} unit(s) to teachers.'
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["POST"])
def api_clear_unit_assignments(request):
    """Remove all lecturer assignments from units within a college."""
    if not request.user.is_registrar():
        return JsonResponse({
            'success': False,
            'error': 'Only users with Registrar role can remove unit assignments.'
        }, status=403)

    try:
        college = request.user.college
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, TypeError):
            data = {}

        academic_year = data.get('academic_year') or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        semester = data.get('semester') or college.current_semester or 1
        try:
            semester = int(semester)
        except (TypeError, ValueError):
            semester = college.current_semester or 1

        cleared_count = CollegeUnit.objects.filter(
            college=college,
            assigned_lecturer__isnull=False
        ).update(assigned_lecturer=None)

        from django.core.cache import cache
        cache.delete(f'units:{college.id}:{academic_year}:{semester}')
        cache.delete(f'teachers:{college.id}:{academic_year}:{semester}')

        return JsonResponse({
            'success': True,
            'cleared_units': cleared_count,
            'message': f'Cleared assignments for {cleared_count} unit(s).'
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET"])
def api_lecturer_assignments_summary(request):
    """Return lecturers with department and assigned unit counts."""
    try:
        college = request.user.college
        lecturers = CustomUser.objects.filter(
            college=college,
            role='lecturer',
            is_active=True
        ).select_related('department').annotate(
            units_count=Count(
                'assigned_units',
                filter=Q(assigned_units__college=college),
                distinct=True
            )
        ).order_by('first_name', 'last_name', 'username')

        lecturers_data = []
        for lecturer in lecturers:
            name = f"{lecturer.first_name} {lecturer.last_name}".strip() or lecturer.username
            lecturers_data.append({
                'id': lecturer.id,
                'name': name,
                'department': lecturer.department.department_name if lecturer.department else 'Unassigned',
                'units_count': lecturer.units_count or 0
            })

        return JsonResponse({
            'success': True,
            'total': len(lecturers_data),
            'lecturers': lecturers_data
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


def get_or_create_draft_timetable(college, academic_year, semester):
    timetable, _ = TimeAppTimetable.objects.get_or_create(
        college=college,
        academic_year=academic_year,
        semester=semester,
        status='draft',
        defaults={
            'timetable_data': {},
            'failed_units': [],
            'days': [],
            'time_slots': []
        }
    )
    return timetable


@login_required
@college_required
@require_http_methods(["GET"])
def api_timetable_units_validation(request):
    """Validate counts for units eligible for timetable generation."""
    try:
        college = request.user.college
        academic_year_param = request.GET.get('academic_year', '').strip()
        semester_param = request.GET.get('semester', '').strip()

        academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        semester = int(semester_param) if semester_param and semester_param.isdigit() else (college.current_semester or 1)

        timetable_obj = get_or_create_draft_timetable(college, academic_year, semester)
        manual_excluded_unit_ids = set(
            TimeAppExcludedUnit.objects.filter(timetable=timetable_obj).values_list('unit_id', flat=True)
        )

        students_signed_in = StudentSemesterSignIn.objects.filter(
            academic_year=academic_year,
            student__college=college,
            student__status='active'
        ).select_related('student', 'student__course').distinct()

        computed_unit_keys = set()
        eligible_unit_keys = set()

        for sign_in in students_signed_in:
            student = sign_in.student
            if not student.course:
                continue
            eligible_course_units = resolve_units_for_student_new_logic(college, student, academic_year)
            for course_unit in eligible_course_units:
                unit = course_unit.unit
                unit_key = (unit.code, course_unit.year_of_study, course_unit.semester)
                computed_unit_keys.add(unit_key)

                if unit.id in manual_excluded_unit_ids:
                    continue
                if not unit.assigned_lecturer_id:
                    continue
                eligible_unit_keys.add(unit_key)

        computed_count = len(eligible_unit_keys)
        total_count = len(eligible_unit_keys)

        return JsonResponse({
            'success': True,
            'computed_units_count': computed_count,
            'total_units_count': total_count,
            'all_included': computed_count == total_count
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


def get_study_unit_context(college, academic_year, unit_id):
    """Return course/semester context for a unit based on STUDY dataset eligibility."""
    students_signed_in = StudentSemesterSignIn.objects.filter(
        academic_year=academic_year,
        student__college=college,
        student__status='active'
    ).select_related('student', 'student__course').distinct()

    selected_course_unit = None
    course_map = {}
    for sign_in in students_signed_in:
        student = sign_in.student
        if not student.course:
            continue
        eligible_course_units = resolve_units_for_student_new_logic(college, student, academic_year)
        for course_unit in eligible_course_units:
            if course_unit.unit_id != unit_id:
                continue
            if not selected_course_unit:
                selected_course_unit = course_unit
            course_map[student.course.id] = {
                'course_id': student.course.id,
                'course_name': student.course.name,
                'course_code': student.course.code
            }

    if not selected_course_unit:
        return None

    return {
        'course_unit': selected_course_unit,
        'courses': list(course_map.values()),
        'year_of_study': selected_course_unit.year_of_study,
        'semester': selected_course_unit.semester
    }


def build_excluded_units_payload(timetable):
    manual_units = TimeAppExcludedUnit.objects.filter(timetable=timetable).select_related('unit')
    manual_payload = [
        {
            'unit_id': item.unit_id,
            'unit_code': item.unit.code,
            'unit_name': item.unit.name,
            'reason': 'Manually excluded',
            'category': 'excluded'
        }
        for item in manual_units
    ]

    failed_units = timetable.failed_units or []
    auto_excluded = [u for u in failed_units if u.get('category') == 'excluded']

    combined = {}
    for unit in manual_payload + auto_excluded:
        key = unit.get('unit_id') or unit.get('unit_code')
        if key not in combined:
            combined[key] = unit
    return list(combined.values())


def build_course_conflict_set(entries):
    course_codes = set()
    for entry in entries:
        if entry.get('course_code'):
            course_codes.add(entry['course_code'])
        for course in entry.get('courses') or []:
            code = course.get('course_code')
            if code:
                course_codes.add(code)
    return course_codes


@login_required
@college_required
@require_http_methods(["GET"])
def api_courses(request):
    """Get courses whose students are active. Accepts academic_year and semester parameters."""
    from django.core.cache import cache
    
    try:
        college = request.user.college
        
        # Get year and semester from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        semester_param = request.GET.get('semester', '').strip()
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = int(semester_param) if semester_param and semester_param.isdigit() else (college.current_semester or 1)
        
        # Cache key scoped by college, academic_year, and semester
        cache_key = f'courses:{college.id}:{current_academic_year}:{current_semester}'
        
        # Try to get from cache first
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return JsonResponse(cached_data)
        
        # Get ALL courses in the college (total)
        total_courses = CollegeCourse.objects.filter(college=college).count()
        
        # Get courses with active students who have signed in for the selected academic year
        
        # Get students who have signed in for the selected academic year
        students_signed_in = StudentSemesterSignIn.objects.filter(
            academic_year=current_academic_year,
            student__college=college,
            student__status='active'
        ).values_list('student_id', flat=True).distinct()
        
        # Get courses that have these active students
        courses = CollegeCourse.objects.filter(
            college=college,
            students__id__in=students_signed_in,
            students__status='active'
        ).distinct().order_by('code')
        
        courses_data = []
        for course in courses:
            # Get active students for this course who have signed in for the selected academic year
            course_students = Student.objects.filter(
                college=college,
                course=course,
                status='active',
                id__in=students_signed_in
            )
            
            # Count total students for this course in the selected academic year
            total_student_count = course_students.count()
            
            # Skip courses with zero students
            if total_student_count == 0:
                continue
            
            # Get semester from students (most common semester for this course in this year)
            semester_distribution = StudentSemesterSignIn.objects.filter(
                student__college=college,
                student__course=course,
                student__status='active',
                academic_year=current_academic_year
            ).values('semester').annotate(
                count=Count('id')
            ).order_by('-count')
            
            # Get most common semester, or use current_semester if available
            most_common_semester = current_semester
            if semester_distribution:
                most_common_semester = semester_distribution[0]['semester']
            
            # Get total units assigned to this course
            total_units = CollegeCourseUnit.objects.filter(
                college=college,
                course=course
            ).count()
            
            courses_data.append({
                'id': course.id,
                'code': course.code,
                'total_units': total_units,
                'academic_year': current_academic_year,
                'semester': most_common_semester,
                'total_students': total_student_count
            })
        
        response_data = {
            'success': True,
            'courses': courses_data,
            'total': total_courses,
            'returned': len(courses_data),
            'academic_year': current_academic_year,
            'semester': current_semester
        }
        
        # Cache the response for 5 minutes (300 seconds)
        cache.set(cache_key, response_data, 300)
        
        return JsonResponse(response_data)
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET"])
def api_units(request):
    """Get units that have at least one active course assigned and at least one student 
    whose current year and semester matches the selected year and semester from TimeApp dropdown.
    Accepts academic_year and semester parameters for filtering."""
    from django.core.cache import cache
    
    try:
        college = request.user.college
        
        # Get year and semester from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        semester_param = request.GET.get('semester', '').strip()
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = int(semester_param) if semester_param and semester_param.isdigit() else (college.current_semester or 1)
        
        # Cache key scoped by college, academic_year, and semester
        cache_key = f'units:{college.id}:{current_academic_year}:{current_semester}'
        
        # Try to get from cache first
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return JsonResponse(cached_data)
        
        # Get all units that:
        # 1. Have at least one active course assigned (via CollegeCourseUnit)
        # 2. Have at least one student where:
        #    - student.year == selected year in TimeApp dropdown
        #    - student.semester == semester defined in TimeApp settings
        
        from education.models import Student, StudentSemesterSignIn
        
        # Get units with active course assignments using the correct related name
        units_with_courses = CollegeUnit.objects.filter(
            college=college,
            course_assignments__course__students__status='active'
        ).distinct()
        
        # Total units in DB (informational)
        total_units_in_db = CollegeUnit.objects.filter(college=college).count()
        
        units_data = []
        seen_units = set()
        
        for unit in units_with_courses:
            # Check if unit has at least one student where:
            # - Student's year_of_study matches selected year (using semester as year filter based on requirement)
            # - Student's current_semester matches selected semester
            # - Student is active and has signed in for the academic year and semester
            matching_students = Student.objects.filter(
                college=college,
                status='active',
                year_of_study=current_semester,  # Use semester as year filter (based on requirement interpretation)
                current_semester=current_semester,
                semester_signins__academic_year=current_academic_year,
                semester_signins__semester=current_semester
            ).exists()
            
            if matching_students:
                # Get all courses for this unit - show course codes only
                course_units = CollegeCourseUnit.objects.filter(
                    college=college,
                    unit=unit,
                    course__students__status='active'
                ).select_related('course').distinct()
                
                # Use course codes instead of course names
                course_codes = [cu.course.code for cu in course_units if cu.course.code]
                
                if unit.id not in seen_units and course_codes:
                    seen_units.add(unit.id)
                    units_data.append({
                        'id': unit.id,
                        'name': unit.name,
                        'code': unit.code,
                        'course_codes': course_codes
                    })
        
        # Total eligible units for TimeApp (what "total" should represent in TimeApp UI)
        total_eligible_units = len(units_data)

        response_data = {
            'success': True,
            'units': units_data,
            'total': total_eligible_units,
            'returned': len(units_data),
            'total_in_db': total_units_in_db
        }
        
        # Cache the response for 5 minutes (300 seconds)
        cache.set(cache_key, response_data, 300)
        
        return JsonResponse(response_data)
    except Exception as e:
        import traceback
        return JsonResponse({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET"])
def api_teachers(request):
    """Get teachers whose units appear in the filtered units list. Accepts academic_year and semester parameters."""
    from django.core.cache import cache
    
    try:
        college = request.user.college
        
        # Get year and semester from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        semester_param = request.GET.get('semester', '').strip()
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = int(semester_param) if semester_param and semester_param.isdigit() else (college.current_semester or 1)
        
        # Cache key scoped by college, academic_year, and semester
        cache_key = f'teachers:{college.id}:{current_academic_year}:{current_semester}'
        
        # Try to get from cache first
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return JsonResponse(cached_data)
        
        # Get active courses
        active_courses = CollegeCourse.objects.filter(
            college=college,
            students__status='active',
            students__semester_signins__academic_year=current_academic_year,
            students__semester_signins__semester=current_semester
        ).distinct()
        
        # Get units for these courses
        course_units = CollegeCourseUnit.objects.filter(
            college=college,
            course__in=active_courses
        ).select_related('unit', 'unit__assigned_lecturer')
        
        # Get unique teachers
        teachers_dict = {}
        for course_unit in course_units:
            unit = course_unit.unit
            if unit.assigned_lecturer:
                lecturer = unit.assigned_lecturer
                if lecturer.id not in teachers_dict:
                    teachers_dict[lecturer.id] = {
                        'id': lecturer.id,
                        'name': f"{lecturer.first_name} {lecturer.last_name}".strip() or lecturer.username,
                        'username': lecturer.username,
                        'units_count': 0
                    }
                teachers_dict[lecturer.id]['units_count'] += 1
        
        teachers_data = list(teachers_dict.values())
        
        response_data = {
            'success': True,
            'total': len(teachers_data),
            'teachers': teachers_data
        }
        
        # Cache the response for 5 minutes (300 seconds)
        cache.set(cache_key, response_data, 300)
        
        return JsonResponse(response_data)
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET"])
def api_required_students(request):
    """Get all students who signed in / are active in the selected Academic Year.
    Returns course code and year/semester for each student.
    Also resolves and returns units information for STUDY button."""
    from django.core.cache import cache
    
    try:
        college = request.user.college
        
        # Get academic year from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        
        # Use provided value or fall back to college default
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        
        # Cache key scoped by college and academic_year
        cache_key = f'required_students:{college.id}:{current_academic_year}'
        
        # Try to get from cache first
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return JsonResponse(cached_data)
        
        # Get all students who have signed in for the selected academic year
        students_signed_in = StudentSemesterSignIn.objects.filter(
            academic_year=current_academic_year,
            student__college=college,
            student__status='active'
        ).select_related('student', 'student__course').distinct()
        
        students_data = []
        # Track units by (unit_id, year, semester) to deduplicate
        # Also track which students we've counted for each unit to avoid double-counting
        units_dict = {}  # key: (unit_id, year, semester), value: {'unit': unit, 'student_ids': set, 'courses': set}
        
        for sign_in in students_signed_in:
            student = sign_in.student
            if not student.course:
                continue
            
            # Format year and semester as "Year X Sem Y"
            year_display = f"Year {student.year_of_study} Sem {student.current_semester}"
            
            students_data.append({
                'course_code': student.course.code,
                'year_semester': year_display,
                'year_of_study': student.year_of_study,
                'semester': student.current_semester,
                'course_id': student.course.id
            })
            
            # NEW LOGIC: Resolve units using new semester resolution rules
            # Fetch units from Study Section exclusively with new semester logic
            eligible_course_units = resolve_units_for_student_new_logic(
                college, student, current_academic_year
            )
            
            # OLD LOGIC (COMMENTED - KEPT AS FALLBACK/REFERENCE):
            # course_units = CollegeCourseUnit.objects.filter(
            #     college=college,
            #     course=student.course,
            #     year_of_study=student.year_of_study,
            #     semester=student.current_semester
            # ).select_related('unit')
            
            for course_unit in eligible_course_units:
                unit = course_unit.unit
                # Use course_unit's year and semester for the key (not student's current)
                key = (unit.id, course_unit.year_of_study, course_unit.semester)
                
                if key not in units_dict:
                    units_dict[key] = {
                        'unit_id': unit.id,
                        'unit_code': unit.code,
                        'unit_name': unit.name,
                        'year_of_study': course_unit.year_of_study,
                        'semester': course_unit.semester,
                        'year_semester': f"Year {course_unit.year_of_study} Sem {course_unit.semester}",
                        'student_ids': set(),
                        'courses': set()
                    }
                
                # Only count student once per unit (even if unit appears in multiple courses)
                units_dict[key]['student_ids'].add(student.id)
                units_dict[key]['courses'].add(student.course.code)
        
        # Sort students by course code, then year, then semester
        students_data.sort(key=lambda x: (x['course_code'], x['year_of_study'], x['semester']))
        
        # Convert units_dict to list and sort
        units_data = []
        for key, unit_info in units_dict.items():
            units_data.append({
                'unit_id': unit_info['unit_id'],
                'unit_code': unit_info['unit_code'],
                'unit_name': unit_info['unit_name'],
                'year_of_study': unit_info['year_of_study'],
                'semester': unit_info['semester'],
                'year_semester': unit_info['year_semester'],
                'student_count': len(unit_info['student_ids']),  # Count unique students
                'courses': sorted(list(unit_info['courses']))
            })
        
        # Sort units by unit code, then year, then semester
        units_data.sort(key=lambda x: (x['unit_code'], x['year_of_study'], x['semester']))
        
        # Get total units in database for this college
        total_units_in_db = CollegeUnit.objects.filter(college=college).count()
        
        response_data = {
            'success': True,
            'students': students_data,
            'total_students': len(students_data),
            'units': units_data,
            'total_units_filtered': len(units_data),
            'total_units_in_db': total_units_in_db
        }
        
        # Cache the response for 5 minutes (300 seconds)
        cache.set(cache_key, response_data, 300)
        
        return JsonResponse(response_data)
    except Exception as e:
        import traceback
        return JsonResponse({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET", "POST"])
def api_times(request):
    """Get or save time configurations (days and time ranges)"""
    try:
        college = request.user.college
        
        if request.method == 'GET':
            # Get or create time config
            time_config, created = TimeAppTimeConfig.objects.get_or_create(college=college)
            
            # Default values if not set
            days = time_config.days if time_config.days else ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
            time_slots = time_config.time_slots if time_config.time_slots else []
            
            # If no time slots, generate default ones (08:00-17:00, 1 hour intervals)
            if not time_slots:
                time_slots = []
                for hour in range(8, 18):
                    time_slots.append({
                        'start_time': f"{hour:02d}:00",
                        'end_time': f"{hour+1:02d}:00",
                        'interval': 60
                    })
            
            return JsonResponse({
                'success': True,
                'days': days,
                'time_slots': time_slots
            })
        
        elif request.method == 'POST':
            # Save time configurations
            data = json.loads(request.body)
            
            # Get or create time config
            time_config, created = TimeAppTimeConfig.objects.get_or_create(college=college)
            
            # Validate and save days
            if 'days' in data:
                days = [d.strip() for d in data['days'] if d.strip()]
                if not days:
                    return JsonResponse({
                        'success': False,
                        'error': 'At least one day is required'
                    }, status=400)
                time_config.days = days
            
            # Validate and save time slots
            if 'time_slots' in data:
                time_slots = []
                for slot_data in data['time_slots']:
                    if 'start_time' not in slot_data or 'end_time' not in slot_data:
                        continue
                    time_slots.append({
                        'start_time': slot_data['start_time'],
                        'end_time': slot_data['end_time'],
                        'interval': slot_data.get('interval', 60)
                    })
                if not time_slots:
                    return JsonResponse({
                        'success': False,
                        'error': 'At least one time slot is required'
                    }, status=400)
                time_config.time_slots = time_slots
            
            time_config.save()
            
            return JsonResponse({
                'success': True,
                'message': 'Time configuration saved successfully',
                'days': time_config.days,
                'time_slots': time_config.time_slots
            })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET", "POST"])
def api_classrooms(request):
    """Get or save classroom configurations"""
    try:
        college = request.user.college
        
        if request.method == 'GET':
            classrooms = TimeAppClassroom.objects.filter(college=college).order_by('name')
            classrooms_data = [
                {
                    'id': c.id,
                    'name': c.name,
                    'short_name': c.short_name
                }
                for c in classrooms
            ]
            
            return JsonResponse({
                'success': True,
                'classrooms': classrooms_data
            })
        
        elif request.method == 'POST':
            # Save all classrooms at once
            data = json.loads(request.body)
            
            if 'classrooms' not in data or not isinstance(data['classrooms'], list):
                return JsonResponse({
                    'success': False,
                    'error': 'Classrooms must be a list'
                }, status=400)
            
            # Validate for duplicates
            names = []
            short_names = []
            for classroom_data in data['classrooms']:
                name = classroom_data.get('name', '').strip()
                short_name = classroom_data.get('short_name', '').strip()
                
                if not name:
                    return JsonResponse({
                        'success': False,
                        'error': 'Classroom name is required'
                    }, status=400)
                
                if not short_name:
                    return JsonResponse({
                        'success': False,
                        'error': 'Classroom short name is required'
                    }, status=400)
                
                if name in names:
                    return JsonResponse({
                        'success': False,
                        'error': f'Duplicate classroom name: {name}'
                    }, status=400)
                
                if short_name in short_names:
                    return JsonResponse({
                        'success': False,
                        'error': f'Duplicate short name: {short_name}'
                    }, status=400)
                
                names.append(name)
                short_names.append(short_name)
            
            # Delete existing classrooms
            TimeAppClassroom.objects.filter(college=college).delete()
            
            # Create new classrooms
            created_classrooms = []
            for classroom_data in data['classrooms']:
                classroom = TimeAppClassroom.objects.create(
                    college=college,
                    name=classroom_data['name'].strip(),
                    short_name=classroom_data['short_name'].strip()
                )
                created_classrooms.append({
                    'id': classroom.id,
                    'name': classroom.name,
                    'short_name': classroom.short_name
                })
            
            return JsonResponse({
                'success': True,
                'message': f'{len(created_classrooms)} classroom(s) saved successfully',
                'classrooms': created_classrooms
            })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["POST"])
def api_generate_timetable(request):
    """Generate timetable based on inclusion and scheduling rules"""
    # Restrict to Registrar role only
    if not request.user.is_registrar():
        return JsonResponse({
            'success': False,
            'error': 'Only users with Registrar role can generate timetables.'
        }, status=403)
    
    try:
        college = request.user.college
        
        # Get academic year, semester, period_source, and regenerate flag from request body
        try:
            data = json.loads(request.body)
            academic_year = data.get('academic_year')
            semester = data.get('semester')
            period_source = 'course'  # Always use course_units period; ignore unit-defined period
            regenerate = data.get('regenerate', False)  # Flag for fresh random assignment
        except (json.JSONDecodeError, AttributeError):
            academic_year = None
            semester = None
            period_source = 'course'
            regenerate = False
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = semester or college.current_semester or 1
        
        try:
            current_semester = int(current_semester)
        except (ValueError, TypeError):
            current_semester = 1
        
        # Check if a timetable already exists for this YEAR + SEMESTER combination
        existing_timetable = TimeAppTimetable.objects.filter(
            college=college,
            academic_year=current_academic_year,
            semester=current_semester
        ).order_by('-status', '-created_at').first()  # Prefer published over draft, then latest
        
        if existing_timetable:
            if existing_timetable.status == 'published':
                return JsonResponse({
                    'success': False,
                    'error': f'A published timetable already exists for {current_academic_year}. Cannot create a new timetable. Please use the existing timetable or unpublish it first.'
                }, status=400)
            else:
                # Draft exists - update it instead of creating new
                timetable_obj = existing_timetable
                # If regenerate flag is set, clear old data before regeneration
                if regenerate:
                    timetable_obj.timetable_data = {}
                    timetable_obj.failed_units = []
                    timetable_obj.days = []
                    timetable_obj.time_slots = []
                    timetable_obj.save()
        else:
            # No timetable exists - create new draft
            timetable_obj = TimeAppTimetable.objects.create(
                college=college,
                academic_year=current_academic_year,
                semester=current_semester,
                status='draft',
                timetable_data={},
                failed_units=[],
                days=[],
                time_slots=[]
            )
        
        # Get time configuration
        time_config, _ = TimeAppTimeConfig.objects.get_or_create(college=college)
        days = time_config.days if time_config.days else ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
        time_slots = time_config.time_slots if time_config.time_slots else []
        
        if not time_slots:
            # Generate default time slots
            for hour in range(8, 18):
                time_slots.append({
                    'start_time': f"{hour:02d}:00",
                    'end_time': f"{hour+1:02d}:00",
                    'interval': 60
                })
        
        # Get classrooms
        classrooms = list(TimeAppClassroom.objects.filter(college=college).order_by('name'))
        
        # Get active lecturers
        lecturers = CustomUser.objects.filter(
            college=college,
            role='lecturer',
            is_active=True
        )
        
        # Validation: Check prerequisites before generation
        if not days or len(days) == 0:
            return JsonResponse({
                'success': False,
                'error': 'No days configured. Please configure days in the Times section.'
            }, status=400)
        
        if not time_slots or len(time_slots) == 0:
            return JsonResponse({
                'success': False,
                'error': 'No time slots configured. Please configure time slots in the Times section.'
            }, status=400)
        
        if not classrooms or len(classrooms) == 0:
            return JsonResponse({
                'success': False,
                'error': 'No classrooms defined. Please define at least one classroom in the Classrooms section.'
            }, status=400)
        
        if not lecturers.exists():
            return JsonResponse({
                'success': False,
                'error': 'No active teachers found. Please add at least one lecturer before generating the timetable.'
            }, status=400)
        
        # CRITICAL: Fetch units from STUDY dataset (this is the ONLY source for generation)
        # Use the same endpoint that powers the STUDY button
        from django.core.cache import cache
        cache_key = f'required_students:{college.id}:{current_academic_year}'
        study_dataset = cache.get(cache_key)
        
        # If not cached, fetch it
        if not study_dataset:
            # Simulate the api_required_students logic to get units
            students_signed_in = StudentSemesterSignIn.objects.filter(
                academic_year=current_academic_year,
                student__college=college,
                student__status='active'
            ).select_related('student', 'student__course').distinct()
            
            units_dict = {}
            for sign_in in students_signed_in:
                student = sign_in.student
                if not student.course:
                    continue
                
                # NEW LOGIC: Resolve units using new semester resolution rules
                # Fetch units from Study Section exclusively with new semester logic
                eligible_course_units = resolve_units_for_student_new_logic(
                    college, student, current_academic_year
                )
                
                # OLD LOGIC (COMMENTED - KEPT AS FALLBACK/REFERENCE):
                # course_units = CollegeCourseUnit.objects.filter(
                #     college=college,
                #     course=student.course,
                #     year_of_study=student.year_of_study,
                #     semester=student.current_semester
                # ).select_related('unit', 'unit__assigned_lecturer')
                
                for course_unit in eligible_course_units:
                    unit = course_unit.unit
                    unit_key = (unit.code, course_unit.year_of_study, course_unit.semester)
                    
                    if unit_key not in units_dict:
                        units_dict[unit_key] = {
                            'unit_id': unit.id,
                            'unit_code': unit.code,
                            'unit': unit,
                            'course_unit': course_unit,
                            'year_of_study': course_unit.year_of_study,
                            'semester': course_unit.semester,
                            'student_ids': set(),
                            'courses': set()
                        }
                    
                    units_dict[unit_key]['student_ids'].add(student.id)
                    units_dict[unit_key]['courses'].add(student.course)
            
            # Convert to list format
            study_units = []
            for key, unit_info in units_dict.items():
                study_units.append({
                    'unit_id': unit_info['unit_id'],
                    'unit': unit_info['unit'],
                    'course_unit': unit_info['course_unit'],
                    'year_of_study': unit_info['year_of_study'],
                    'semester': unit_info['semester'],
                    'student_count': len(unit_info['student_ids']),
                    'courses': list(unit_info['courses'])
                })
        else:
            # NEW LOGIC: Even if cached, we need to re-apply new semester resolution logic
            # Cache contains old logic, so we rebuild with new logic
            # Get students and apply new semester resolution rules
            students_signed_in = StudentSemesterSignIn.objects.filter(
                academic_year=current_academic_year,
                student__college=college,
                student__status='active'
            ).select_related('student', 'student__course').distinct()
            
            units_dict = {}
            for sign_in in students_signed_in:
                student = sign_in.student
                if not student.course:
                    continue
                
                # NEW LOGIC: Resolve units using new semester resolution rules
                eligible_course_units = resolve_units_for_student_new_logic(
                    college, student, current_academic_year
                )
                
                for course_unit in eligible_course_units:
                    unit = course_unit.unit
                    unit_key = (unit.code, course_unit.year_of_study, course_unit.semester)
                    
                    if unit_key not in units_dict:
                        units_dict[unit_key] = {
                            'unit_id': unit.id,
                            'unit_code': unit.code,
                            'unit': unit,
                            'course_unit': course_unit,
                            'year_of_study': course_unit.year_of_study,
                            'semester': course_unit.semester,
                            'student_ids': set(),
                            'courses': set()
                        }
                    
                    units_dict[unit_key]['student_ids'].add(student.id)
                    units_dict[unit_key]['courses'].add(student.course)
            
            # Convert to list format
            study_units = []
            for key, unit_info in units_dict.items():
                study_units.append({
                    'unit_id': unit_info['unit_id'],
                    'unit': unit_info['unit'],
                    'course_unit': unit_info['course_unit'],
                    'year_of_study': unit_info['year_of_study'],
                    'semester': unit_info['semester'],
                    'student_count': len(unit_info['student_ids']),
                    'courses': list(unit_info['courses'])
                })
            
            # OLD LOGIC (COMMENTED - KEPT AS FALLBACK/REFERENCE):
            # # Use cached data - convert to unit objects
            # study_units = []
            # unit_ids_seen = set()
            # for unit_data in study_dataset.get('units', []):
            #     unit_id = unit_data['unit_id']
            #     if unit_id in unit_ids_seen:
            #         continue  # Deduplicate
            #     unit_ids_seen.add(unit_id)
            #     
            #     try:
            #         unit = CollegeUnit.objects.get(id=unit_id, college=college)
            #         # Find a course_unit for this unit
            #         course_unit = CollegeCourseUnit.objects.filter(
            #             college=college,
            #             unit=unit,
            #             year_of_study=unit_data['year_of_study'],
            #             semester=unit_data['semester']
            #         ).first()
            #         
            #         if course_unit:
            #             study_units.append({
            #                 'unit_id': unit_id,
            #                 'unit': unit,
            #                 'course_unit': course_unit,
            #                 'year_of_study': unit_data['year_of_study'],
            #                 'semester': unit_data['semester'],
            #                 'student_count': unit_data['student_count'],
            #                 'courses': [CollegeCourse.objects.get(code=code, college=college) for code in unit_data.get('courses', []) if code]
            #             })
            #     except (CollegeUnit.DoesNotExist, CollegeCourseUnit.DoesNotExist, CollegeCourse.DoesNotExist):
            #         continue
        
        if not study_units:
            return JsonResponse({
                'success': False,
                'error': 'No units found in STUDY dataset. Ensure students have signed in for the selected academic year and have units assigned.'
            }, status=400)
        
        # Helper function to check if a student is active according to new definition
        def is_student_active_for_unit(student, unit, course_unit, period_source, college):
            """
            Check if student is active for a unit based on strict criteria:
            1. Student is NOT suspended
            2. Student has signed in for the semester
            3. Student has current year and semester
            4. Student's year and semester match the course unit definition
            """
            # Check 1: Student is not suspended
            if student.status == 'suspended':
                return False, 'Student is suspended'
            
            # Check 2 & 3: Student has signed in for semester and has current year/semester
            if not student.current_semester or not student.year_of_study:
                return False, 'Student missing current year or semester'
            
            # Use course unit's year and semester only (ignore unit-defined period)
            # period_source is ignored for timetable generation.
            required_year = course_unit.year_of_study
            required_semester = course_unit.semester
            
            # Check 4: Student's year and semester match course unit definition
            if student.year_of_study != required_year or student.current_semester != required_semester:
                return False, f'Student year/semester ({student.year_of_study}/{student.current_semester}) does not match unit ({required_year}/{required_semester})'
            
            # Note: Unit's own year/semester is intentionally ignored.
            
            # Check 2 (detailed): Student has signed in for the academic year (not semester-specific)
            # Get the academic year from the timetable generation context
            # We check if student has signed in for the YEAR (any semester in that year)
            academic_year = college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
            has_signed_in_for_year = StudentSemesterSignIn.objects.filter(
                student=student,
                academic_year=academic_year
            ).exists()
            
            if not has_signed_in_for_year:
                return False, f'Student has not signed in for academic year {academic_year}'
            
            return True, None
        
        # CRITICAL: Process units from STUDY dataset (this is the ONLY source)
        # NEW LOGIC: Units are resolved using new semester resolution rules:
        # - For student in Year Y, Semester S: includes Year Y Sem S + previous semester
        # - Previous semester: If S > 1 → Year Y Sem S-1, else Year Y-1 Sem 3
        # All units from STUDY dataset (with new logic) must be processed - no other sources
        # OLD LOGIC COMMENTED: Previously only used current semester units
        valid_units = []
        excluded_units = []  # Track units excluded before generation
        unit_to_courses = defaultdict(list)  # Track which courses share each unit key
        processed_unit_keys = set()  # Track unit keys already processed (to handle shared units)

        manual_excluded_unit_ids = set(
            TimeAppExcludedUnit.objects.filter(timetable=timetable_obj).values_list('unit_id', flat=True)
        )
        
        # Process each unit from STUDY dataset (already filtered by new semester resolution logic)
        for study_unit_data in study_units:
            unit = study_unit_data['unit']
            course_unit = study_unit_data['course_unit']
            unit_key = (unit.code, course_unit.year_of_study, course_unit.semester)
            
            # Skip if unit already processed (units in multiple courses should be considered as ONE unit)
            if unit_key in processed_unit_keys:
                # Still track the courses for this unit
                for course in study_unit_data['courses']:
                    if not any(c['course_id'] == course.id for c in unit_to_courses[unit_key]):
                        unit_to_courses[unit_key].append({
                            'course_id': course.id,
                            'course_name': course.name,
                            'course_code': course.code
                        })
                continue
            
            # Check if unit is manually excluded
            if unit.id in manual_excluded_unit_ids:
                excluded_units.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name,
                    'course_code': study_unit_data['courses'][0].code if study_unit_data['courses'] else 'N/A',
                    'course_name': study_unit_data['courses'][0].name if study_unit_data['courses'] else 'N/A',
                    'reason': 'Manually excluded',
                    'category': 'excluded'
                })
                processed_unit_keys.add(unit_key)
                continue

            # Check if unit has teacher assigned
            if not unit.assigned_lecturer:
                excluded_units.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name,
                    'course_code': study_unit_data['courses'][0].code if study_unit_data['courses'] else 'N/A',
                    'course_name': study_unit_data['courses'][0].name if study_unit_data['courses'] else 'N/A',
                    'reason': 'No assigned lecturer',
                    'category': 'excluded'
                })
                processed_unit_keys.add(unit_key)
                continue
            
            # Unit is valid - add to valid units
            # Get primary course (first one in the list)
            primary_course = study_unit_data['courses'][0] if study_unit_data['courses'] else course_unit.course
            
            # Get times_per_week from TimeAppUnitConfig (default to 1 if not set)
            try:
                unit_config = TimeAppUnitConfig.objects.get(college=college, unit=unit)
                times_per_week = unit_config.times_per_week
            except TimeAppUnitConfig.DoesNotExist:
                times_per_week = 1
            
            valid_units.append({
                'unit_id': unit.id,
                'unit_key': unit_key,
                'unit_code': unit.code,
                'unit_name': unit.name,
                'teacher_id': unit.assigned_lecturer.id,
                'teacher_name': f"{unit.assigned_lecturer.first_name} {unit.assigned_lecturer.last_name}".strip() or unit.assigned_lecturer.username,
                'teacher_username': unit.assigned_lecturer.username,
                'course_id': primary_course.id,
                'course_name': primary_course.name,
                'course_code': primary_course.code,
                'year_of_study': study_unit_data['year_of_study'],
                'semester': study_unit_data['semester'],
                'student_count': study_unit_data['student_count'],
                'times_per_week': times_per_week  # Number of times this unit should appear in timetable
            })
            
            # Track all courses for this unit
            for course in study_unit_data['courses']:
                if not any(c['course_id'] == course.id for c in unit_to_courses[unit_key]):
                    unit_to_courses[unit_key].append({
                        'course_id': course.id,
                        'course_name': course.name,
                        'course_code': course.code
                    })
            
            processed_unit_keys.add(unit_key)
        
        # Validation: Check if we have units and teachers
        if not valid_units:
            return JsonResponse({
                'success': False,
                'error': 'No valid units found for timetable generation. Ensure units have assigned teachers and enrolled students matching the selected period definition.'
            }, status=400)
        
        # Check if all units have teachers
        units_without_teachers = [u for u in valid_units if not u.get('teacher_id')]
        if units_without_teachers:
            return JsonResponse({
                'success': False,
                'error': f'{len(units_without_teachers)} unit(s) do not have assigned teachers. Please assign teachers to all units before generating timetable.'
            }, status=400)

        # Build unit -> assigned classrooms map (respect classroom assignments if defined)
        unit_ids = [u['unit_id'] for u in valid_units]
        unit_classroom_map = defaultdict(list)
        if unit_ids:
            unit_classroom_assignments = TimeAppUnitClassroom.objects.filter(
                unit_id__in=unit_ids,
                classroom__college=college
            ).select_related('classroom')
            for assignment in unit_classroom_assignments:
                unit_classroom_map[assignment.unit_id].append(assignment.classroom)
            # Ensure consistent ordering for deterministic selection
            for unit_id, classroom_list in unit_classroom_map.items():
                classroom_list.sort(key=lambda c: c.name)
        
        # Scheduling Rule 1: Courses sharing same units must share same time slot
        # Group units by shared units
        shared_unit_groups = defaultdict(list)
        for unit_data in valid_units:
            unit_key = unit_data['unit_key']
            # If multiple courses share this unit key, they must be scheduled together
            if len(unit_to_courses[unit_key]) > 1:
                # Create a key based on all courses sharing this unit
                course_ids = tuple(sorted([c['course_id'] for c in unit_to_courses[unit_key]]))
                shared_unit_groups[course_ids].append(unit_data)
            else:
                # Single course unit
                course_id = unit_data['course_id']
                shared_unit_groups[(course_id,)].append(unit_data)
        
        # Generate timetable grid
        timetable_data = {}
        
        # For each day and time slot combination
        for day in days:
            timetable_data[day] = {}
            for time_slot in time_slots:
                time_key = time_slot.get('start_time', time_slot.get('startTime', '08:00'))
                timetable_data[day][time_key] = []
        
        # Track assignments to prevent conflicts and duplicates
        assigned_units = set()  # Track unit_keys that have been assigned
        teacher_schedule = defaultdict(set)  # Track teacher time slots: {teacher_id: {(day, time)}}
        classroom_schedule = defaultdict(set)  # Track classroom time slots: {classroom_id: {(day, time)}}
        course_schedule = defaultdict(set)  # Track course time slots: {course_id: {(day, time)}}
        unit_assignments = {}  # Track where each unit is assigned: {unit_key: (day, time)}

        # Apply manual assignments before auto-generation
        manual_assignments = TimeAppManualAssignment.objects.filter(
            timetable=timetable_obj
        ).select_related('unit', 'classroom')

        for assignment in manual_assignments:
            unit = assignment.unit
            if not unit or not unit.assigned_lecturer:
                continue
            if assignment.day not in timetable_data or assignment.time_slot not in timetable_data[assignment.day]:
                continue

            context = get_study_unit_context(college, current_academic_year, unit.id)
            if not context:
                continue

            courses_list = context['courses'] or []
            primary_course = courses_list[0] if courses_list else None
            teacher = unit.assigned_lecturer
            classroom = assignment.classroom

            timetable_data[assignment.day][assignment.time_slot].append({
                'unit_code': unit.code,
                'unit_name': unit.name,
                'teacher_id': teacher.id,
                'teacher_name': f"{teacher.first_name} {teacher.last_name}".strip() or teacher.username,
                'teacher_username': teacher.username,
                'course_code': primary_course['course_code'] if primary_course else 'N/A',
                'course_name': primary_course['course_name'] if primary_course else 'N/A',
                'courses': [{'course_code': c['course_code'], 'course_name': c['course_name']} for c in courses_list],
                'classroom_name': classroom.name if classroom else None,
                'classroom_id': classroom.id if classroom else None,
                'year_of_study': context['year_of_study'],
                'semester': context['semester'],
                'manual': True
            })

            teacher_schedule[teacher.id].add((assignment.day, assignment.time_slot))
            if classroom:
                classroom_schedule[classroom.id].add((assignment.day, assignment.time_slot))
            for course in courses_list:
                course_schedule[course['course_id']].add((assignment.day, assignment.time_slot))
        
        # Collect all units and expand based on times_per_week
        # Each unit should appear times_per_week number of times in the timetable
        unique_units = {}
        for unit_data in valid_units:
            unit_key = unit_data['unit_key']
            if unit_key not in unique_units:
                unique_units[unit_key] = unit_data
        
        # Expand units based on times_per_week
        all_units = []
        for unit_data in unique_units.values():
            times_per_week = unit_data.get('times_per_week', 1)
            # Add the unit times_per_week number of times
            for i in range(times_per_week):
                all_units.append(unit_data.copy())
        
        failed_units = []
        
        # Randomize generation to avoid deterministic/series-based placement.
        # We still maintain all constraints (teacher/course/classroom conflicts, period rules, semester filtering).
        import random
        day_index = random.randint(0, len(days) - 1) if days else 0
        time_index = random.randint(0, len(time_slots) - 1) if time_slots else 0

        # Shuffle units so each generation produces different results.
        random.shuffle(all_units)
        sorted_units = all_units
        
        for unit_data in sorted_units:
            unit_id = unit_data['unit_id']
            unit_key = unit_data['unit_key']
            teacher_id = unit_data['teacher_id']
            
            # Note: We allow the same unit to be assigned multiple times
            # based on times_per_week, so we don't skip if already assigned
            
            assigned = False
            max_attempts = len(days) * len(time_slots)
            conflict_reasons = []  # Track all conflicts encountered
            
            # Get all courses for this unit
            courses_list = unit_to_courses.get(unit_key, [])
            course_ids = [c['course_id'] for c in courses_list]
            
            # Try to assign starting from current day_index for even distribution
            for attempt in range(max_attempts):
                # Round-robin: cycle through days first, then times
                current_day_idx = (day_index + attempt // len(time_slots)) % len(days)
                current_time_idx = (time_index + attempt % len(time_slots)) % len(time_slots)
                
                day = days[current_day_idx]
                time_slot = time_slots[current_time_idx]
                time_key = time_slot.get('start_time', time_slot.get('startTime', '08:00'))
                
                # Reset conflict reasons for this attempt
                attempt_conflicts = []
                
                # Rule 1: Check if teacher is available at this time
                if (day, time_key) in teacher_schedule[teacher_id]:
                    attempt_conflicts.append("Teacher conflict")
                    conflict_reasons.append("Teacher conflict")
                    continue  # Teacher conflict
                
                # Rule 2: Check if any course already has a unit in this time slot
                course_conflict = False
                for course_id in course_ids:
                    if (day, time_key) in course_schedule[course_id]:
                        course_conflict = True
                        attempt_conflicts.append("Course conflict")
                        conflict_reasons.append("Course conflict")
                        break
                
                if course_conflict:
                    continue  # Course conflict
                
                # Rule 3: Check if we have available classrooms
                available_classroom = None
                allowed_classrooms = []
                if classrooms:
                    # Respect unit classroom assignments if present; otherwise use all classrooms
                    allowed_classrooms = unit_classroom_map.get(unit_id) or classrooms

                    # Find available classroom within allowed set (randomized to avoid deterministic placement)
                    candidate_classrooms = list(allowed_classrooms)
                    random.shuffle(candidate_classrooms)
                    for classroom in candidate_classrooms:
                        if (day, time_key) not in classroom_schedule[classroom.id]:
                            available_classroom = classroom
                            break

                    if not available_classroom:
                        attempt_conflicts.append("Classroom conflict")
                        conflict_reasons.append("Classroom conflict")
                        continue  # No available classroom
                else:
                    available_classroom = None
                
                # Check slot capacity (max units per slot = allowed classrooms or 1)
                max_per_slot = len(allowed_classrooms) if allowed_classrooms else (len(classrooms) if classrooms else 1)
                if len(timetable_data[day][time_key]) >= max_per_slot:
                    attempt_conflicts.append("Slot full")
                    conflict_reasons.append("Slot full")
                    continue  # Slot full
                
                # All checks passed - assign the unit
                classroom = available_classroom
                classroom_id = classroom.id if classroom else None
                classroom_name = classroom.name if classroom else None
                
                # Create entry with all courses that share this unit
                course_codes = [c['course_code'] for c in courses_list]
                course_names = [c['course_name'] for c in courses_list]
                
                timetable_data[day][time_key].append({
                    'unit_code': unit_data['unit_code'],
                    'unit_name': unit_data['unit_name'],
                    'teacher_id': unit_data['teacher_id'],
                    'teacher_name': unit_data['teacher_name'],
                    'teacher_username': unit_data['teacher_username'],
                    'course_code': unit_data['course_code'],
                    'course_name': unit_data['course_name'],
                    'courses': [{'course_code': c['course_code'], 'course_name': c['course_name']} for c in courses_list],
                    'classroom_name': classroom_name,
                    'classroom_id': classroom_id,
                    'year_of_study': unit_data['year_of_study'],
                    'semester': unit_data['semester']
                })
                
                # Mark this assignment instance (allow multiple assignments of same unit)
                # We still track unit_id to count how many times it's been assigned
                assigned_units.add(unit_key)  # Track that this unit has been assigned at least once
                teacher_schedule[teacher_id].add((day, time_key))
                if classroom:
                    classroom_schedule[classroom_id].add((day, time_key))
                # Update course schedules for all courses that share this unit
                for course_id in course_ids:
                    course_schedule[course_id].add((day, time_key))
                unit_assignments[unit_key] = (day, time_key)
                
                assigned = True
                break  # Successfully assigned, move to next unit
            
            if not assigned:
                # Failed to assign - add to failed units (entered algorithm but not placed)
                # Determine specific reason based on conflicts encountered
                if not unit_data.get('teacher_id'):
                    reason = "Missing teacher assignment"
                elif not classrooms:
                    reason = "No classrooms configured"
                elif conflict_reasons:
                    # Count conflict types
                    conflict_counts = {}
                    for cr in conflict_reasons:
                        conflict_counts[cr] = conflict_counts.get(cr, 0) + 1
                    
                    # Build detailed reason
                    conflict_parts = []
                    if "Teacher conflict" in conflict_counts:
                        conflict_parts.append(f"Teacher conflict ({conflict_counts['Teacher conflict']} attempts)")
                    if "Course conflict" in conflict_counts:
                        conflict_parts.append(f"Course conflict ({conflict_counts['Course conflict']} attempts)")
                    if "Classroom conflict" in conflict_counts:
                        conflict_parts.append(f"Classroom conflict ({conflict_counts['Classroom conflict']} attempts)")
                    if "Slot full" in conflict_counts:
                        conflict_parts.append(f"Slot full ({conflict_counts['Slot full']} attempts)")
                    
                    if conflict_parts:
                        reason = "; ".join(conflict_parts)
                    else:
                        reason = "No available time slot after checking all days and time slots"
                else:
                    reason = "No available time slot after checking all days and time slots"
                
                failed_units.append({
                    'unit_id': unit_id,
                    'unit_code': unit_data['unit_code'],
                    'unit_name': unit_data['unit_name'],
                    'teacher_name': unit_data.get('teacher_name', ''),
                    'teacher_username': unit_data.get('teacher_username', ''),
                    'course_name': unit_data.get('course_name', ''),
                    'course_code': unit_data.get('course_code', ''),
                    'reason': reason,
                    'category': 'failed_after_generation'
                })
            
            # Update indices for next unit (round-robin)
            day_index = (day_index + 1) % len(days)
            if day_index == 0:
                time_index = (time_index + 1) % len(time_slots)
        
        # Validation: Verify no conflicts exist in the generated timetable
        validation_errors = []
        
        # Check for course conflicts
        for day in days:
            for time_slot in time_slots:
                time_key = time_slot.get('start_time', time_slot.get('startTime', '08:00'))
                slot_entries = timetable_data.get(day, {}).get(time_key, [])
                
                # Check for duplicate courses in same slot
                courses_in_slot = {}
                for entry in slot_entries:
                    # Check all courses for this entry
                    for course_info in entry.get('courses', []):
                        course_code = course_info.get('course_code')
                        if course_code:
                            if course_code in courses_in_slot:
                                validation_errors.append(
                                    f"Course conflict: {course_code} has multiple units in {day} {time_key}"
                                )
                            else:
                                courses_in_slot[course_code] = entry.get('unit_code')
        
        # Check for classroom conflicts
        classroom_usage = defaultdict(list)  # {classroom_id: [(day, time, unit_code)]}
        for day in days:
            for time_slot in time_slots:
                time_key = time_slot.get('start_time', time_slot.get('startTime', '08:00'))
                slot_entries = timetable_data.get(day, {}).get(time_key, [])
                for entry in slot_entries:
                    classroom_id = entry.get('classroom_id')
                    if classroom_id:
                        classroom_usage[classroom_id].append((day, time_key, entry.get('unit_code')))
        
        for classroom_id, usages in classroom_usage.items():
            # Group by (day, time) to find duplicates
            slot_usage = defaultdict(list)
            for day, time, unit_code in usages:
                slot_usage[(day, time)].append(unit_code)
            
            for (day, time), units in slot_usage.items():
                if len(units) > 1:
                    validation_errors.append(
                        f"Classroom conflict: Classroom {classroom_id} has multiple units in {day} {time}: {', '.join(units)}"
                    )
        
        # Check for teacher conflicts
        teacher_usage = defaultdict(list)  # {teacher_username: [(day, time, unit_code)]}
        for day in days:
            for time_slot in time_slots:
                time_key = time_slot.get('start_time', time_slot.get('startTime', '08:00'))
                slot_entries = timetable_data.get(day, {}).get(time_key, [])
                for entry in slot_entries:
                    teacher_username = entry.get('teacher_username')
                    if teacher_username:
                        teacher_usage[teacher_username].append((day, time_key, entry.get('unit_code')))
        
        for teacher_username, usages in teacher_usage.items():
            # Group by (day, time) to find duplicates
            slot_usage = defaultdict(list)
            for day, time, unit_code in usages:
                slot_usage[(day, time)].append(unit_code)
            
            for (day, time), units in slot_usage.items():
                if len(units) > 1:
                    validation_errors.append(
                        f"Teacher conflict: {teacher_username} has multiple units in {day} {time}: {', '.join(units)}"
                    )
        
        # If validation errors found, log them (but don't fail - they should have been prevented)
        if validation_errors:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Timetable validation found conflicts: {validation_errors}")
        
        # Ensure manual exclusions are present even if unit not in study dataset
        for manual_item in build_excluded_units_payload(timetable_obj):
            if not any(
                manual_item.get('unit_id') == existing.get('unit_id')
                for existing in excluded_units
                if existing.get('unit_id') is not None
            ):
                excluded_units.append(manual_item)

        # Save timetable to database
        # Combine excluded_units and failed_units for storage (both have category field to distinguish them)
        all_failed_units = excluded_units + failed_units
        timetable_obj.timetable_data = timetable_data
        timetable_obj.failed_units = all_failed_units
        timetable_obj.days = days
        timetable_obj.time_slots = time_slots
        timetable_obj.save()
        
        # Invalidate cache for this timetable and related data
        from django.core.cache import cache
        cache_key = f'timetable:{college.id}:{current_academic_year}:{current_semester}'
        cache.delete(cache_key)
        
        # Also invalidate related caches (courses, units, teachers, timetable_units for this year/semester)
        cache.delete(f'courses:{college.id}:{current_academic_year}:{current_semester}')
        cache.delete(f'units:{college.id}:{current_academic_year}:{current_semester}')
        cache.delete(f'teachers:{college.id}:{current_academic_year}:{current_semester}')
        cache.delete(f'timetable_units:{college.id}:{current_academic_year}')
        cache.delete(f'required_students:{college.id}:{current_academic_year}')  # Invalidate study dataset cache
        
        # Count unique courses from unit_to_courses
        unique_courses = set()
        for courses_list in unit_to_courses.values():
            for course_info in courses_list:
                unique_courses.add(course_info['course_id'])
        
        return JsonResponse({
            'success': True,
            'timetable': timetable_data,
            'days': days,
            'time_slots': time_slots,
            'total_units': len(all_units),
            'assigned_units': len(assigned_units),
            'failed_units': failed_units,
            'excluded_units': excluded_units,  # Units excluded before generation
            'total_courses': len(unique_courses),
            'academic_year': current_academic_year,
            'semester': current_semester,
            'status': 'draft',
            'timetable_id': timetable_obj.id
        })
    
    except Exception as e:
        import traceback
        return JsonResponse({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET"])
def api_get_timetable(request):
    """Get timetable by academic year + semester combination with caching"""
    from django.core.cache import cache
    
    try:
        college = request.user.college
        academic_year = request.GET.get('academic_year')
        semester = request.GET.get('semester')
        
        if not academic_year:
            return JsonResponse({
                'success': False,
                'error': 'academic_year is required'
            }, status=400)
        
        if not semester:
            return JsonResponse({
                'success': False,
                'error': 'semester is required'
            }, status=400)
        
        try:
            semester = int(semester)
        except (ValueError, TypeError):
            return JsonResponse({
                'success': False,
                'error': 'semester must be a valid integer'
            }, status=400)
        
        # Cache key scoped by college, academic_year, and semester
        cache_key = f'timetable:{college.id}:{academic_year}:{semester}'
        
        # Try to get from cache first
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return JsonResponse(cached_data)
        
        # Use YEAR + SEMESTER as primary key - get timetable for the specific year+semester combination
        # Try to get published timetable first, then draft
        timetable = TimeAppTimetable.objects.filter(
            college=college,
            academic_year=academic_year,
            semester=semester
        ).order_by('-status', '-created_at').first()  # 'published' comes before 'draft', then latest
        
        if timetable:
            # Separate excluded units from failed units based on category
            failed_units = timetable.failed_units or []
            excluded_units = build_excluded_units_payload(timetable)
            failed_after_generation = [
                u for u in failed_units
                if u.get('category') == 'failed_after_generation' or not u.get('category')
            ]
            
            response_data = {
                'success': True,
                'timetable': timetable.timetable_data,
                'days': timetable.days,
                'time_slots': timetable.time_slots,
                'failed_units': failed_after_generation,
                'excluded_units': excluded_units,
                'academic_year': timetable.academic_year,
                'semester': timetable.semester,
                'status': timetable.status,
                'timetable_id': timetable.id
            }
        else:
            # Return empty timetable
            response_data = {
                'success': True,
                'timetable': {},
                'days': [],
                'time_slots': [],
                'failed_units': [],
                'excluded_units': [],
                'academic_year': academic_year,
                'semester': semester,
                'status': None,
                'timetable_id': None
            }
        
        # Cache the response for 5 minutes (300 seconds)
        cache.set(cache_key, response_data, 300)
        
        return JsonResponse(response_data)
    
    except Exception as e:
        import traceback
        return JsonResponse({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET", "POST"])
def api_excluded_units(request):
    """Get or update manually excluded units for a timetable"""
    college = request.user.college
    if request.method == "GET":
        academic_year = request.GET.get('academic_year') or college.current_academic_year
        semester = request.GET.get('semester') or college.current_semester or 1
        data = {}
    else:
        if not request.user.is_registrar():
            return JsonResponse({
                'success': False,
                'error': 'Only users with Registrar role can manage excluded units.'
            }, status=403)

        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, AttributeError):
            data = {}
        academic_year = data.get('academic_year') or college.current_academic_year
        semester = data.get('semester') or college.current_semester or 1

    try:
        semester = int(semester)
    except (ValueError, TypeError):
        semester = 1

    timetable = get_or_create_draft_timetable(college, academic_year, semester)

    if request.method == "POST":
        unit_ids = data.get('unit_ids') or []
        single_unit_id = data.get('unit_id')
        if single_unit_id:
            unit_ids.append(single_unit_id)

        if not unit_ids:
            return JsonResponse({
                'success': False,
                'error': 'unit_id or unit_ids is required'
            }, status=400)

        units = CollegeUnit.objects.filter(college=college, id__in=unit_ids)
        for unit in units:
            TimeAppExcludedUnit.objects.get_or_create(
                timetable=timetable,
                unit=unit,
                defaults={'created_by': request.user}
            )

        from django.core.cache import cache
        cache.delete(f'timetable:{college.id}:{academic_year}:{semester}')

    return JsonResponse({
        'success': True,
        'excluded_units': build_excluded_units_payload(timetable),
        'timetable_id': timetable.id
    })


@login_required
@college_required
@require_http_methods(["POST"])
def api_manual_assignment(request):
    """Manually assign an excluded unit to a timetable slot with validation"""
    if not request.user.is_registrar():
        return JsonResponse({
            'success': False,
            'error': 'Only users with Registrar role can assign manual units.'
        }, status=403)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        data = {}

    college = request.user.college
    timetable_id = data.get('timetable_id')
    academic_year = data.get('academic_year') or college.current_academic_year
    semester = data.get('semester') or college.current_semester or 1
    unit_id = data.get('unit_id')
    day = data.get('day')
    time_slot = data.get('time_slot')

    if not unit_id or not day or not time_slot:
        return JsonResponse({
            'success': False,
            'error': 'unit_id, day, and time_slot are required'
        }, status=400)

    try:
        semester = int(semester)
    except (ValueError, TypeError):
        semester = 1

    if timetable_id:
        timetable = TimeAppTimetable.objects.filter(
            id=timetable_id,
            college=college
        ).first()
    else:
        timetable = get_or_create_draft_timetable(college, academic_year, semester)

    if not timetable:
        return JsonResponse({
            'success': False,
            'error': 'Timetable not found'
        }, status=404)

    if timetable.status == 'published':
        return JsonResponse({
            'success': False,
            'error': 'Published timetables cannot be manually edited.'
        }, status=400)

    unit = CollegeUnit.objects.filter(college=college, id=unit_id).first()
    if not unit:
        return JsonResponse({
            'success': False,
            'error': 'Unit not found'
        }, status=404)

    if not TimeAppExcludedUnit.objects.filter(timetable=timetable, unit=unit).exists():
        return JsonResponse({
            'success': False,
            'error': 'Unit must be excluded before manual assignment.'
        }, status=400)

    if not unit.assigned_lecturer:
        return JsonResponse({
            'success': False,
            'error': 'Unit has no assigned lecturer.'
        }, status=400)

    context = get_study_unit_context(college, academic_year, unit.id)
    if not context:
        return JsonResponse({
            'success': False,
            'error': 'Unit is not eligible for the selected academic year.'
        }, status=400)

    time_config, _ = TimeAppTimeConfig.objects.get_or_create(college=college)
    valid_days = time_config.days or ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    valid_slots = [
        slot.get('start_time', slot.get('startTime', '08:00'))
        for slot in (time_config.time_slots or [])
    ]
    if not valid_slots:
        valid_slots = [f"{hour:02d}:00" for hour in range(8, 18)]

    if day not in valid_days or time_slot not in valid_slots:
        return JsonResponse({
            'success': False,
            'error': 'Invalid day or time slot.'
        }, status=400)

    timetable_data = timetable.timetable_data or {}
    timetable_data.setdefault(day, {}).setdefault(time_slot, [])
    slot_entries = timetable_data[day][time_slot]

    teacher_id = unit.assigned_lecturer.id
    for entry in slot_entries:
        if entry.get('teacher_id') == teacher_id:
            return JsonResponse({
                'success': False,
                'error': 'Teacher conflict for selected slot.'
            }, status=400)

    unit_course_codes = {c['course_code'] for c in context['courses']}
    existing_course_codes = build_course_conflict_set(slot_entries)
    if unit_course_codes & existing_course_codes:
        return JsonResponse({
            'success': False,
            'error': 'Course conflict for selected slot.'
        }, status=400)

    classrooms = list(TimeAppClassroom.objects.filter(college=college).order_by('name'))
    allowed_classroom_assignments = TimeAppUnitClassroom.objects.filter(
        unit=unit,
        classroom__college=college
    ).select_related('classroom')
    allowed_classrooms = [assignment.classroom for assignment in allowed_classroom_assignments] or classrooms

    occupied_classroom_ids = {entry.get('classroom_id') for entry in slot_entries if entry.get('classroom_id')}
    available_classroom = None
    for classroom in allowed_classrooms:
        if classroom.id not in occupied_classroom_ids:
            available_classroom = classroom
            break

    if not available_classroom:
        return JsonResponse({
            'success': False,
            'error': 'No available classroom for selected slot.'
        }, status=400)

    manual_assignment, created = TimeAppManualAssignment.objects.get_or_create(
        timetable=timetable,
        unit=unit,
        day=day,
        time_slot=time_slot,
        defaults={
            'classroom': available_classroom,
            'created_by': request.user
        }
    )
    if not created and manual_assignment.classroom_id != available_classroom.id:
        manual_assignment.classroom = available_classroom
        manual_assignment.created_by = request.user
        manual_assignment.save()

    primary_course = context['courses'][0] if context['courses'] else None
    manual_entry = {
        'unit_code': unit.code,
        'unit_name': unit.name,
        'teacher_id': teacher_id,
        'teacher_name': f"{unit.assigned_lecturer.first_name} {unit.assigned_lecturer.last_name}".strip() or unit.assigned_lecturer.username,
        'teacher_username': unit.assigned_lecturer.username,
        'course_code': primary_course['course_code'] if primary_course else 'N/A',
        'course_name': primary_course['course_name'] if primary_course else 'N/A',
        'courses': [{'course_code': c['course_code'], 'course_name': c['course_name']} for c in context['courses']],
        'classroom_name': available_classroom.name if available_classroom else None,
        'classroom_id': available_classroom.id if available_classroom else None,
        'year_of_study': context['year_of_study'],
        'semester': context['semester'],
        'manual': True
    }

    if not any(
        entry.get('unit_code') == unit.code and entry.get('teacher_id') == teacher_id
        for entry in slot_entries
    ):
        slot_entries.append(manual_entry)

    timetable.timetable_data = timetable_data
    timetable.days = valid_days
    timetable.time_slots = time_config.time_slots or timetable.time_slots
    timetable.save()

    from django.core.cache import cache
    cache.delete(f'timetable:{college.id}:{academic_year}:{semester}')

    return JsonResponse({
        'success': True,
        'timetable': timetable.timetable_data,
        'excluded_units': build_excluded_units_payload(timetable),
        'timetable_id': timetable.id
    })


@login_required
@college_required
@require_http_methods(["DELETE"])
def api_delete_timetable(request):
    """Delete a timetable by academic year + semester combination"""
    from django.core.cache import cache
    
    # Restrict to Registrar role only
    if not request.user.is_registrar():
        return JsonResponse({
            'success': False,
            'error': 'Only users with Registrar role can delete timetables.'
        }, status=403)
    
    try:
        college = request.user.college
        
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, AttributeError):
            return JsonResponse({
                'success': False,
                'error': 'Invalid JSON'
            }, status=400)
        
        academic_year = data.get('academic_year')
        semester = data.get('semester')
        timetable_id = data.get('timetable_id')
        
        if not academic_year or not semester:
            return JsonResponse({
                'success': False,
                'error': 'academic_year and semester are required'
            }, status=400)
        
        try:
            semester = int(semester)
        except (ValueError, TypeError):
            return JsonResponse({
                'success': False,
                'error': 'semester must be a valid integer'
            }, status=400)
        
        # Find timetable to delete
        if timetable_id:
            try:
                timetable = TimeAppTimetable.objects.get(
                    pk=timetable_id,
                    college=college,
                    academic_year=academic_year,
                    semester=semester
                )
            except TimeAppTimetable.DoesNotExist:
                return JsonResponse({
                    'success': False,
                    'error': 'Timetable not found'
                }, status=404)
        else:
            # Find by year + semester
            timetable = TimeAppTimetable.objects.filter(
                college=college,
                academic_year=academic_year,
                semester=semester
            ).first()
            
            if not timetable:
                return JsonResponse({
                    'success': False,
                    'error': 'Timetable not found'
                }, status=404)
        
        # Delete the timetable
        timetable.delete()
        
        # Invalidate cache
        cache_key = f'timetable:{college.id}:{academic_year}:{semester}'
        cache.delete(cache_key)
        
        return JsonResponse({
            'success': True,
            'message': 'Timetable deleted successfully'
        })
    
    except Exception as e:
        import traceback
        return JsonResponse({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


@login_required
@college_required
@require_http_methods(["POST"])
def api_publish_timetable(request):
    """Publish a draft timetable"""
    try:
        college = request.user.college
        
        # Get timetable ID or year/semester from request
        try:
            data = json.loads(request.body)
            timetable_id = data.get('timetable_id')
            academic_year = data.get('academic_year')
            semester = data.get('semester')
        except (json.JSONDecodeError, AttributeError):
            return JsonResponse({
                'success': False,
                'error': 'Invalid request data'
            }, status=400)
        
        # Get timetable
        if timetable_id:
            timetable = TimeAppTimetable.objects.filter(
                id=timetable_id,
                college=college,
                status='draft'
            ).first()
        elif academic_year and semester:
            try:
                semester = int(semester)
            except ValueError:
                return JsonResponse({
                    'success': False,
                    'error': 'semester must be a valid integer'
                }, status=400)
            
            timetable = TimeAppTimetable.objects.filter(
                college=college,
                academic_year=academic_year,
                semester=semester,
                status='draft'
            ).first()
        else:
            return JsonResponse({
                'success': False,
                'error': 'timetable_id or (academic_year and semester) is required'
            }, status=400)
        
        if not timetable:
            return JsonResponse({
                'success': False,
                'error': 'Draft timetable not found'
            }, status=404)
        
        # Check if a published timetable already exists for this YEAR (primary key)
        existing_published = TimeAppTimetable.objects.filter(
            college=college,
            academic_year=timetable.academic_year,
            status='published'
        ).exclude(id=timetable.id).first()
        
        if existing_published:
            return JsonResponse({
                'success': False,
                'error': f'A published timetable already exists for {timetable.academic_year}'
            }, status=400)
        
        # Update status to published
        timetable.status = 'published'
        timetable.save()
        
        # Invalidate cache for this timetable
        from django.core.cache import cache
        cache_key = f'timetable:{college.id}:{timetable.academic_year}:{timetable.semester}'
        cache.delete(cache_key)
        
        return JsonResponse({
            'success': True,
            'message': 'Timetable published successfully',
            'timetable_id': timetable.id,
            'academic_year': timetable.academic_year,
            'semester': timetable.semester,
            'status': timetable.status
        })
    
    except Exception as e:
        import traceback
        return JsonResponse({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET"])
def api_timetable_units(request):
    """Get all unique timetable units from study section (no duplicates) for the college"""
    from django.core.cache import cache
    
    try:
        college = request.user.college
        
        # Get academic year from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        
        # Cache key scoped by college and academic_year
        cache_key = f'timetable_units:{college.id}:{current_academic_year}'
        
        # Try to get from cache first
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return JsonResponse(cached_data)
        
        # Get units from study section (same logic as api_required_students)
        students_signed_in = StudentSemesterSignIn.objects.filter(
            academic_year=current_academic_year,
            student__college=college,
            student__status='active'
        ).select_related('student', 'student__course').distinct()
        
        # Track unique units by unit_id (no repetition)
        units_dict = {}  # key: unit_id, value: unit data
        
        for sign_in in students_signed_in:
            student = sign_in.student
            if not student.course:
                continue
            
            # NEW LOGIC: Resolve units using new semester resolution rules
            # Fetch units from Study Section exclusively with new semester logic
            eligible_course_units = resolve_units_for_student_new_logic(
                college, student, current_academic_year
            )
            
            # OLD LOGIC (COMMENTED - KEPT AS FALLBACK/REFERENCE):
            # course_units = CollegeCourseUnit.objects.filter(
            #     college=college,
            #     course=student.course,
            #     year_of_study=student.year_of_study,
            #     semester=student.current_semester
            # ).select_related('unit').distinct()
            
            for course_unit in eligible_course_units:
                unit = course_unit.unit
                unit_id = unit.id
                
                # Only add if not already seen (no repetition)
                if unit_id not in units_dict:
                    # Get times_per_week from TimeAppUnitConfig (default to 1 if not set)
                    try:
                        unit_config = TimeAppUnitConfig.objects.get(college=college, unit=unit)
                        times_per_week = unit_config.times_per_week
                    except TimeAppUnitConfig.DoesNotExist:
                        times_per_week = 1
                    
                    units_dict[unit_id] = {
                        'id': unit.id,
                        'code': unit.code,
                        'name': unit.name,
                        'times_per_week': times_per_week
                    }
        
        # Convert to list and sort by code
        units_data = sorted(units_dict.values(), key=lambda x: x['code'])
        
        response_data = {
            'success': True,
            'units': units_data
        }
        
        # Cache the response for 5 minutes (300 seconds)
        cache.set(cache_key, response_data, 300)
        
        return JsonResponse(response_data)
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["GET", "POST"])
def api_unit_classrooms(request):
    """Get or update unit-classroom assignments"""
    try:
        college = request.user.college
        
        if request.method == 'GET':
            # Get unit_id from query params
            unit_id = request.GET.get('unit_id')
            
            if not unit_id:
                return JsonResponse({
                    'success': False,
                    'error': 'unit_id parameter is required'
                }, status=400)
            
            # Get all classrooms for the college
            classrooms = TimeAppClassroom.objects.filter(college=college).order_by('name')
            
            # Get existing assignments for this unit
            existing_assignments = TimeAppUnitClassroom.objects.filter(
                unit_id=unit_id,
                classroom__college=college
            ).values_list('classroom_id', flat=True)
            
            classrooms_data = [
                {
                    'id': classroom.id,
                    'name': classroom.name,
                    'short_name': classroom.short_name,
                    'assigned': classroom.id in existing_assignments
                }
                for classroom in classrooms
            ]
            
            return JsonResponse({
                'success': True,
                'classrooms': classrooms_data
            })
        
        elif request.method == 'POST':
            # Update unit-classroom assignment
            data = json.loads(request.body)
            unit_id = data.get('unit_id')
            classroom_id = data.get('classroom_id')
            assigned = data.get('assigned', True)
            
            if not unit_id or not classroom_id:
                return JsonResponse({
                    'success': False,
                    'error': 'unit_id and classroom_id are required'
                }, status=400)
            
            # Verify unit and classroom belong to the college
            try:
                unit = CollegeUnit.objects.get(id=unit_id, college=college)
                classroom = TimeAppClassroom.objects.get(id=classroom_id, college=college)
            except (CollegeUnit.DoesNotExist, TimeAppClassroom.DoesNotExist):
                return JsonResponse({
                    'success': False,
                    'error': 'Unit or classroom not found'
                }, status=404)
            
            if assigned:
                # Create assignment if it doesn't exist
                TimeAppUnitClassroom.objects.get_or_create(
                    unit=unit,
                    classroom=classroom
                )
            else:
                # Remove assignment if it exists
                TimeAppUnitClassroom.objects.filter(
                    unit=unit,
                    classroom=classroom
                ).delete()
            
            return JsonResponse({
                'success': True,
                'message': 'Assignment updated successfully'
            })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@college_required
@require_http_methods(["POST"])
def api_unit_times_per_week(request):
    """Update times_per_week for a unit"""
    try:
        college = request.user.college
        data = json.loads(request.body)
        unit_id = data.get('unit_id')
        times_per_week = data.get('times_per_week')
        
        if not unit_id:
            return JsonResponse({
                'success': False,
                'error': 'unit_id is required'
            }, status=400)
        
        if times_per_week is None:
            return JsonResponse({
                'success': False,
                'error': 'times_per_week is required'
            }, status=400)
        
        try:
            times_per_week = int(times_per_week)
            if times_per_week < 1 or times_per_week > 20:
                return JsonResponse({
                    'success': False,
                    'error': 'times_per_week must be between 1 and 20'
                }, status=400)
        except (ValueError, TypeError):
            return JsonResponse({
                'success': False,
                'error': 'times_per_week must be a valid integer'
            }, status=400)
        
        # Verify unit belongs to the college
        try:
            unit = CollegeUnit.objects.get(id=unit_id, college=college)
        except CollegeUnit.DoesNotExist:
            return JsonResponse({
                'success': False,
                'error': 'Unit not found'
            }, status=404)
        
        # Get or create unit config
        unit_config, created = TimeAppUnitConfig.objects.get_or_create(
            college=college,
            unit=unit,
            defaults={'times_per_week': times_per_week}
        )
        
        if not created:
            unit_config.times_per_week = times_per_week
            unit_config.save()
        
        # Invalidate cache
        from django.core.cache import cache
        academic_year_param = request.GET.get('academic_year', '').strip()
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        cache.delete(f'timetable_units:{college.id}:{current_academic_year}')
        
        return JsonResponse({
            'success': True,
            'message': 'Times per week updated successfully',
            'times_per_week': unit_config.times_per_week
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)
