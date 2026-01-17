from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.conf import settings
from education.models import College, CollegeUnit


class TimeAppTimeConfig(models.Model):
    """College-specific time configuration for Time App"""
    college = models.OneToOneField(College, on_delete=models.CASCADE, related_name='timeapp_time_config')
    days = models.JSONField(default=list, help_text="List of day names (e.g., ['Monday', 'Tuesday'])")
    time_slots = models.JSONField(default=list, help_text="List of time slot configs with start_time, end_time, interval")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'timeapp_time_config'
        verbose_name = 'Time App Time Configuration'
        verbose_name_plural = 'Time App Time Configurations'
    
    def __str__(self):
        return f"{self.college.name} - Time Config"


class TimeAppClassroom(models.Model):
    """Classrooms for Time App - extends the base Classroom with short_name"""
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name='timeapp_classrooms')
    name = models.CharField(max_length=100, help_text="Classroom name (e.g., Room 101, Lab A)")
    short_name = models.CharField(max_length=50, help_text="Short name or alias (e.g., R101, LAB-A)")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'timeapp_classrooms'
        ordering = ['name']
        unique_together = [['college', 'name']]
        indexes = [
            models.Index(fields=['college', 'name']),
        ]
        verbose_name = 'Time App Classroom'
        verbose_name_plural = 'Time App Classrooms'
    
    def __str__(self):
        return f"{self.college.name} - {self.name} ({self.short_name})"


class TimeAppTimetable(models.Model):
    """Stored timetables for Time App"""
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('published', 'Published'),
    ]
    
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name='timeapp_timetables')
    academic_year = models.CharField(max_length=20, help_text="Academic year (e.g., 2024/2025)")
    semester = models.IntegerField(validators=[MinValueValidator(1), MaxValueValidator(12)], help_text="Semester number")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft', help_text="Timetable status")
    timetable_data = models.JSONField(default=dict, help_text="Generated timetable data (days, time slots, assignments)")
    failed_units = models.JSONField(default=list, help_text="List of units that failed to be assigned")
    days = models.JSONField(default=list, help_text="Days used in this timetable")
    time_slots = models.JSONField(default=list, help_text="Time slots used in this timetable")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'timeapp_timetables'
        ordering = ['-academic_year', '-semester', '-created_at']
        # Allow one draft and one published per year/semester
        constraints = [
            models.UniqueConstraint(
                fields=['college', 'academic_year', 'semester', 'status'],
                name='unique_timetable_per_year_semester_status'
            )
        ]
        indexes = [
            models.Index(fields=['college', 'academic_year', 'semester']),
            models.Index(fields=['college', 'status']),
        ]
        verbose_name = 'Time App Timetable'
        verbose_name_plural = 'Time App Timetables'
    
    def __str__(self):
        return f"{self.college.name} - {self.academic_year} Sem {self.semester} ({self.get_status_display()})"


class TimeAppUnitConfig(models.Model):
    """Configuration for units in TimeApp - stores times per week for timetable generation"""
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name='timeapp_unit_configs')
    unit = models.ForeignKey(CollegeUnit, on_delete=models.CASCADE, related_name='timeapp_configs')
    times_per_week = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Number of times this unit should appear in the timetable per week"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'timeapp_unit_configs'
        unique_together = [['college', 'unit']]
        indexes = [
            models.Index(fields=['college', 'unit']),
        ]
        verbose_name = 'Time App Unit Configuration'
        verbose_name_plural = 'Time App Unit Configurations'
    
    def __str__(self):
        return f"{self.college.name} - {self.unit.code} ({self.times_per_week}x/week)"


class TimeAppUnitClassroom(models.Model):
    """Many-to-many relationship between units and classrooms"""
    unit = models.ForeignKey(CollegeUnit, on_delete=models.CASCADE, related_name='timeapp_classroom_assignments')
    classroom = models.ForeignKey(TimeAppClassroom, on_delete=models.CASCADE, related_name='timeapp_unit_assignments')
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        db_table = 'timeapp_unit_classrooms'
        unique_together = [['unit', 'classroom']]
        indexes = [
            models.Index(fields=['unit']),
            models.Index(fields=['classroom']),
        ]
        verbose_name = 'Time App Unit Classroom Assignment'
        verbose_name_plural = 'Time App Unit Classroom Assignments'
    
    def __str__(self):
        return f"{self.unit.code} - {self.classroom.name}"


class TimeAppExcludedUnit(models.Model):
    """Units manually excluded before timetable generation"""
    timetable = models.ForeignKey(TimeAppTimetable, on_delete=models.CASCADE, related_name='excluded_units')
    unit = models.ForeignKey(CollegeUnit, on_delete=models.CASCADE, related_name='timeapp_exclusions')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        db_table = 'timeapp_excluded_units'
        unique_together = [['timetable', 'unit']]
        indexes = [
            models.Index(fields=['timetable', 'unit']),
        ]
        verbose_name = 'Time App Excluded Unit'
        verbose_name_plural = 'Time App Excluded Units'
    
    def __str__(self):
        return f"{self.timetable} - {self.unit.code} (Excluded)"


class TimeAppManualAssignment(models.Model):
    """Manual assignments of units to timetable slots"""
    timetable = models.ForeignKey(TimeAppTimetable, on_delete=models.CASCADE, related_name='manual_assignments')
    unit = models.ForeignKey(CollegeUnit, on_delete=models.CASCADE, related_name='timeapp_manual_assignments')
    day = models.CharField(max_length=20)
    time_slot = models.CharField(max_length=20)
    classroom = models.ForeignKey(TimeAppClassroom, on_delete=models.SET_NULL, null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'timeapp_manual_assignments'
        indexes = [
            models.Index(fields=['timetable', 'day', 'time_slot']),
            models.Index(fields=['timetable', 'unit']),
        ]
        verbose_name = 'Time App Manual Assignment'
        verbose_name_plural = 'Time App Manual Assignments'
    
    def __str__(self):
        return f"{self.timetable} - {self.unit.code} @ {self.day} {self.time_slot}"
