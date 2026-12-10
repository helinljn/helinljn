"""Sections：changelist 行内展开（第 17 讲）。

原理（``unfold/sections.py`` + ``templates/admin/change_list_results.html``）：

- ``ModelAdmin.list_sections`` 是**模板读取的元组**，长度 > 0 时 Unfold 会给
  每一行渲染一个展开按钮，并在该行后插入一个额外的 ``<tr>``；
- 那个 ``<tr>`` 里对每个 Section 调一次
  ``{% render_section section_class instance %}``；
- ``render_section`` 是 ``unfold.templatetags.unfold.render_section``，它做：

      section_class(context.request, instance).render()

  其中 ``section_class`` 可以直接是类，也可以是**点分路径字符串**。

所以自定义 Section 只需实现 ``render() -> str``。

两种内置基类：

    TableSection      用 fields + related_name 渲染一张表
    TemplateSection   渲染你指定的 template_name
"""

from __future__ import annotations

from typing import Any

from django.db.models import Count
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe

from unfold.sections import BaseSection, TableSection, TemplateSection

from .models import Comment, Task


class ProjectSummarySection(TableSection):
    """最省事的写法：给 ``related_name`` 和 ``fields``，Unfold 自动出表格。

    ``fields`` 里可以写：模型字段名 / 该 Section 上的方法名。
    """

    related_name = "tasks"
    verbose_name = "此项目下的任务"
    height = None  # 传数字会变成可滚动的固定高度容器
    fields = ["title", "priority", "is_done", "due_date"]

    def is_done(self, obj: Task) -> str:
        """同名方法优先于同名字段：TableSection 用 hasattr 判断。"""
        return "✅" if obj.is_done else "—"


class ProjectTemplateSection(TemplateSection):
    """完全自定义的写法：指定模板，自带 context。"""

    template_name = "workshop/sections/project_stats.html"

    def get_context_data(self, request: HttpRequest, instance) -> dict[str, Any]:
        return {
            "total": instance.tasks.count(),
            "done": instance.tasks.filter(is_done=True).count(),
            "pending": instance.tasks.filter(is_done=False).count(),
        }


class TaskCommentSection(BaseSection):
    """直接继承 BaseSection，自己拼 HTML。

    ``BaseSection.__init__(request, instance)`` 只存这两个属性，
    其余全部由 ``render()`` 决定。
    """

    def render(self) -> str:
        comments = (
            Comment.objects.filter(task=self.instance)
            .select_related("author")
            .order_by("-id")[:5]
        )
        return mark_safe(
            render_to_string(
                "workshop/sections/task_comments.html",
                {
                    "task": self.instance,
                    "comments": comments,
                    "total": Comment.objects.filter(task=self.instance).count(),
                },
                request=self.request,
            )
        )