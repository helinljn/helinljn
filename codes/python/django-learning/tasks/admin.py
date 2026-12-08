from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import Task


@admin.register(Task)
class TaskAdmin(ModelAdmin):
    list_display = ("title", "project", "is_done")
    list_filter = ("is_done", "project")
    search_fields = ("title", "project__name")
    list_select_related = ("project",)
