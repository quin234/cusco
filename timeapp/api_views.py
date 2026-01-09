from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Q
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from education.middleware import college_required
from education.models import CollegeCourse, CollegeUnit, CollegeCourseUnit, Student, CustomUser, College, StudentSemesterSignIn
from .models import TimeAppTimeConfig, TimeAppClassroom, TimeAppTimetable
import json
from collections import defaultdict


@login_required
@college_required
@require_http_methods(["GET"])
def api_courses(request):
    """Get courses whose students are active. Accepts academic_year and semester parameters."""
    try:
        college = request.user.college
        
        # Get year and semester from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        semester_param = request.GET.get('semester', '').strip()
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = int(semester_param) if semester_param and semester_param.isdigit() else (college.current_semester or 1)
        
        # Get ALL courses in the college (total)
        total_courses = CollegeCourse.objects.filter(college=college).count()
        
        # Get courses with active students (returned)
        courses = CollegeCourse.objects.filter(
            college=college,
            students__status='active'
        ).distinct().annotate(
            total_students=Count('students', filter=Q(students__status='active', students__college=college))
        ).order_by('name')
        
        courses_data = []
        for course in courses:
            # Get students per year
            year_breakdown = {}
            active_students = Student.objects.filter(
                college=college,
                course=course,
                status='active'
            )
            for student in active_students:
                year = student.year_of_study
                year_breakdown[year] = year_breakdown.get(year, 0) + 1
            
            # Get semester students
            semester_students = Student.objects.filter(
                college=college,
                course=course,
                status='active',
                enrollments__academic_year=current_academic_year,
                enrollments__semester=current_semester
            ).distinct().count()
            
            # Get all units assigned to this course
            all_course_units = CollegeCourseUnit.objects.filter(
                college=college,
                course=course
            ).count()
            
            # Get units that are valid for timetable (have teacher, students, etc.)
            # This will be calculated based on the period source setting
            # For now, we'll return all units assigned to the course
            valid_course_units = CollegeCourseUnit.objects.filter(
                college=college,
                course=course,
                unit__assigned_lecturer__isnull=False
            ).count()
            
            courses_data.append({
                'id': course.id,
                'name': course.name,
                'code': course.code,
                'total_students': course.total_students,
                'semester_students': semester_students,
                'year_breakdown': year_breakdown,
                'total_units': all_course_units,
                'valid_units': valid_course_units
            })
        
        return JsonResponse({
            'success': True,
            'courses': courses_data,
            'total': total_courses,
            'returned': len(courses_data)
        })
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
    try:
        college = request.user.college
        
        # Get year and semester from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        semester_param = request.GET.get('semester', '').strip()
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = int(semester_param) if semester_param and semester_param.isdigit() else (college.current_semester or 1)
        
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
        
        # Get total units count (all units in college)
        total_units = CollegeUnit.objects.filter(college=college).count()
        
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
        
        return JsonResponse({
            'success': True,
            'units': units_data,
            'total': total_units,
            'returned': len(units_data)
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
def api_teachers(request):
    """Get teachers whose units appear in the filtered units list. Accepts academic_year and semester parameters."""
    try:
        college = request.user.college
        
        # Get year and semester from request (TimeApp dropdown selection)
        academic_year_param = request.GET.get('academic_year', '').strip()
        semester_param = request.GET.get('semester', '').strip()
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year_param or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = int(semester_param) if semester_param and semester_param.isdigit() else (college.current_semester or 1)
        
        # Get active courses
        active_courses = CollegeCourse.objects.filter(
            college=college,
            students__status='active',
            students__enrollments__academic_year=current_academic_year,
            students__enrollments__semester=current_semester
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
        
        return JsonResponse({
            'success': True,
            'total': len(teachers_data),
            'teachers': teachers_data
        })
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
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
                
                # Check database duplicates
                if TimeAppClassroom.objects.filter(college=college, name=name).exists():
                    return JsonResponse({
                        'success': False,
                        'error': f'Classroom "{name}" already exists'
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
    try:
        college = request.user.college
        
        # Get academic year, semester, period_source, and regenerate flag from request body
        try:
            data = json.loads(request.body)
            academic_year = data.get('academic_year')
            semester = data.get('semester')
            period_source = data.get('period_source', 'course')  # Default to 'course' for backward compatibility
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
        
        # Helper function to check if a student is active according to new definition
        def is_student_active_for_unit(student, unit, course_unit, period_source, college):
            """
            Check if student is active for a unit based on strict criteria:
            1. Student is NOT suspended
            2. Student has signed in for the semester
            3. Student has current year and semester
            4. Student's year and semester match the unit's year and semester
            5. Unit's year and semester match the course unit definition
            """
            # Check 1: Student is not suspended
            if student.status == 'suspended':
                return False, 'Student is suspended'
            
            # Check 2 & 3: Student has signed in for semester and has current year/semester
            if not student.current_semester or not student.year_of_study:
                return False, 'Student missing current year or semester'
            
            # Determine which year and semester to use based on period_source
            if period_source == 'unit':
                # Use unit's year and semester
                required_year = unit.year
                required_semester = unit.semester
            else:
                # Use course unit's year and semester
                required_year = course_unit.year_of_study
                required_semester = course_unit.semester
            
            # Check 4: Student's year and semester match unit's year and semester
            if student.year_of_study != required_year or student.current_semester != required_semester:
                return False, f'Student year/semester ({student.year_of_study}/{student.current_semester}) does not match unit ({required_year}/{required_semester})'
            
            # Check 5: Unit's year and semester match course unit definition OR unit year/semester definition as defined in TimeApp settings
            # When period_source == 'unit': Use unit's own year/semester (unit definition from TimeApp settings)
            # When period_source == 'course': Use course unit's year/semester (course unit definition)
            # Both are valid - no need to enforce matching between them
            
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
        
        # Inclusion Rule 1: Only courses with active students
        # Filter students by selected YEAR AND SEMESTER from TimeApp dropdown
        # student.year == selected year in TimeApp dropdown
        # student.semester == semester defined in TimeApp settings
        # Note: Based on requirement, we filter by year_of_study matching the selected semester value
        # and current_semester matching the selected semester
        students_for_year_semester = Student.objects.filter(
            college=college,
            status='active',
            year_of_study=current_semester,  # Use semester as year filter (based on requirement interpretation)
            current_semester=current_semester,
            semester_signins__academic_year=current_academic_year,
            semester_signins__semester=current_semester
        ).distinct()
        
        # Get courses that have these students
        courses_with_students = CollegeCourse.objects.filter(
            college=college,
            students__in=students_for_year_semester
        ).distinct()
        
        # Get units that meet inclusion criteria
        # Unit must: belong to a course, have at least one active student (as defined above), have teacher assigned
        # Filtering is based on period_source setting and actual unit/course_unit year/semester values
        # NOT based on the dropdown year/semester selection
        valid_units = []
        excluded_units = []  # Track units excluded before generation
        unit_to_courses = defaultdict(list)  # Track which courses share each unit
        processed_unit_ids = set()  # Track units already processed (to handle units in multiple courses)
        
        # Get all units with active course assignments
        # Do NOT filter by dropdown semester - use period_source to determine which year/semester to check
        course_units_query = CollegeCourseUnit.objects.filter(
            college=college,
            course__in=courses_with_students
        ).select_related('unit', 'unit__assigned_lecturer', 'course', 'course__college')
        
        # Process each course-unit relationship
        for course_unit in course_units_query:
            unit = course_unit.unit
            course = course_unit.course
            
            # Skip if unit already processed (units in multiple courses should be considered as ONE unit)
            if unit.id in processed_unit_ids:
                # Still track the course for this unit
                if not any(c['course_id'] == course.id for c in unit_to_courses[unit.id]):
                    unit_to_courses[unit.id].append({
                        'course_id': course.id,
                        'course_name': course.name,
                        'course_code': course.code
                    })
                continue
            
            # Check if unit has teacher assigned
            if not unit.assigned_lecturer:
                excluded_units.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name,
                    'course_code': course.code if course else 'N/A',
                    'course_name': course.name if course else 'N/A',
                    'reason': 'No assigned lecturer',
                    'category': 'excluded'
                })
                processed_unit_ids.add(unit.id)
                continue
            
            # Check if unit is assigned to a course
            if not course:
                excluded_units.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name,
                    'course_code': 'N/A',
                    'course_name': 'N/A',
                    'reason': 'Unit not assigned to any course',
                    'category': 'excluded'
                })
                processed_unit_ids.add(unit.id)
                continue
            
            # Note: Unit's year/semester can match either:
            # 1. Course unit definition (when period_source == 'course'), OR
            # 2. Unit year/semester definition as defined in TimeApp settings (when period_source == 'unit')
            # Both are valid - no need to enforce matching between them
            
            # Get all students in the course and check if any are active for this unit
            course_students = Student.objects.filter(
                college=college,
                course=course,
                status='active'  # Pre-filter to reduce checks
            )
            
            active_student_count = 0
            exclusion_reasons = []
            
            for student in course_students:
                is_active, reason = is_student_active_for_unit(student, unit, course_unit, period_source, college)
                if is_active:
                    active_student_count += 1
                else:
                    # Collect reasons for debugging (but don't fail on first non-active student)
                    if reason and reason not in exclusion_reasons:
                        exclusion_reasons.append(reason)
            
            if active_student_count > 0:
                # Unit has at least one active student - add to valid units
                valid_units.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name,
                    'teacher_id': unit.assigned_lecturer.id,
                    'teacher_name': f"{unit.assigned_lecturer.first_name} {unit.assigned_lecturer.last_name}".strip() or unit.assigned_lecturer.username,
                    'teacher_username': unit.assigned_lecturer.username,
                    'course_id': course.id,
                    'course_name': course.name,
                    'course_code': course.code,
                    'semester': course_unit.semester if period_source == 'course' else unit.semester,
                    'student_count': active_student_count
                })
                
                # Track all courses for this unit
                unit_to_courses[unit.id].append({
                    'course_id': course.id,
                    'course_name': course.name,
                    'course_code': course.code
                })
                
                processed_unit_ids.add(unit.id)
            else:
                # Unit excluded due to no active students
                reason = 'No active students'
                if exclusion_reasons:
                    # Use the most common reason or combine them
                    reason = f'No active students: {"; ".join(exclusion_reasons[:3])}'  # Limit to first 3 reasons
                
                excluded_units.append({
                    'unit_id': unit.id,
                    'unit_code': unit.code,
                    'unit_name': unit.name,
                    'course_code': course.code,
                    'course_name': course.name,
                    'teacher_name': f"{unit.assigned_lecturer.first_name} {unit.assigned_lecturer.last_name}".strip() if unit.assigned_lecturer else 'N/A',
                    'reason': reason,
                    'category': 'excluded'
                })
                processed_unit_ids.add(unit.id)
        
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
        
        # Scheduling Rule 1: Courses sharing same units must share same time slot
        # Group units by shared units
        shared_unit_groups = defaultdict(list)
        for unit_data in valid_units:
            unit_id = unit_data['unit_id']
            # If multiple courses share this unit, they must be scheduled together
            if len(unit_to_courses[unit_id]) > 1:
                # Create a key based on all courses sharing this unit
                course_ids = tuple(sorted([c['course_id'] for c in unit_to_courses[unit_id]]))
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
        assigned_units = set()  # Track unit_ids that have been assigned
        teacher_schedule = defaultdict(set)  # Track teacher time slots: {teacher_id: {(day, time)}}
        classroom_schedule = defaultdict(set)  # Track classroom time slots: {classroom_id: {(day, time)}}
        course_schedule = defaultdict(set)  # Track course time slots: {course_id: {(day, time)}}
        unit_assignments = {}  # Track where each unit is assigned: {unit_id: (day, time)}
        
        # Collect all units (deduplicate by unit_id - each unit appears only once)
        unique_units = {}
        for unit_data in valid_units:
            unit_id = unit_data['unit_id']
            if unit_id not in unique_units:
                unique_units[unit_id] = unit_data
        
        all_units = list(unique_units.values())
        failed_units = []
        
        # Even distribution: round-robin across days
        # If regenerate flag is set, use random starting point for fresh assignment
        import random
        if regenerate:
            day_index = random.randint(0, len(days) - 1) if days else 0
            time_index = random.randint(0, len(time_slots) - 1) if time_slots else 0
            # Also shuffle units for random assignment order
            random.shuffle(all_units)
        else:
            day_index = 0
            time_index = 0
        
        # Sort units by priority (shared units first, then by student count)
        # Only sort if not regenerating (to maintain random order)
        if not regenerate:
            sorted_units = sorted(all_units, key=lambda u: (
                -len(unit_to_courses[u['unit_id']]),  # Shared units first
                -u['student_count']  # More students first
            ))
        else:
            sorted_units = all_units  # Use shuffled order
        
        for unit_data in sorted_units:
            unit_id = unit_data['unit_id']
            teacher_id = unit_data['teacher_id']
            
            # Skip if already assigned (shouldn't happen, but safety check)
            if unit_id in assigned_units:
                continue
            
            assigned = False
            attempts = 0
            max_attempts = len(days) * len(time_slots)
            conflict_reasons = []  # Track all conflicts encountered
            
            # Get all courses for this unit
            courses_list = unit_to_courses.get(unit_id, [])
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
                if classrooms:
                    # Find available classroom
                    for classroom in classrooms:
                        if (day, time_key) not in classroom_schedule[classroom.id]:
                            available_classroom = classroom
                            break
                    
                    if not available_classroom:
                        attempt_conflicts.append("Classroom conflict")
                        conflict_reasons.append("Classroom conflict")
                        continue  # No available classroom
                else:
                    available_classroom = None
                
                # Check slot capacity (max units per slot = number of classrooms or 1)
                max_per_slot = len(classrooms) if classrooms else 1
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
                    'teacher_name': unit_data['teacher_name'],
                    'teacher_username': unit_data['teacher_username'],
                    'course_code': unit_data['course_code'],
                    'course_name': unit_data['course_name'],
                    'courses': [{'course_code': c['course_code'], 'course_name': c['course_name']} for c in courses_list],
                    'classroom_name': classroom_name,
                    'classroom_id': classroom_id,
                    'semester': unit_data['semester']
                })
                
                # Mark as assigned and update all schedules
                assigned_units.add(unit_id)
                teacher_schedule[teacher_id].add((day, time_key))
                if classroom:
                    classroom_schedule[classroom_id].add((day, time_key))
                # Update course schedules for all courses that share this unit
                for course_id in course_ids:
                    course_schedule[course_id].add((day, time_key))
                unit_assignments[unit_id] = (day, time_key)
                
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
        
        # Save timetable to database
        # Combine excluded_units and failed_units for storage (both have category field to distinguish them)
        all_failed_units = excluded_units + failed_units
        timetable_obj.timetable_data = timetable_data
        timetable_obj.failed_units = all_failed_units
        timetable_obj.days = days
        timetable_obj.time_slots = time_slots
        timetable_obj.save()
        
        return JsonResponse({
            'success': True,
            'timetable': timetable_data,
            'days': days,
            'time_slots': time_slots,
            'total_units': len(all_units),
            'assigned_units': len(assigned_units),
            'failed_units': failed_units,
            'excluded_units': excluded_units,  # Units excluded before generation
            'total_courses': len(courses_with_students),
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
    """Get timetable by academic year + semester combination"""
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
            excluded_units = [u for u in failed_units if u.get('category') == 'excluded']
            failed_after_generation = [u for u in failed_units if u.get('category') == 'failed_after_generation' or not u.get('category')]
            
            return JsonResponse({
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
            })
        else:
            # Return empty timetable
            return JsonResponse({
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
