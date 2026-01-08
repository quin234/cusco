from django.db import models
from education.models import College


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
