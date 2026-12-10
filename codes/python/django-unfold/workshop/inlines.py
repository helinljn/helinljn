"""Inlines：分页、折叠、页签、只读字段、非关联内联。

对应讲义第 15 讲。用到的模型关系：

    Project 1 ── N Task      （TaskInline）
    Project 1 ── N Task ── N Comment  （CommentInline 挂在 Project 上是**二层**，
                                       这里为了演示改用 Task 的直系关联）
    Task    1 ── N Comment   （CommentInline）

Unfold 的 inline 相对 Django 多出的属性（unfold/admin.py::BaseInlineMixin）：

    per_page        分页，每页条数（None 表示不分页）
    show_count      是否在折叠标题上显示记录数
    collapsible     是否可折叠
    tab             是否把该 inline 放进 changeform 的独立页签
    show_title      是否显示 inline 标题
    ordering_field  拖拽排序字段
    hide_ordering_field
"""

from unfold.admin import StackedInline, TabularInline

from .models import Comment, Task


class TaskInline(TabularInline):
    """挂在 Project 上的任务列表。

    ``per_page`` 的关键实现：``ModelAdmin.get_formset_kwargs`` 会把 request 和
    per_page 塞进 formset kwargs，由 ``unfold/forms.py::PaginationFormSetMixin``
    用的 ``PaginationInlineFormSet`` 消费（读 ``request.GET`` 里的页码参数）。
    """

    model = Task
    extra = 1
    fields = ("title", "owner", "priority", "is_done", "due_date")
    autocomplete_fields = ("owner",)
    per_page = 5  # 每页 5 条 → 出现分页控件
    show_count = True  # 折叠标题显示 "5 / 12"
    collapsible = True
    tab = False  # 与字段集页签区分：这里放在主表单下方
    show_title = True
    ordering_field = None


class CommentInline(StackedInline):
    """嵌套在 Project 详情页里、并且自带独立页签的评论列表。

    ``tab = True`` 时，Unfold 会把该 inline 渲染进 changeform 顶部的页签栏，
    与 ``fieldsets`` 里带 ``"classes": ["tab"]`` 的字段集并列。
    """

    model = Comment
    extra = 0
    fields = ("author", "body", "created_at")
    readonly_fields = ("created_at",)
    autocomplete_fields = ("author",)
    per_page = 3
    show_count = True
    collapsible = True
    tab = True
    show_title = True