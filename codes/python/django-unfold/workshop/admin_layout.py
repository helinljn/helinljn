"""Project 的后台配置：布局类特性集中在这里。

对应讲义：

    第 07 讲  fieldsets 的 "tab" 键 → 字段集页签
    第 15 讲  inlines 的分页 / 折叠 / 页签
    第 16 讲  conditional_fields 与六个 ``*_template`` 注入点
    第 17 讲  list_sections（在 Comment 上演示）
    第 18 讲  change_form_datasets
"""

from django.contrib import admin
from django.db.models import Count
from django.utils.html import format_html

from unfold.admin import ModelAdmin
from unfold.decorators import display

from .admin_filters import PROJECT_LIST_FILTER
from .datasets import ProjectTaskDataset
from .forms import ProjectAdminForm
from .inlines import TaskInline
from .models import Project, ProjectStatus


@display(description="状态", label=True)
def status_badge(obj: Project) -> str:
    """``label=True`` 让返回值变成彩色标签，颜色由返回值本身决定。

    Unfold 的 ``display_for_label`` 把 ``value`` 作为 label 文本，
    并按 value 查找 ``variant`` 映射（见 unfold/utils.py::display_for_label）。
    这里直接返回 choices 的**可读名**（"进行中"），Unfold 会按名称套色。
    """
    return obj.get_status_display()


@display(description="进度")
def progress_bar(obj: Project) -> str:
    """``header`` **不是**「分组表头」，而是「头像 + 主标题 + 副标题」三元组。

    源码：unfold/utils.py::display_for_header
        if not isinstance(value, list) and not isinstance(value, tuple):
            raise UnfoldException("Display header requires list or tuple")

    然后模板 unfold/helpers/display_header.html 读取 value 的下标：
        value.0  主标题文本
        value.1  副标题文本
        value.2  圆形字母/首字母块
        value.3  图片字典 {path, as_background, width, height, squared, borderless}

    所以返回值必须是 list/tuple，不能是 HTML 字符串。
    """
    width = min(max(obj.progress, 0), 100)
    return format_html(
        '<div class="w-32 h-2 rounded-full bg-base-200 dark:bg-base-800 overflow-hidden">'
        '<div class="h-full bg-primary-600" style="width:{}%"></div></div>',
        width,
    )


@display(description="项目卡片", header=True)
def project_card(obj: Project) -> tuple:
    """``header`` 的正确用法：返回 (主标题, 副标题, 首字母, 图片字典)。

    这里不传第 4 项（图片），于是渲染成「首字母圆块 + 两行文字」。
    """
    return (
        obj.name,
        f"{obj.get_status_display()} · 预算 {obj.budget} 万",
        obj.code[:2].upper(),
        None,
    )


@display(description="任务数", ordering="task_count")
def task_count_column(obj: Project) -> int:
    """``ordering`` 让这一列可点表头排序；要求 queryset 已 annotate。

    注意命名：``get_queryset()`` 里 annotate 的名字必须与 ``ordering`` 一致。
    模型上**不要**再定义同名 property（annotate 会 setattr，无 setter 的
    property 会直接抛 AttributeError）。
    """
    return getattr(obj, "task_count", None) or obj.tasks.count()


@admin.register(Project)
class ProjectAdmin(ModelAdmin):
    # 第 14 讲：自定义 ModelForm（widget 覆盖 + clean 校验）
    form = ProjectAdminForm

    # --- 列表页 [讲 09] ------------------------------------------------
    list_display = (
        "code",
        project_card,
        status_badge,
        "budget",
        "start_date",
        progress_bar,
        task_count_column,
        "is_archived",
    )
    # ⚠ 每一项都必须在 list_display 里（Django admin.E111）。
    # 这里**故意**只列 "code"：project_card 是 @display 函数列，
    # 而 "name" 根本不在 list_display 中 —— 详见第 08 讲「被 Unfold 掩盖的检查」。
    list_display_links = ("code",)
    list_filter = PROJECT_LIST_FILTER
    search_fields = ("name", "code", "description")
    # 用 unfold 的过滤器时要打开提交按钮，否则筛选条件要等到下一次刷新才生效
    list_filter_submit = True
    # 过滤器面板改成抽屉式（默认 True）
    list_filter_sheet = True
    list_per_page = 20
    date_hierarchy = "start_date"
    list_select_related = ()
    # 列表页顶部注入自定义模板 [讲 16]
    list_before_template = "workshop/injections/list_before.html"
    list_after_template = "workshop/injections/list_after.html"

    # --- 详情页布局 [讲 07][讲 16] -------------------------------------
    # 带 "tab" class 的 fieldset 会被 unfold 渲染成字段集页签。
    fieldsets = (
        (
            "基本信息",
            {
                "classes": ["tab"],
                "fields": (
                    "code",
                    "name",
                    ("status", "is_archived"),
                    "description",
                ),
            },
        ),
        (
            "预算与进度",
            {
                "classes": ["tab"],
                "fields": (
                    ("budget", "progress"),
                    "start_date",
                    "tags",
                ),
            },
        ),
        (
            "内部备注",
            {
                "classes": ["tab"],
                # collapse 是 Django 原生支持的折叠字段集
                "description": "这里演示不可折叠页签与只读字段的组合。",
                "fields": ("task_count_readonly",),
            },
        ),
    )
    readonly_fields = ("task_count_readonly",)

    autocomplete_fields = ("tags",)

    # --- 条件字段 [讲 16] ---------------------------------------------
    # 语法：{"字段名": "Alpine.js 表达式"}
    # 模板会在字段外层渲染 x-show="<表达式>"，并在 <form> 上建立 x-data。
    # 注意：这是**模板层**的特性，属性不会被 ModelAdmin 类定义，
    # 所以 IDE 里会显示「属性不存在」，属正常现象。
    conditional_fields = {
        "description": "status == 'active'",
        "start_date": "status != 'planning'",
    }

    # --- 模板注入点 [讲 16] -------------------------------------------
    change_form_before_template = "workshop/injections/form_before.html"
    change_form_after_template = "workshop/injections/form_after.html"
    change_form_outer_before_template = "workshop/injections/form_outer_before.html"
    change_form_outer_after_template = "workshop/injections/form_outer_after.html"

    # --- 内联 [讲 15] -------------------------------------------------
    # TaskInline 是 Project 的直系子表；CommentInline 只能挂在 Task 上
    # （Comment 没有指向 Project 的外键），所以这里只放 TaskInline。
    inlines = (TaskInline,)

    # --- datasets [讲 18] ---------------------------------------------
    change_form_datasets = (ProjectTaskDataset,)

    # --- 列表行展开 sections [讲 17] ----------------------------------
    # 列表行下方可展开一块横向区域，内容是 Section 子类的 render() 结果。
    list_sections_classes = "grid-cols-1 lg:grid-cols-2"

    # --- 其他开关 [讲 08] ---------------------------------------------
    warn_unsaved_form = True
    show_add_link = True

    def get_queryset(self, request):
        # 给 task_count_column 的 ordering 提供注解，避免每行一次 COUNT。
        return super().get_queryset(request).annotate(task_count=Count("tasks"))

    @display(description="任务数（只读）")
    def task_count_readonly(self, obj: Project) -> int:
        return obj.tasks.count()

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields

    # 让 list_sections 指向我们定义好的 Section 类。
    # 用 @property 而不是类属性，是因为 sections 模块导入了本模块会用到的
    # 模型，直接顶层 import 会形成循环引用。
    @property
    def list_sections(self):
        from .sections import ProjectSummarySection, ProjectTemplateSection

        return (ProjectSummarySection, ProjectTemplateSection)