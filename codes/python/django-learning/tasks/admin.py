from django.contrib import admin

from .models import Project, Task


admin.site.site_header = 'TLBB管理后台'
admin.site.site_title = 'TLBB管理后台'
admin.site.index_title = 'TLBB管理后台'
admin.site.register(Project)


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ("title", "project", "is_done")
    list_filter = ("is_done", "project")
    search_fields = ("title", "project__name")
    list_select_related = ("project",)
