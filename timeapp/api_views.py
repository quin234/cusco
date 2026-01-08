from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Q
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from education.middleware import college_required
from education.models import CollegeCourse, CollegeUnit, CollegeCourseUnit, Student, CustomUser, College, Enrollment
from .models import TimeAppTimeConfig, TimeAppClassroom, TimeAppTimetable
import json
from collections import defaultdict


@login_required
@college_required
@require_http_methods(["GET"])
def api_courses(request):
    """Get courses whose students are active"""
    try:
        college = request.user.college
        current_academic_year = college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = college.current_semester or 1
        
        # Get courses with active students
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
            
            courses_data.append({
                'id': course.id,
                'name': course.name,
                'total_students': course.total_students,
                'semester_students': semester_students,
                'year_breakdown': year_breakdown
            })
        
        return JsonResponse({
            'success': True,
            'courses': courses_data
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
    whose current year and semester matches the unit's year and semester"""
    try:
        college = request.user.college
        current_academic_year = college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = college.current_semester or 1
        
        # Get all units that:
        # 1. Have at least one active course assigned (via CollegeCourseUnit)
        # 2. Have at least one student enrolled where student's year_of_study matches unit.year 
        #    and enrollment semester matches unit.semester
        
        from education.models import Enrollment, Student
        
        # Get units with active course assignments using the correct related name
        units_with_courses = CollegeUnit.objects.filter(
            college=college,
            course_assignments__course__students__status='active'
        ).distinct()
        
        units_data = []
        seen_units = set()
        
        for unit in units_with_courses:
            # Check if unit has at least one student enrolled where:
            # - Student's year_of_study matches unit.year
            # - Enrollment semester matches unit.semester
            # - Student is active
            matching_enrollments = Enrollment.objects.filter(
                unit=unit,
                student__college=college,
                student__status='active',
                student__year_of_study=unit.year,
                semester=unit.semester,
                academic_year=current_academic_year
            ).exists()
            
            if matching_enrollments:
                # Get all courses for this unit
                course_units = CollegeCourseUnit.objects.filter(
                    college=college,
                    unit=unit,
                    course__students__status='active'
                ).select_related('course').distinct()
                
                courses = [cu.course.name for cu in course_units if cu.course.name]
                
                if unit.id not in seen_units and courses:
                    seen_units.add(unit.id)
                    units_data.append({
                        'id': unit.id,
                        'name': unit.name,
                        'code': unit.code,
                        'courses': courses
                    })
        
        return JsonResponse({
            'success': True,
            'units': units_data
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
    """Get teachers whose units appear in the filtered units list"""
    try:
        college = request.user.college
        current_academic_year = college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = college.current_semester or 1
        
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
        
        # Get academic year, semester, and period_source from request body
        try:
            data = json.loads(request.body)
            academic_year = data.get('academic_year')
            semester = data.get('semester')
            period_source = data.get('period_source', 'course')  # Default to 'course' for backward compatibility
        except (json.JSONDecodeError, AttributeError):
            academic_year = None
            semester = None
            period_source = 'course'
        
        # Use provided values or fall back to college defaults
        current_academic_year = academic_year or college.current_academic_year or f"{timezone.now().year}/{timezone.now().year + 1}"
        current_semester = semester or college.current_semester or 1
        
        # Check if a published timetable already exists for this year/semester
        existing_published = TimeAppTimetable.objects.filter(
            college=college,
            academic_year=current_academic_year,
            semester=current_semester,
            status='published'
        ).first()
        
        if existing_published:
            return JsonResponse({
                'success': False,
                'error': f'A published timetable already exists for {current_academic_year} Semester {current_semester}. Cannot create a new draft.'
            }, status=400)
        
        # Get or create draft timetable (update if exists, create if not)
        timetable_obj, created = TimeAppTimetable.objects.get_or_create(
            college=college,
            academic_year=current_academic_year,
            semester=current_semester,
            status='draft',
            defaults={
                'timetable_data': {},
                'failed_units': [],
                'days': [],
                'time_slots': []
            }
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
        
        # Inclusion Rule 1: Only courses with active students
        courses_with_students = CollegeCourse.objects.filter(
            college=college,
            students__status='active',
            students__enrollments__academic_year=current_academic_year,
            students__enrollments__semester=current_semester
        ).distinct()
        
        # Get units that meet inclusion criteria
        # Unit must: belong to a course, have at least one student in semester, have teacher assigned
        valid_units = []
        unit_to_courses = defaultdict(list)  # Track which courses share each unit
        
        # Get all units with active course assignments
        if period_source == 'course':
            # Use year and semester from course units
            course_units_query = CollegeCourseUnit.objects.filter(
                college=college,
                course__in=courses_with_students,
                semester=current_semester
            ).select_related('unit', 'unit__assigned_lecturer', 'course')
        else:
            # Use year and semester from units themselves
            course_units_query = CollegeCourseUnit.objects.filter(
                college=college,
                course__in=courses_with_students,
                unit__semester=current_semester
            ).select_related('unit', 'unit__assigned_lecturer', 'course')
        
        # Process each course-unit relationship
        for course_unit in course_units_query:
            unit = course_unit.unit
            course = course_unit.course
            
            # Check if unit has teacher assigned
            if not unit.assigned_lecturer:
                continue
            
            # Check if unit has at least one student enrolled where:
            # - Student's year_of_study matches unit.year (when period_source is 'unit')
            #   OR matches course_unit.year_of_study (when period_source is 'course')
            # - Enrollment semester matches the appropriate source
            if period_source == 'unit':
                # Match student's year_of_study with unit.year and enrollment semester with unit.semester
                student_count = Enrollment.objects.filter(
                    unit=unit,
                    academic_year=current_academic_year,
                    semester=unit.semester,
                    student__college=college,
                    student__status='active',
                    student__year_of_study=unit.year
                ).count()
            else:
                # Match student's year_of_study with course_unit.year_of_study and enrollment semester with course_unit.semester
                student_count = Enrollment.objects.filter(
                    unit=unit,
                    academic_year=current_academic_year,
                    semester=course_unit.semester,
                    student__college=college,
                    student__status='active',
                    student__year_of_study=course_unit.year_of_study
                ).count()
            
            if student_count > 0:
                # Check if unit already added (to avoid duplicates)
                unit_exists = any(u['unit_id'] == unit.id for u in valid_units)
                if not unit_exists:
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
                        'semester': current_semester,
                        'student_count': student_count
                    })
                
                # Track all courses for this unit
                if not any(c['course_id'] == course.id for c in unit_to_courses[unit.id]):
                    unit_to_courses[unit.id].append({
                        'course_id': course.id,
                        'course_name': course.name,
                        'course_code': course.code
                    })
        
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
        day_index = 0
        time_index = 0
        
        # Sort units by priority (shared units first, then by student count)
        sorted_units = sorted(all_units, key=lambda u: (
            -len(unit_to_courses[u['unit_id']]),  # Shared units first
            -u['student_count']  # More students first
        ))
        
        for unit_data in sorted_units:
            unit_id = unit_data['unit_id']
            teacher_id = unit_data['teacher_id']
            
            # Skip if already assigned (shouldn't happen, but safety check)
            if unit_id in assigned_units:
                continue
            
            assigned = False
            attempts = 0
            max_attempts = len(days) * len(time_slots)
            
            # Try to assign starting from current day_index for even distribution
            for attempt in range(max_attempts):
                # Round-robin: cycle through days first, then times
                current_day_idx = (day_index + attempt // len(time_slots)) % len(days)
                current_time_idx = (time_index + attempt % len(time_slots)) % len(time_slots)
                
                day = days[current_day_idx]
                time_slot = time_slots[current_time_idx]
                time_key = time_slot.get('start_time', time_slot.get('startTime', '08:00'))
                
                # Check if teacher is available at this time
                if (day, time_key) in teacher_schedule[teacher_id]:
                    continue  # Teacher conflict
                
                # Check if we have available classrooms
                if classrooms:
                    # Find available classroom
                    available_classroom = None
                    for classroom in classrooms:
                        if (day, time_key) not in classroom_schedule[classroom.id]:
                            available_classroom = classroom
                            break
                    
                    if not available_classroom:
                        continue  # No available classroom
                else:
                    available_classroom = None
                
                # Check slot capacity (max units per slot = number of classrooms or 1)
                max_per_slot = len(classrooms) if classrooms else 1
                if len(timetable_data[day][time_key]) >= max_per_slot:
                    continue  # Slot full
                
                # Assign the unit
                classroom = available_classroom
                classroom_id = classroom.id if classroom else None
                classroom_name = classroom.name if classroom else None
                
                # Create entry with all courses that share this unit
                courses_list = unit_to_courses.get(unit_id, [])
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
                
                # Mark as assigned
                assigned_units.add(unit_id)
                teacher_schedule[teacher_id].add((day, time_key))
                if classroom:
                    classroom_schedule[classroom_id].add((day, time_key))
                unit_assignments[unit_id] = (day, time_key)
                
                assigned = True
                break  # Successfully assigned, move to next unit
            
            if not assigned:
                # Failed to assign - add to failed units
                reason = "No available time slot after checking all days and time slots"
                if not unit_data.get('teacher_id'):
                    reason = "Missing teacher assignment"
                elif not classrooms:
                    reason = "No classrooms configured"
                
                failed_units.append({
                    'unit_id': unit_id,
                    'unit_code': unit_data['unit_code'],
                    'unit_name': unit_data['unit_name'],
                    'teacher_name': unit_data.get('teacher_name', ''),
                    'teacher_username': unit_data.get('teacher_username', ''),
                    'course_name': unit_data.get('course_name', ''),
                    'course_code': unit_data.get('course_code', ''),
                    'reason': reason
                })
            
            # Update indices for next unit (round-robin)
            day_index = (day_index + 1) % len(days)
            if day_index == 0:
                time_index = (time_index + 1) % len(time_slots)
        
        # Save timetable to database
        timetable_obj.timetable_data = timetable_data
        timetable_obj.failed_units = failed_units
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
    """Get timetable by academic year and semester"""
    try:
        college = request.user.college
        academic_year = request.GET.get('academic_year')
        semester = request.GET.get('semester')
        
        if not academic_year or not semester:
            return JsonResponse({
                'success': False,
                'error': 'academic_year and semester are required'
            }, status=400)
        
        try:
            semester = int(semester)
        except ValueError:
            return JsonResponse({
                'success': False,
                'error': 'semester must be a valid integer'
            }, status=400)
        
        # Try to get published timetable first, then draft
        timetable = TimeAppTimetable.objects.filter(
            college=college,
            academic_year=academic_year,
            semester=semester
        ).order_by('-status').first()  # 'published' comes before 'draft' in descending order
        
        if timetable:
            return JsonResponse({
                'success': True,
                'timetable': timetable.timetable_data,
                'days': timetable.days,
                'time_slots': timetable.time_slots,
                'failed_units': timetable.failed_units,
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
        
        # Check if a published timetable already exists for this year/semester
        existing_published = TimeAppTimetable.objects.filter(
            college=college,
            academic_year=timetable.academic_year,
            semester=timetable.semester,
            status='published'
        ).exclude(id=timetable.id).first()
        
        if existing_published:
            return JsonResponse({
                'success': False,
                'error': f'A published timetable already exists for {timetable.academic_year} Semester {timetable.semester}'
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
