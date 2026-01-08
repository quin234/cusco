"""
Timetable generation service
Automatically generates timetable entries with conflict prevention
"""
from datetime import datetime, timedelta
from django.utils import timezone
from django.db.models import Q, Count
from django.db import transaction
from education.models import CollegeCourse, CollegeCourseUnit, CollegeUnit, CustomUser, Student
from timetable.models import TimetableRun, TimetableEntry, TimetableDay, TimeSlot, Classroom
from .validation import validate_timetable_run, ValidationError
import logging
import traceback

logger = logging.getLogger(__name__)


class GenerationError(Exception):
    """Custom exception for generation errors"""
    def __init__(self, message, recommendations=None):
        self.message = message
        self.recommendations = recommendations or []
        super().__init__(self.message)


def generate_timetable(timetable_run):
    """
    Generate timetable entries for a TimetableRun.
    
    Algorithm:
    1. Validate prerequisites
    2. Get all units to schedule
    3. Get available days, time slots, and classrooms
    4. Distribute units evenly across days
    5. Assign time slots and classrooms avoiding conflicts
    6. Create TimetableEntry records
    7. Mark timetable as generated
    
    Args:
        timetable_run: TimetableRun instance
    
    Returns:
        dict: {
            'success': bool,
            'message': str,
            'entries_created': int,
            'recommendations': list (if failed)
        }
    """
    # Validate prerequisites first
    is_valid, validation_errors, recommendations = validate_timetable_run(timetable_run)
    if not is_valid:
        return {
            'success': False,
            'message': 'Validation failed. Please fix the following issues:',
            'errors': validation_errors,
            'entries_created': 0,
            'recommendations': recommendations if recommendations else validation_errors
        }
    
    try:
        with transaction.atomic():
            # Delete existing entries if regenerating
            TimetableEntry.objects.filter(timetable=timetable_run).delete()
            
            # Get units grouped by course-semester
            course_semester_groups = get_units_to_schedule_by_course_semester(timetable_run)
            
            if not course_semester_groups:
                # Determine the reason for no units
                if timetable_run.course:
                    # Check if course has active students
                    active_students = Student.objects.filter(
                        college=timetable_run.college,
                        course=timetable_run.course,
                        status='active'
                    ).count()
                    
                    if active_students == 0:
                        return {
                            'success': False,
                            'message': 'No units found to schedule.',
                            'errors': [f"Course '{timetable_run.course.name}' has no active students."],
                            'entries_created': 0,
                            'recommendations': [
                                f"Enroll active students to course '{timetable_run.course.name}' before generating timetable",
                                f"Or deactivate course '{timetable_run.course.name}' if it's no longer needed"
                            ]
                        }
                    else:
                        # Has students but no units
                        return {
                            'success': False,
                            'message': 'No units found to schedule.',
                            'errors': [f"Course '{timetable_run.course.name}' has enrolled students but no units assigned for semester {timetable_run.semester}."],
                            'entries_created': 0,
                            'recommendations': [
                                f"Assign units to course '{timetable_run.course.name}' for semester {timetable_run.semester} before generating timetable"
                            ]
                        }
                else:
                    # General timetable - check if any courses have students
                    courses_with_students = CollegeCourse.objects.filter(
                        college=timetable_run.college,
                        students__status='active'
                    ).distinct().count()
                    
                    if courses_with_students == 0:
                        return {
                            'success': False,
                            'message': 'No units found to schedule.',
                            'errors': ['No eligible courses found for timetable generation. All courses have zero active students.'],
                            'entries_created': 0,
                            'recommendations': [
                                'Enroll active students to courses before generating timetable',
                                'No eligible courses found for timetable generation'
                            ]
                        }
                    else:
                        return {
                            'success': False,
                            'message': 'No units found to schedule.',
                            'errors': ['No units found for courses with active students for the specified semester.'],
                            'entries_created': 0,
                            'recommendations': [
                                f'Assign units to courses with active students for semester {timetable_run.semester}',
                                'Ensure units have assigned lecturers'
                            ]
                        }
            
            # Get available resources
            days = list(TimetableDay.objects.all().order_by('order_index'))
            time_slots = list(TimeSlot.objects.all().order_by('start_time'))
            classrooms = list(Classroom.objects.filter(college=timetable_run.college))
            lecturers = list(CustomUser.objects.filter(
                college=timetable_run.college,
                role='lecturer',
                is_active=True
            ))
            
            if not days or not time_slots or not classrooms:
                recommendations = []
                if not days:
                    recommendations.append('Add timetable days (Monday, Tuesday, etc.)')
                if not time_slots:
                    recommendations.append('Add more time slots')
                if not classrooms:
                    recommendations.append('Add more classrooms')
                
                return {
                    'success': False,
                    'message': 'Insufficient resources for timetable generation.',
                    'errors': ['Missing required resources.'],
                    'entries_created': 0,
                    'recommendations': recommendations
                }
            
            # Pre-validate feasibility
            feasibility = validate_course_semester_feasibility(
                course_semester_groups, days, time_slots, classrooms, lecturers
            )
            
            if not feasibility['feasible']:
                recommendations = []
                for key, result in feasibility['course_semester_results'].items():
                    if not result['feasible']:
                        recommendations.append(
                            f"{result['course_name']} Semester {result['semester']}: "
                            f"{result['total_units']} units exceed available slots by {result['deficit']}. "
                            f"Bottleneck: {result['bottleneck']}"
                        )
                
                return {
                    'success': False,
                    'message': 'Feasibility validation failed. Some course-semester groups exceed capacity.',
                    'errors': ['Units exceed available slots for one or more course-semester combinations.'],
                    'entries_created': 0,
                    'recommendations': recommendations,
                    'feasibility': feasibility
                }
            
            # Pre-processing: Calculate total available slots and sort units by difficulty
            total_slots_per_week = len(days) * len(time_slots)
            total_available_slots = min(
                len(classrooms) * total_slots_per_week,
                len(lecturers) * total_slots_per_week
            )
            
            # Generate entries for each course-semester group
            entries_created = 0
            lecturer_load = {}
            classroom_usage = {}
            course_semester_summary = []
            failed_units = []  # Track units that couldn't be assigned
            assigned_units = {}  # Track units already assigned: {unit_id: entry} to share across courses
            
            # Process each course-semester group
            for key, group in course_semester_groups.items():
                course = group['course']
                semester = group['semester']
                units = group['units']
                student_count = group['student_count']
                
                # Sort units by difficulty (units without lecturers first, then by constraints)
                sorted_units = sort_units_by_difficulty(units, lecturers)
                
                # Assign all units for this course-semester
                units_assigned = 0
                units_failed = 0
                
                for unit_info in sorted_units:
                    unit = unit_info['unit']
                    lecturer = unit.assigned_lecturer
                    
                    if not lecturer:
                        # Track unit without lecturer as failed
                        failed_units.append({
                            'unit_code': unit.code,
                            'unit_name': unit.name,
                            'course_name': course.name,
                            'semester': semester,
                            'reason': 'No lecturer assigned'
                        })
                        units_failed += 1
                        continue
                    
                    # Check if this unit is already assigned (shared across courses)
                    if unit.id in assigned_units:
                        # Unit already assigned - link this course to existing entry
                        existing_entry = assigned_units[unit.id]
                        # Create a new entry for this course pointing to same slot
                        entry = TimetableEntry.objects.create(
                            timetable=timetable_run,
                            day=existing_entry.day,
                            time_slot=existing_entry.time_slot,
                            course=course,
                            unit=unit,
                            lecturer=lecturer,
                            classroom=existing_entry.classroom
                        )
                        entries_created += 1
                        units_assigned += 1
                        continue
                    
                    # Try to find available slot using round-robin approach
                    assignment = find_available_slot_greedy(
                        days=days,
                        time_slots=time_slots,
                        classrooms=classrooms,
                        lecturer=lecturer,
                        course=course,
                        lecturer_load=lecturer_load,
                        classroom_usage=classroom_usage,
                        timetable_run=timetable_run
                    )
                    
                    if not assignment:
                        # Track failed unit
                        failed_units.append({
                            'unit_code': unit.code,
                            'unit_name': unit.name,
                            'course_name': course.name,
                            'semester': semester,
                            'reason': 'No available slot (conflicts or capacity limit)'
                        })
                        units_failed += 1
                        continue
                    
                    # Create entry - ALL students in this course-semester share this entry
                    entry = TimetableEntry.objects.create(
                        timetable=timetable_run,
                        day=assignment['day'],
                        time_slot=assignment['time_slot'],
                        course=course,
                        unit=unit,
                        lecturer=lecturer,
                        classroom=assignment['classroom']
                    )
                    entries_created += 1
                    units_assigned += 1
                    
                    # Store this entry as the shared entry for this unit
                    assigned_units[unit.id] = entry
                    
                    # Update tracking
                    lecturer_load.setdefault(lecturer.id, {}).setdefault(assignment['day'].id, []).append(assignment['time_slot'].id)
                    classroom_usage.setdefault(assignment['day'].id, {}).setdefault(assignment['time_slot'].id, assignment['classroom'].id)
                
                # Track summary for this course-semester
                course_semester_summary.append({
                    'course_name': course.name,
                    'semester': semester,
                    'units_assigned': units_assigned,
                    'units_failed': units_failed,
                    'total_units': len(units),
                    'student_count': student_count
                })
            
            # Mark timetable as generated
            timetable_run.status = 'generated'
            timetable_run.generated_at = timezone.now()
            timetable_run.save()
            
            # Build timetable grid structure (days × rows)
            timetable_grid = build_timetable_grid_structure(timetable_run, days, time_slots)
            
            # Build success message with summary
            total_units_to_assign = sum(len(group['units']) for group in course_semester_groups.values())
            total_units_assigned = entries_created
            total_units_failed = len(failed_units)
            
            summary_messages = []
            for s in course_semester_summary:
                msg = f"{s['units_assigned']}/{s['total_units']} units scheduled for {s['student_count']} students in {s['course_name']}, Semester {s['semester']}"
                if s['units_failed'] > 0:
                    msg += f" ({s['units_failed']} failed)"
                summary_messages.append(msg)
            
            # Determine success status - partial success if some units failed
            if total_units_failed > 0:
                message = f'Timetable generated with partial success. Created {total_units_assigned} entries, {total_units_failed} units could not be assigned.'
                recommendations = generate_failed_units_recommendations(failed_units, days, time_slots, classrooms, lecturers)
            else:
                message = f'Timetable generated successfully. Created {total_units_assigned} entries.'
                recommendations = []
            
            return {
                'success': True,
                'message': message,
                'entries_created': entries_created,
                'total_units_to_assign': total_units_to_assign,
                'total_units_assigned': total_units_assigned,
                'total_units_failed': total_units_failed,
                'timetable_grid': timetable_grid,
                'failed_units': failed_units,
                'recommendations': recommendations,
                'course_semester_summary': course_semester_summary,
                'summary_messages': summary_messages,
                'feasibility': feasibility
            }
    
    except Exception as e:
        import traceback
        import logging
        logger = logging.getLogger(__name__)
        
        # Log the full error with traceback
        error_traceback = traceback.format_exc()
        logger.error(f"Timetable generation error: {str(e)}\n{error_traceback}")
        
        # Return detailed error information
        error_message = str(e)
        error_type = type(e).__name__
        
        return {
            'success': False,
            'message': f'Generation failed: {error_type}: {error_message}',
            'errors': [
                f'Error Type: {error_type}',
                f'Error Message: {error_message}',
                'Check server logs for full traceback details.'
            ],
            'entries_created': 0,
            'recommendations': [
                'Please review the error details above.',
                'Check that all required data is configured (days, time slots, classrooms, lecturers).',
                'Ensure units have assigned lecturers.',
                'Verify course-semester combinations have active students.'
            ],
            'error_type': error_type,
            'error_details': error_message
        }


def get_units_to_schedule_by_course_semester(timetable_run):
    """
    Get all units grouped by course-semester combinations.
    Ensures all students in the same course-semester share the same timetable.
    
    Returns:
        dict: {
            (course_id, semester): {
                'course': CollegeCourse,
                'semester': int,
                'units': [{'unit': CollegeUnit, 'course': CollegeCourse}, ...],
                'student_count': int,
                'year_of_study': int  # Most common year for this course-semester
            }
        }
    """
    from education.models import Enrollment
    
    course_semester_groups = {}
    
    if timetable_run.course:
        # Course-specific timetable
        course = timetable_run.course
        semester = timetable_run.semester
        
        # Get active students for this course-semester
        # Students are in this course-semester if:
        # - They're in the course AND
        # - Their current_semester matches OR they have enrollments for this semester
        active_students = Student.objects.filter(
            college=timetable_run.college,
            course=course,
            status='active'
        ).filter(
            Q(current_semester=semester) | 
            Q(enrollments__semester=semester, enrollments__academic_year=timetable_run.academic_year)
        ).distinct()
        
        student_count = active_students.count()
        
        if student_count == 0:
            return {}
        
        # Get most common year_of_study for this course-semester
        year_distribution = active_students.values('year_of_study').annotate(
            count=Count('id')
        ).order_by('-count')
        most_common_year = year_distribution[0]['year_of_study'] if year_distribution else 1
        
        # Get units for this course-semester
        course_units = CollegeCourseUnit.objects.filter(
            course=course,
            college=timetable_run.college,
            semester=semester
        ).select_related('unit', 'course')
        
        units = []
        for course_unit in course_units:
            if course_unit.unit.assigned_lecturer:
                units.append({
                    'unit': course_unit.unit,
                    'course': course
                })
        
        if units:
            key = (course.id, semester)
            course_semester_groups[key] = {
                'course': course,
                'semester': semester,
                'units': units,
                'student_count': student_count,
                'year_of_study': most_common_year
            }
    else:
        # General timetable - group by course-semester
        # Get all courses with active students
        courses_with_students = CollegeCourse.objects.filter(
            college=timetable_run.college,
            students__status='active'
        ).distinct()
        
        for course in courses_with_students:
            # For each course, check students in the timetable's semester
            active_students = Student.objects.filter(
                college=timetable_run.college,
                course=course,
                status='active'
            ).filter(
                Q(current_semester=timetable_run.semester) |
                Q(enrollments__semester=timetable_run.semester, 
                  enrollments__academic_year=timetable_run.academic_year)
            ).distinct()
            
            student_count = active_students.count()
            
            if student_count == 0:
                continue
            
            # Get most common year_of_study
            year_distribution = active_students.values('year_of_study').annotate(
                count=Count('id')
            ).order_by('-count')
            most_common_year = year_distribution[0]['year_of_study'] if year_distribution else 1
            
            # Get units for this course-semester
            course_units = CollegeCourseUnit.objects.filter(
                course=course,
                college=timetable_run.college,
                semester=timetable_run.semester
            ).select_related('unit', 'course')
            
            units = []
            for course_unit in course_units:
                if course_unit.unit.assigned_lecturer:
                    units.append({
                        'unit': course_unit.unit,
                        'course': course
                    })
            
            if units:
                key = (course.id, timetable_run.semester)
                course_semester_groups[key] = {
                    'course': course,
                    'semester': timetable_run.semester,
                    'units': units,
                    'student_count': student_count,
                    'year_of_study': most_common_year
                }
    
    return course_semester_groups


def get_units_to_schedule(timetable_run):
    """
    Legacy function - kept for backward compatibility.
    Returns flat list of units (not grouped by course-semester).
    
    Returns:
        list: [{'unit': CollegeUnit, 'course': CollegeCourse}, ...]
    """
    course_semester_groups = get_units_to_schedule_by_course_semester(timetable_run)
    units = []
    for group in course_semester_groups.values():
        units.extend(group['units'])
    return units


def sort_units_by_difficulty(units, lecturers):
    """
    Sort units by difficulty to place (hardest first).
    Priority:
    1. Units without lecturers (should be filtered out, but handle gracefully)
    2. Units with lecturers who have more constraints
    3. Regular units
    
    Args:
        units: List of unit info dicts
        lecturers: List of available lecturers
    
    Returns:
        list: Sorted units (hardest to place first)
    """
    def get_difficulty_score(unit_info):
        unit = unit_info['unit']
        lecturer = unit.assigned_lecturer
        
        if not lecturer:
            return 1000  # Highest priority (should be filtered)
        
        # Calculate lecturer load (if we had access to current load)
        # For now, just prioritize units with lecturers
        return 0
    
    return sorted(units, key=get_difficulty_score, reverse=True)


def distribute_units_across_days(units, days):
    """
    Distribute units evenly across available days.
    
    Args:
        units: List of unit info dicts
        days: List of TimetableDay objects
    
    Returns:
        dict: {TimetableDay: [unit_info, ...], ...}
    """
    if not days:
        return {}
    
    distribution = {day: [] for day in days}
    
    # Simple round-robin distribution
    for i, unit_info in enumerate(units):
        day_index = i % len(days)
        distribution[days[day_index]].append(unit_info)
    
    return distribution


def find_available_slot(day, time_slots, classrooms, lecturer, course, lecturer_load, classroom_usage, timetable_run):
    """
    Find an available time slot and classroom for a unit (single day version).
    Prevents:
    - Lecturer double booking
    - Classroom clashes
    - Same course overlapping
    
    Returns:
        dict: {'time_slot': TimeSlot, 'classroom': Classroom} or None
    """
    # Get lecturer's existing assignments for this day
    lecturer_slots = lecturer_load.get(lecturer.id, {}).get(day.id, [])
    
    # Try each time slot
    for time_slot in time_slots:
        # Skip if lecturer already booked at this time
        if time_slot.id in lecturer_slots:
            continue
        
        # Check for same course overlapping (prevent same course at same time)
        existing_entry = TimetableEntry.objects.filter(
            timetable=timetable_run,
            day=day,
            time_slot=time_slot,
            course=course
        ).first()
        
        if existing_entry:
            continue  # Same course already scheduled at this time
        
        # Try to find available classroom
        used_classrooms = classroom_usage.get(day.id, {}).get(time_slot.id, None)
        
        for classroom in classrooms:
            # Skip if classroom already used at this time
            if used_classrooms == classroom.id:
                continue
            
            # Check for classroom conflict in database
            existing_classroom_entry = TimetableEntry.objects.filter(
                timetable=timetable_run,
                day=day,
                time_slot=time_slot,
                classroom=classroom
            ).first()
            
            if existing_classroom_entry:
                continue  # Classroom already booked
            
            # Found available slot!
            return {
                'day': day,
                'time_slot': time_slot,
                'classroom': classroom
            }
    
    return None  # No available slot found


def find_available_slot_greedy(days, time_slots, classrooms, lecturer, course, lecturer_load, classroom_usage, timetable_run):
    """
    Find an available time slot and classroom using greedy/round-robin approach.
    Tries all days and time slots to find the best available slot.
    
    Returns:
        dict: {'day': TimetableDay, 'time_slot': TimeSlot, 'classroom': Classroom} or None
    """
    # Try each day
    for day in days:
        assignment = find_available_slot(
            day=day,
            time_slots=time_slots,
            classrooms=classrooms,
            lecturer=lecturer,
            course=course,
            lecturer_load=lecturer_load,
            classroom_usage=classroom_usage,
            timetable_run=timetable_run
        )
        if assignment:
            return assignment
    
    return None  # No available slot found across all days


def validate_course_semester_feasibility(course_semester_groups, days, time_slots, classrooms, lecturers):
    """
    Validate feasibility for each course-semester group.
    
    Formulas:
    - Total Units per Course-Semester = Sum of all units for that course-semester
    - Total Available Slots = Min(Hall Capacity, Lecturer Capacity) per week
    - Feasibility: Total Units ≤ Total Available Slots
    
    Returns:
        dict: {
            'feasible': bool,
            'course_semester_results': {
                (course_id, semester): {
                    'feasible': bool,
                    'total_units': int,
                    'available_slots': int,
                    'student_count': int,
                    'bottleneck': str,  # 'halls' or 'lecturers' or None
                    'deficit': int  # If not feasible
                }
            },
            'summary': {
                'total_course_semesters': int,
                'total_units': int,
                'total_students': int,
                'overall_feasible': bool
            }
        }
    """
    total_slots_per_week = len(days) * len(time_slots)
    hall_capacity_per_week = len(classrooms) * total_slots_per_week
    lecturer_capacity_per_week = len(lecturers) * total_slots_per_week
    available_slots_per_week = min(hall_capacity_per_week, lecturer_capacity_per_week)
    
    course_semester_results = {}
    total_units = 0
    total_students = 0
    overall_feasible = True
    
    for key, group in course_semester_groups.items():
        course = group['course']
        semester = group['semester']
        units = group['units']
        student_count = group['student_count']
        
        total_units_for_group = len(units)
        total_units += total_units_for_group
        total_students += student_count
        
        # Check feasibility for this course-semester
        feasible = total_units_for_group <= available_slots_per_week
        
        # Determine bottleneck
        bottleneck = None
        deficit = 0
        if not feasible:
            overall_feasible = False
            if total_units_for_group > lecturer_capacity_per_week:
                bottleneck = 'lecturers'
                deficit = total_units_for_group - lecturer_capacity_per_week
            elif total_units_for_group > hall_capacity_per_week:
                bottleneck = 'halls'
                deficit = total_units_for_group - hall_capacity_per_week
        
        course_semester_results[key] = {
            'feasible': feasible,
            'total_units': total_units_for_group,
            'available_slots': available_slots_per_week,
            'student_count': student_count,
            'bottleneck': bottleneck,
            'deficit': deficit,
            'course_name': course.name,
            'semester': semester
        }
    
    return {
        'feasible': overall_feasible,
        'course_semester_results': course_semester_results,
        'summary': {
            'total_course_semesters': len(course_semester_groups),
            'total_units': total_units,
            'total_students': total_students,
            'overall_feasible': overall_feasible,
            'available_slots_per_week': available_slots_per_week,
            'hall_capacity': hall_capacity_per_week,
            'lecturer_capacity': lecturer_capacity_per_week
        }
    }


def analyze_failure_reasons(units_to_schedule, days, time_slots, classrooms, lecturer_load):
    """
    Analyze why generation failed and provide recommendations.
    
    Returns:
        list: Recommendation messages
    """
    recommendations = []
    
    total_slots = len(days) * len(time_slots)
    total_units = len(units_to_schedule)
    
    if total_units > total_slots:
        recommendations.append(f"Too many units ({total_units}) for available time slots ({total_slots}). Add more time slots or reduce units.")
    
    if total_units > len(days) * len(classrooms):
        recommendations.append(f"Too many units ({total_units}) for available classrooms ({len(classrooms)}). Add more classrooms.")
    
    # Check lecturer overload
    lecturer_assignments = {}
    for lecturer_id, days_dict in lecturer_load.items():
        total = sum(len(slots) for slots in days_dict.values())
        lecturer_assignments[lecturer_id] = total
    
    overloaded_lecturers = [lid for lid, count in lecturer_assignments.items() if count > total_slots * 0.6]
    if overloaded_lecturers:
        lecturer_names = CustomUser.objects.filter(id__in=overloaded_lecturers).values_list('username', flat=True)
        recommendations.append(f"Lecturers overloaded: {', '.join(lecturer_names)}. Consider redistributing units or adding more lecturers.")
    
    if not recommendations:
        recommendations.append("Add more time slots")
        recommendations.append("Add more classrooms")
        recommendations.append("Consider scheduling some units across multiple weeks")
    
    return recommendations


def build_timetable_grid_structure(timetable_run, days, time_slots):
    """
    Build timetable grid structure for JSON response.
    Structure: days as columns, rows as lecturers/courses/halls, cells contain unit cards.
    
    Args:
        timetable_run: TimetableRun instance
        days: List of TimetableDay objects
        time_slots: List of TimeSlot objects
    
    Returns:
        dict: {
            'days': [{'id': int, 'name': str}, ...],
            'rows': {
                'lecturers': [{'id': int, 'name': str, 'cells': {day_id: [unit_cards]}}, ...],
                'courses': [{'id': int, 'name': str, 'cells': {day_id: [unit_cards]}}, ...],
                'halls': [{'id': int, 'name': str, 'cells': {day_id: [unit_cards]}}, ...]
            }
        }
    """
    from timetable.models import TimetableEntry
    
    # Get all entries for this timetable
    entries = TimetableEntry.objects.filter(
        timetable=timetable_run
    ).select_related('day', 'time_slot', 'course', 'unit', 'lecturer', 'classroom').order_by(
        'day__order_index', 'time_slot__start_time'
    )
    
    # Build days structure
    days_list = [{'id': day.id, 'name': day.name} for day in days]
    
    # Initialize rows structure
    rows = {
        'lecturers': {},
        'courses': {},
        'halls': {}
    }
    
    # Track unique units per day-time slot to avoid duplicates
    # Structure: {(day_id, time_slot_id, unit_id): {'entry': entry, 'courses': set}}
    unique_units = {}
    
    # First pass: collect unique units and their courses
    for entry in entries:
        unit_key = (entry.day.id, entry.time_slot.id, entry.unit.id)
        if unit_key not in unique_units:
            unique_units[unit_key] = {
                'entry': entry,
                'courses': set()
            }
        unique_units[unit_key]['courses'].add(entry.course.name)
    
    # Second pass: build unit cards and add to rows
    processed_cells = set()  # Track which (row_type, row_id, day_id, unit_code) we've added
    
    for unit_key, unit_data in unique_units.items():
        entry = unit_data['entry']
        courses_sharing = list(unit_data['courses'])
        
        # Build unit card data (minimal - only code visible, rest in tooltip)
        unit_card = {
            'unit_code': entry.unit.code,
            'unit_name': entry.unit.name,
            'courses': courses_sharing,  # All courses sharing this unit
            'lecturer_name': entry.lecturer.get_full_name() if entry.lecturer else 'TBA',
            'classroom_name': entry.classroom.name if entry.classroom else 'TBA',
            'time_slot_start': entry.time_slot.start_time.strftime('%H:%M'),
            'time_slot_end': entry.time_slot.end_time.strftime('%H:%M'),
            'day_id': entry.day.id,
            'day_name': entry.day.name
        }
        
        day_key = str(entry.day.id)
        
        # Add to lecturer row
        if entry.lecturer:
            lecturer_id = str(entry.lecturer.id)
            if lecturer_id not in rows['lecturers']:
                rows['lecturers'][lecturer_id] = {
                    'id': entry.lecturer.id,
                    'name': entry.lecturer.get_full_name(),
                    'cells': {str(day.id): [] for day in days}
                }
            if day_key not in rows['lecturers'][lecturer_id]['cells']:
                rows['lecturers'][lecturer_id]['cells'][day_key] = []
            # Add unit card (will be unique per unit-slot)
            rows['lecturers'][lecturer_id]['cells'][day_key].append(unit_card)
        
        # Add to course rows (for all courses sharing this unit)
        for course_name in courses_sharing:
            # Find course ID from entries
            course_entry = next((e for e in entries if e.course.name == course_name and 
                                e.day.id == entry.day.id and 
                                e.time_slot.id == entry.time_slot.id and
                                e.unit.id == entry.unit.id), None)
            if course_entry:
                course_id = str(course_entry.course.id)
                if course_id not in rows['courses']:
                    rows['courses'][course_id] = {
                        'id': course_entry.course.id,
                        'name': course_entry.course.name,
                        'cells': {str(day.id): [] for day in days}
                    }
                if day_key not in rows['courses'][course_id]['cells']:
                    rows['courses'][course_id]['cells'][day_key] = []
                # Add unit card (will be unique per unit-slot)
                rows['courses'][course_id]['cells'][day_key].append(unit_card)
        
        # Add to hall/classroom row
        if entry.classroom:
            hall_id = str(entry.classroom.id)
            if hall_id not in rows['halls']:
                rows['halls'][hall_id] = {
                    'id': entry.classroom.id,
                    'name': entry.classroom.name,
                    'cells': {str(day.id): [] for day in days}
                }
            if day_key not in rows['halls'][hall_id]['cells']:
                rows['halls'][hall_id]['cells'][day_key] = []
            # Add unit card (will be unique per unit-slot)
            rows['halls'][hall_id]['cells'][day_key].append(unit_card)
    
    # Convert rows dictionaries to lists (ensuring string keys)
    rows_serialized = {
        'lecturers': [rows['lecturers'][k] for k in sorted(rows['lecturers'].keys(), key=int)],
        'courses': [rows['courses'][k] for k in sorted(rows['courses'].keys(), key=int)],
        'halls': [rows['halls'][k] for k in sorted(rows['halls'].keys(), key=int)]
    }
    
    return {
        'days': days_list,
        'rows': rows_serialized
    }


def generate_failed_units_recommendations(failed_units, days, time_slots, classrooms, lecturers):
    """
    Generate recommendations based on failed units.
    
    Args:
        failed_units: List of failed unit dicts with unit_code, course_name, semester, reason
        days: List of TimetableDay objects
        time_slots: List of TimeSlot objects
        classrooms: List of Classroom objects
        lecturers: List of CustomUser (lecturers)
    
    Returns:
        list: Recommendation messages
    """
    recommendations = []
    
    if not failed_units:
        return recommendations
    
    # Group by reason
    no_lecturer = [u for u in failed_units if 'lecturer' in u['reason'].lower()]
    no_slot = [u for u in failed_units if 'slot' in u['reason'].lower()]
    
    if no_lecturer:
        recommendations.append(f"{len(no_lecturer)} units have no assigned lecturer. Assign lecturers to these units.")
    
    if no_slot:
        total_slots = len(days) * len(time_slots)
        total_available = min(len(classrooms) * total_slots, len(lecturers) * total_slots)
        recommendations.append(f"{len(no_slot)} units could not be assigned due to capacity limits. Consider:")
        recommendations.append(f"  - Adding more time slots (currently {len(time_slots)} slots per day)")
        recommendations.append(f"  - Adding more classrooms (currently {len(classrooms)} classrooms)")
        recommendations.append(f"  - Adding more lecturers (currently {len(lecturers)} lecturers)")
        recommendations.append(f"  - Total available slots per week: {total_available}")
    
    # Group by course-semester
    from collections import defaultdict
    by_course_semester = defaultdict(list)
    for unit in failed_units:
        key = f"{unit['course_name']} Sem {unit['semester']}"
        by_course_semester[key].append(unit)
    
    if len(by_course_semester) > 0:
        recommendations.append("Failed units by course-semester:")
        for key, units in by_course_semester.items():
            recommendations.append(f"  - {key}: {len(units)} units")
    
    return recommendations

