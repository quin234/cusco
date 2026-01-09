"""
Django management command to generate realistic but fully anonymized test data
for College ID = 2 (NOVA) with strict distribution requirements.

Requirements:
- 200 Students (evenly distributed across 20 courses = 10 per course)
- 20 Courses (all active, with fees defined)
- Units (8 or 5 units per course, evenly distributed)
- Academic Year: 2026/2027, Semester: 1
"""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from decimal import Decimal
import random
from datetime import date, datetime

from education.models import College, CollegeCourse, CollegeUnit, CollegeCourseUnit, Student, StudentSemesterSignIn, CustomUser
from accounts.models import Department, FeeItem, CourseFeeStructure


class Command(BaseCommand):
    help = 'Generate realistic anonymized test data for College ID = 2 (NOVA)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--college-id',
            type=int,
            default=2,
            help='College ID to use (default: 2)'
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force regeneration even if data exists'
        )

    def handle(self, *args, **options):
        college_id = options['college_id']
        force = options.get('force', False)
        
        self.stdout.write(self.style.SUCCESS(f'Starting test data generation for College ID = {college_id} (NOVA)'))
        
        with transaction.atomic():
            # Step 1: Get or create College
            college = self.get_or_create_college(college_id)
            
            # Step 2: Create or get Departments
            departments = self.get_or_create_departments(college)
            
            # Step 3: Create or get Fee Items
            fee_items = self.get_or_create_fee_items()
            
            # Step 4: Create 20 Courses with fees
            courses = self.create_courses(college, departments, fee_items, force)
            
            # Step 5: Create Units (8 or 5 per course)
            units = self.create_units(college, courses, force)
            
            # Step 6: Create Course-Unit relationships
            self.create_course_unit_relationships(college, courses, units)
            
            # Step 7: Create Lecturers and assign to units
            lecturers = self.create_lecturers(college, units, force)
            
            # Step 8: Create 200 Students (10 per course)
            students = self.create_students(college, courses, force)
            
            # Step 9: Create Student Semester Sign-Ins for 2026/2027, Semester 1
            self.create_student_signins(students, '2026/2027', 1)
            
            self.stdout.write(self.style.SUCCESS('\n✓ Test data generation completed successfully!'))
            self.stdout.write(f'  - Courses: {len(courses)}')
            self.stdout.write(f'  - Units: {len(units)}')
            self.stdout.write(f'  - Students: {len(students)}')
            self.stdout.write(f'  - Lecturers: {len(lecturers)}')

    def get_or_create_college(self, college_id):
        """Get or create College ID = 2 (NOVA)"""
        try:
            college = College.objects.get(id=college_id)
            self.stdout.write(f'✓ Found existing college: {college.name} (ID: {college.id})')
        except College.DoesNotExist:
            college = College.objects.create(
                id=college_id,
                name='NOVA',
                address='123 Test Street, Nairobi',
                county='Nairobi',
                email=f'novacollege{college_id}@test.edu',
                phone='+254700000000',
                principal_name='Test Principal',
                registration_status='active',
                semesters_per_year=2,
                current_academic_year='2026/2027',
                current_semester=1
            )
            self.stdout.write(f'✓ Created college: {college.name} (ID: {college.id})')
        return college

    def get_or_create_departments(self, college):
        """Create departments for the college"""
        dept_names = [
            'COMPUTER SCIENCE', 'BUSINESS ADMINISTRATION', 'EDUCATION',
            'ENGINEERING', 'HEALTH SCIENCES', 'ARTS AND HUMANITIES'
        ]
        departments = []
        for dept_name in dept_names:
            dept, created = Department.objects.get_or_create(
                college=college,
                department_name=dept_name,
                defaults={}
            )
            departments.append(dept)
            if created:
                self.stdout.write(f'  ✓ Created department: {dept_name}')
        return departments

    def get_or_create_fee_items(self):
        """Get or create standard fee items"""
        fee_item_names = [
            'Tuition Fee',
            'Registration Fee',
            'Library Fee',
            'Examination Fee',
            'Activity Fee',
            'Medical Fee',
            'ICT Fee',
            'Laboratory Fee'
        ]
        fee_items = []
        for item_name in fee_item_names:
            item, created = FeeItem.objects.get_or_create(
                name=item_name,
                defaults={'description': f'{item_name} for semester'}
            )
            fee_items.append(item)
            if created:
                self.stdout.write(f'  ✓ Created fee item: {item_name}')
        return fee_items

    def create_courses(self, college, departments, fee_items, force):
        """Create 20 courses with fees"""
        course_data = [
            ('CS101', 'BACHELOR OF COMPUTER SCIENCE', 4, 'COMPUTER SCIENCE'),
            ('CS102', 'DIPLOMA IN COMPUTER SCIENCE', 3, 'COMPUTER SCIENCE'),
            ('BA101', 'BACHELOR OF BUSINESS ADMINISTRATION', 4, 'BUSINESS ADMINISTRATION'),
            ('BA102', 'DIPLOMA IN BUSINESS ADMINISTRATION', 3, 'BUSINESS ADMINISTRATION'),
            ('BA103', 'CERTIFICATE IN BUSINESS ADMINISTRATION', 2, 'BUSINESS ADMINISTRATION'),
            ('ED101', 'BACHELOR OF EDUCATION', 4, 'EDUCATION'),
            ('ED102', 'DIPLOMA IN EDUCATION', 3, 'EDUCATION'),
            ('EN101', 'BACHELOR OF ENGINEERING', 5, 'ENGINEERING'),
            ('EN102', 'DIPLOMA IN ENGINEERING', 3, 'ENGINEERING'),
            ('HS101', 'BACHELOR OF NURSING', 4, 'HEALTH SCIENCES'),
            ('HS102', 'DIPLOMA IN NURSING', 3, 'HEALTH SCIENCES'),
            ('HS103', 'CERTIFICATE IN HEALTH', 2, 'HEALTH SCIENCES'),
            ('AH101', 'BACHELOR OF ARTS', 4, 'ARTS AND HUMANITIES'),
            ('AH102', 'DIPLOMA IN ARTS', 3, 'ARTS AND HUMANITIES'),
            ('CS103', 'BACHELOR OF INFORMATION TECHNOLOGY', 4, 'COMPUTER SCIENCE'),
            ('BA104', 'BACHELOR OF COMMERCE', 4, 'BUSINESS ADMINISTRATION'),
            ('ED103', 'BACHELOR OF EARLY CHILDHOOD EDUCATION', 4, 'EDUCATION'),
            ('EN103', 'BACHELOR OF CIVIL ENGINEERING', 5, 'ENGINEERING'),
            ('HS104', 'BACHELOR OF PUBLIC HEALTH', 4, 'HEALTH SCIENCES'),
            ('AH103', 'BACHELOR OF JOURNALISM', 4, 'ARTS AND HUMANITIES'),
        ]
        
        courses = []
        for code, name, duration, dept_name in course_data:
            if force:
                CollegeCourse.objects.filter(college=college, code=code).delete()
            
            dept = next((d for d in departments if d.department_name == dept_name), departments[0])
            
            course, created = CollegeCourse.objects.get_or_create(
                college=college,
                code=code,
                defaults={
                    'name': name,
                    'duration_years': duration,
                    'department': dept,
                    'admission_requirements': 'KCSE Mean Grade C+ or equivalent'
                }
            )
            courses.append(course)
            
            # Create fee structures for semester 1
            for fee_item in fee_items:
                # Random amounts between 5000 and 50000
                amount = Decimal(random.randint(5000, 50000))
                CourseFeeStructure.objects.update_or_create(
                    course=course,
                    fee_item=fee_item,
                    semester_number=1,
                    defaults={'amount': amount}
                )
            
            if created:
                self.stdout.write(f'  ✓ Created course: {code} - {name}')
        
        return courses

    def create_units(self, college, courses, force):
        """Create units (8 or 5 per course, evenly distributed)"""
        unit_templates = {
            'COMPUTER SCIENCE': [
                ('CS101', 'Introduction to Programming', 1, 1),
                ('CS102', 'Data Structures', 1, 2),
                ('CS201', 'Database Systems', 2, 1),
                ('CS202', 'Web Development', 2, 2),
                ('CS301', 'Software Engineering', 3, 1),
                ('CS302', 'Computer Networks', 3, 2),
                ('CS401', 'Project Management', 4, 1),
                ('CS402', 'Final Year Project', 4, 2),
            ],
            'BUSINESS': [
                ('BA101', 'Introduction to Business', 1, 1),
                ('BA102', 'Accounting Principles', 1, 2),
                ('BA201', 'Marketing Management', 2, 1),
                ('BA202', 'Financial Management', 2, 2),
                ('BA301', 'Strategic Management', 3, 1),
            ],
            'EDUCATION': [
                ('ED101', 'Introduction to Education', 1, 1),
                ('ED102', 'Educational Psychology', 1, 2),
                ('ED201', 'Curriculum Development', 2, 1),
                ('ED202', 'Teaching Methods', 2, 2),
                ('ED301', 'Educational Research', 3, 1),
                ('ED302', 'Classroom Management', 3, 2),
                ('ED401', 'Teaching Practice', 4, 1),
                ('ED402', 'Educational Assessment', 4, 2),
            ],
            'ENGINEERING': [
                ('EN101', 'Engineering Mathematics', 1, 1),
                ('EN102', 'Engineering Physics', 1, 2),
                ('EN201', 'Engineering Mechanics', 2, 1),
                ('EN202', 'Engineering Materials', 2, 2),
                ('EN301', 'Engineering Design', 3, 1),
            ],
            'HEALTH': [
                ('HS101', 'Introduction to Health Sciences', 1, 1),
                ('HS102', 'Human Anatomy', 1, 2),
                ('HS201', 'Physiology', 2, 1),
                ('HS202', 'Pharmacology', 2, 2),
                ('HS301', 'Clinical Practice', 3, 1),
                ('HS302', 'Public Health', 3, 2),
                ('HS401', 'Research Methods', 4, 1),
                ('HS402', 'Internship', 4, 2),
            ],
            'ARTS': [
                ('AH101', 'Introduction to Arts', 1, 1),
                ('AH102', 'Creative Writing', 1, 2),
                ('AH201', 'Media Studies', 2, 1),
                ('AH202', 'Communication Skills', 2, 2),
                ('AH301', 'Journalism Ethics', 3, 1),
            ],
        }
        
        all_units = []
        unit_counter = 1
        
        for course in courses:
            # Determine if course gets 8 or 5 units (alternate pattern)
            num_units = 8 if (courses.index(course) % 2 == 0) else 5
            
            # Find matching template
            template_key = None
            if 'COMPUTER' in course.name.upper() or 'IT' in course.name.upper():
                template_key = 'COMPUTER SCIENCE'
            elif 'BUSINESS' in course.name.upper() or 'COMMERCE' in course.name.upper():
                template_key = 'BUSINESS'
            elif 'EDUCATION' in course.name.upper():
                template_key = 'EDUCATION'
            elif 'ENGINEERING' in course.name.upper():
                template_key = 'ENGINEERING'
            elif 'HEALTH' in course.name.upper() or 'NURSING' in course.name.upper():
                template_key = 'HEALTH'
            else:
                template_key = 'ARTS'
            
            template = unit_templates.get(template_key, unit_templates['BUSINESS'])
            
            for i in range(num_units):
                if i < len(template):
                    unit_code, unit_name, year, semester = template[i]
                    # Ensure year doesn't exceed course duration
                    year = min(year, course.duration_years)
                else:
                    # Generate additional units if needed
                    unit_code = f"{course.code[:2]}{unit_counter:03d}"
                    unit_name = f"Unit {unit_counter} for {course.name}"
                    # Ensure year doesn't exceed course duration
                    year = ((i // 2) % course.duration_years) + 1
                    semester = (i % 2) + 1
                
                # Make unit code unique per college
                unique_code = f"{unit_code}_{college.id}_{unit_counter}"
                
                # Ensure code is unique
                counter = 1
                original_code = unique_code
                while CollegeUnit.objects.filter(college=college, code=unique_code).exists():
                    unique_code = f"{original_code}_{counter}"
                    counter += 1
                
                if force:
                    CollegeUnit.objects.filter(college=college, code=unique_code).delete()
                
                unit, created = CollegeUnit.objects.get_or_create(
                    college=college,
                    code=unique_code,
                    defaults={
                        'name': unit_name,
                        'year': year,
                        'semester': semester,
                        'course': course  # Optional direct assignment
                    }
                )
                all_units.append(unit)
                unit_counter += 1
                
                if created:
                    self.stdout.write(f'    ✓ Created unit: {unique_code} - {unit_name}')
        
        return all_units

    def create_course_unit_relationships(self, college, courses, units):
        """Create CollegeCourseUnit relationships"""
        created_count = 0
        for course in courses:
            # Get units that belong to this course (by direct assignment or code matching)
            course_units = [u for u in units if u.course == course or u.code.startswith(course.code[:2])]
            
            # Limit based on course's expected units (8 or 5)
            max_units = 8 if (courses.index(course) % 2 == 0) else 5
            course_units = course_units[:max_units]
            
            for unit in course_units:
                # Create relationship with year and semester
                _, created = CollegeCourseUnit.objects.get_or_create(
                    course=course,
                    unit=unit,
                    year_of_study=unit.year,
                    semester=unit.semester,
                    college=college,
                    defaults={}
                )
                if created:
                    created_count += 1
        
        self.stdout.write(f'  ✓ Created {created_count} course-unit relationships')

    def create_lecturers(self, college, units, force):
        """Create lecturers and assign them to units"""
        first_names = ['John', 'Jane', 'Michael', 'Sarah', 'David', 'Emily', 'Robert', 'Lisa',
                      'William', 'Jennifer', 'James', 'Mary', 'Richard', 'Patricia', 'Joseph',
                      'Nancy', 'Thomas', 'Betty', 'Daniel', 'Margaret', 'Paul', 'Dorothy',
                      'Mark', 'Sandra', 'Donald', 'Ashley', 'Steven', 'Kimberly', 'Andrew', 'Donna']
        last_names = ['Mwangi', 'Ochieng', 'Kamau', 'Wanjiku', 'Kipchoge', 'Njoroge', 'Onyango',
                     'Achieng', 'Omondi', 'Wambui', 'Kariuki', 'Njeri', 'Oloo', 'Akinyi', 'Onyango',
                     'Wanjala', 'Onyango', 'Ochieng', 'Mwangi', 'Kamau', 'Kipchoge', 'Njoroge',
                     'Achieng', 'Omondi', 'Wambui', 'Kariuki', 'Njeri', 'Oloo', 'Akinyi', 'Wanjala']
        
        # Create enough lecturers (at least one per unit)
        num_lecturers = max(30, len(units) // 3)  # At least 30, or 1 per 3 units
        lecturers = []
        
        for i in range(num_lecturers):
            first_name = random.choice(first_names)
            last_name = random.choice(last_names)
            username = f"lect.{first_name.lower()}.{last_name.lower()}.{college.id}.{i+1}"
            
            if force:
                CustomUser.objects.filter(username=username, college=college).delete()
            
            # Ensure unique username
            counter = 1
            original_username = username
            while CustomUser.objects.filter(username=username).exists():
                username = f"{original_username}{counter}"
                counter += 1
            
            lecturer, created = CustomUser.objects.get_or_create(
                username=username,
                defaults={
                    'email': f"{username}@novacollege.test",
                    'first_name': first_name,
                    'last_name': last_name,
                    'phone': f"+2547{random.randint(10000000, 99999999)}",
                    'role': 'lecturer',
                    'college': college,
                    'is_active': True
                }
            )
            lecturer.set_password('lecturer123')
            lecturer.save()
            lecturers.append(lecturer)
            
            if created:
                self.stdout.write(f'  ✓ Created lecturer: {lecturer.get_full_name()}')
        
        # Assign lecturers to units (round-robin)
        for i, unit in enumerate(units):
            lecturer = lecturers[i % len(lecturers)]
            unit.assigned_lecturer = lecturer
            unit.save()
        
        self.stdout.write(f'  ✓ Assigned lecturers to {len(units)} units')
        return lecturers

    def create_students(self, college, courses, force):
        """Create 200 students, evenly distributed across 20 courses (10 per course)"""
        first_names = ['James', 'Mary', 'John', 'Patricia', 'Robert', 'Jennifer', 'Michael', 'Linda',
                      'William', 'Elizabeth', 'David', 'Barbara', 'Richard', 'Susan', 'Joseph', 'Jessica',
                      'Thomas', 'Sarah', 'Charles', 'Karen', 'Christopher', 'Nancy', 'Daniel', 'Lisa',
                      'Matthew', 'Betty', 'Anthony', 'Margaret', 'Mark', 'Sandra', 'Donald', 'Ashley',
                      'Steven', 'Kimberly', 'Andrew', 'Donna', 'Paul', 'Emily', 'Joshua', 'Michelle',
                      'Kenneth', 'Carol', 'Kevin', 'Amanda', 'Brian', 'Melissa', 'George', 'Deborah',
                      'Timothy', 'Stephanie', 'Ronald', 'Rebecca', 'Jason', 'Sharon', 'Edward', 'Laura',
                      'Jeffrey', 'Cynthia', 'Ryan', 'Kathleen', 'Jacob', 'Amy', 'Gary', 'Angela',
                      'Nicholas', 'Brenda', 'Eric', 'Emma', 'Jonathan', 'Olivia', 'Stephen', 'Catherine',
                      'Larry', 'Christine', 'Justin', 'Samantha', 'Scott', 'Debra', 'Brandon', 'Rachel',
                      'Benjamin', 'Carolyn', 'Samuel', 'Janet', 'Frank', 'Virginia', 'Gregory', 'Maria',
                      'Raymond', 'Heather', 'Alexander', 'Diane', 'Patrick', 'Julie', 'Jack', 'Joyce',
                      'Dennis', 'Victoria', 'Jerry', 'Kelly', 'Tyler', 'Christina', 'Aaron', 'Joan',
                      'Jose', 'Evelyn', 'Adam', 'Judith', 'Henry', 'Megan', 'Nathan', 'Cheryl',
                      'Zachary', 'Andrea', 'Douglas', 'Hannah', 'Ethan', 'Jacqueline', 'Peter', 'Martha',
                      'Noah', 'Gloria', 'Mason', 'Teresa', 'Logan', 'Sara', 'Lucas', 'Janice',
                      'Oliver', 'Marie', 'Aiden', 'Julia', 'Elijah', 'Grace', 'Carter', 'Judy']
        last_names = ['Mwangi', 'Ochieng', 'Kamau', 'Wanjiku', 'Kipchoge', 'Njoroge', 'Onyango', 'Achieng',
                     'Omondi', 'Wambui', 'Kariuki', 'Njeri', 'Oloo', 'Akinyi', 'Wanjala', 'Onyango',
                     'Ochieng', 'Mwangi', 'Kamau', 'Kipchoge', 'Njoroge', 'Achieng', 'Omondi', 'Wambui',
                     'Kariuki', 'Njeri', 'Oloo', 'Akinyi', 'Wanjala', 'Onyango', 'Ochieng', 'Mwangi',
                     'Kamau', 'Kipchoge', 'Njoroge', 'Achieng', 'Omondi', 'Wambui', 'Kariuki', 'Njeri',
                     'Oloo', 'Akinyi', 'Wanjala', 'Onyango', 'Ochieng', 'Mwangi', 'Kamau', 'Kipchoge',
                     'Njoroge', 'Achieng', 'Omondi', 'Wambui', 'Kariuki', 'Njeri', 'Oloo', 'Akinyi',
                     'Wanjala', 'Onyango', 'Ochieng', 'Mwangi', 'Kamau', 'Kipchoge', 'Njoroge', 'Achieng',
                     'Omondi', 'Wambui', 'Kariuki', 'Njeri', 'Oloo', 'Akinyi', 'Wanjala', 'Onyango',
                     'Ochieng', 'Mwangi', 'Kamau', 'Kipchoge', 'Njoroge', 'Achieng', 'Omondi', 'Wambui',
                     'Kariuki', 'Njeri', 'Oloo', 'Akinyi', 'Wanjala', 'Onyango', 'Ochieng', 'Mwangi',
                     'Kamau', 'Kipchoge', 'Njoroge', 'Achieng', 'Omondi', 'Wambui', 'Kariuki', 'Njeri']
        
        students = []
        student_counter = 1
        
        # Evenly distribute 200 students across 20 courses (10 per course)
        students_per_course = 10
        
        for course in courses:
            for i in range(students_per_course):
                first_name = random.choice(first_names)
                last_name = random.choice(last_names)
                full_name = f"{first_name} {last_name}"
                admission_number = f"NOVA/{college.id}/{student_counter:04d}"
                
                # Ensure unique admission number
                counter = 1
                original_adm = admission_number
                while Student.objects.filter(college=college, admission_number=admission_number).exists():
                    admission_number = f"{original_adm}_{counter}"
                    counter += 1
                
                # Random year of study (1-4, based on course duration)
                year_of_study = random.randint(1, min(4, course.duration_years))
                gender = random.choice(['M', 'F', 'O'])
                
                # Generate date of birth (18-25 years old)
                birth_year = 2001 + random.randint(0, 7)
                birth_month = random.randint(1, 12)
                birth_day = random.randint(1, 28)
                date_of_birth = date(birth_year, birth_month, birth_day)
                
                # Generate phone number
                phone = f"+2547{random.randint(10000000, 99999999)}"
                email = f"{first_name.lower()}.{last_name.lower()}.{student_counter}@novacollege.test"
                
                if force:
                    Student.objects.filter(college=college, admission_number=admission_number).delete()
                
                student, created = Student.objects.get_or_create(
                    college=college,
                    admission_number=admission_number,
                    defaults={
                        'full_name': full_name,
                        'course': course,
                        'year_of_study': year_of_study,
                        'gender': gender,
                        'date_of_birth': date_of_birth,
                        'phone': phone,
                        'email': email,
                        'status': 'active',
                        'current_semester': 1  # Semester 1
                    }
                )
                students.append(student)
                student_counter += 1
                
                if created and student_counter % 50 == 0:
                    self.stdout.write(f'  ✓ Created {student_counter - 1} students...')
        
        self.stdout.write(f'  ✓ Created {len(students)} students total')
        return students

    def create_student_signins(self, students, academic_year, semester):
        """Create StudentSemesterSignIn records for 2026/2027, Semester 1"""
        created_count = 0
        for student in students:
            signin, created = StudentSemesterSignIn.objects.get_or_create(
                student=student,
                academic_year=academic_year,
                semester=semester,
                defaults={
                    'year_of_study_at_signin': student.year_of_study,
                    'semester_of_study_at_signin': student.current_semester or 1,
                    'next_year_of_study': student.year_of_study,
                    'next_semester': semester,
                    'is_processed': False
                }
            )
            if created:
                created_count += 1
        
        self.stdout.write(f'  ✓ Created {created_count} student semester sign-ins for {academic_year}, Semester {semester}')
