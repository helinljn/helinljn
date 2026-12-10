"""注册入口：只做 register，不写配置。

20 讲的内容被拆到同级模块里，讲义可以直接指向「某个特性在哪个文件哪一行」：

    admin_layout.py   ProjectAdmin —— fieldset tabs / 条件字段 / 注入点 / inlines
    admin_task.py     TaskAdmin    —— @display / ordering_field / 四类 action
    admin_comment.py  CommentAdmin —— 最小基线
    admin_filters.py  过滤器类清单（被 ProjectAdmin / TaskAdmin 引用）
    admin_actions.py  dialog 表单与业务实现
    inlines.py        inline 定义
    sections.py       TableSection / TemplateSection / BaseSection
    datasets.py       BaseDataset

注意：``ProjectAdmin`` / ``TaskAdmin`` / ``CommentAdmin`` / ``WeeklyReportAdmin``
已经在各自的模块里用 ``@admin.register(...)`` 注册了，本文件**不再重复注册**
—— 重复注册会抛 ``AlreadyRegistered``。这里只负责注册剩下的 ``Tag``。
"""

from django.contrib import admin

from .models import Tag

# 下面这些 import 只为「触发模块导入 → 执行模块内的 @admin.register」。
# Flake8 之类会提示未使用，用 noqa 说明原因。
from .admin_comment import CommentAdmin  # noqa: F401
from .admin_layout import ProjectAdmin  # noqa: F401
from .admin_task import TaskAdmin, WeeklyReportAdmin  # noqa: F401


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    """``autocomplete_fields`` 的数据源。

    这里故意用 **Django 原生** ``admin.ModelAdmin`` —— 第 09 讲拿它做基线，
    对比「继承 unfold.admin.ModelAdmin」与「继承原生 ModelAdmin」在
    同一份配置下渲染出的 changelist 差异（前者有 Unfold 的表格样式，
    后者退回 Django 默认表头）。
    """

    search_fields = ("name", "description")
    list_display = ("name", "description")