"""Comment 的后台配置：最小可用 ModelAdmin，用于对照。"""

from django.contrib import admin

from unfold.admin import ModelAdmin

from .inlines import CommentInline  # noqa: F401  （说明 inline 只挂在别处）
from .models import Comment


@admin.register(Comment)
class CommentAdmin(ModelAdmin):
    """一个「几乎全是 Django 默认行为」的 Unfold ModelAdmin。

    第 08 讲用它做基线：同一份配置分别继承
    ``django.contrib.admin.ModelAdmin`` 与 ``unfold.admin.ModelAdmin``，
    比较渲染结果的差异。
    """

    list_display = ("id", "task", "author", "body", "created_at")
    list_select_related = ("task", "author")
    search_fields = ("body", "task__title", "author__username")
    list_filter = ("created_at",)
    date_hierarchy = "created_at"
    list_per_page = 20