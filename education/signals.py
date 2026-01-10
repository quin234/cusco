"""
Django signals for cache invalidation
"""
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django.core.cache import cache
from .models import Student, CollegeCourse, CollegeUnit, CustomUser, Enrollment


def invalidate_dashboard_cache(college_id):
    """Invalidate dashboard cache for a specific college"""
    cache_key = f'dashboard_overview:{college_id}'
    cache.delete(cache_key)


@receiver(post_save, sender=Student)
@receiver(post_delete, sender=Student)
def invalidate_cache_on_student_change(sender, instance, **kwargs):
    """Invalidate dashboard cache when student is created, updated, or deleted"""
    if instance.college_id:
        invalidate_dashboard_cache(instance.college_id)


@receiver(post_save, sender=CollegeCourse)
@receiver(post_delete, sender=CollegeCourse)
def invalidate_cache_on_course_change(sender, instance, **kwargs):
    """Invalidate dashboard cache when course is created, updated, or deleted"""
    if instance.college_id:
        invalidate_dashboard_cache(instance.college_id)


@receiver(post_save, sender=CollegeUnit)
@receiver(post_delete, sender=CollegeUnit)
def invalidate_cache_on_unit_change(sender, instance, **kwargs):
    """Invalidate dashboard cache when unit is created, updated, or deleted"""
    if instance.college_id:
        invalidate_dashboard_cache(instance.college_id)


@receiver(post_save, sender=CustomUser)
@receiver(post_delete, sender=CustomUser)
def invalidate_cache_on_user_change(sender, instance, **kwargs):
    """Invalidate dashboard cache when user (lecturer) is created, updated, or deleted"""
    if instance.college_id and instance.role == 'lecturer':
        invalidate_dashboard_cache(instance.college_id)


@receiver(post_save, sender=Enrollment)
@receiver(post_delete, sender=Enrollment)
def invalidate_cache_on_enrollment_change(sender, instance, **kwargs):
    """Invalidate dashboard cache when enrollment is created or deleted"""
    if hasattr(instance, 'unit') and instance.unit and instance.unit.college_id:
        invalidate_dashboard_cache(instance.unit.college_id)
