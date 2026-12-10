"""Task 的后台配置：列表装饰器、四类自定义动作、数据集。

对应讲义：

    第 09 讲  @display 的 boolean / dropdown / ordering / empty_value / label
    第 08 讲  ordering_field 与 hide_ordering_field
    第 10/11 讲 高级过滤器的实际挂法
    第 12/13 讲 actions_list / actions_row / actions_detail / actions_submit_line

**关键约束**：``@action`` 修饰的函数会成为 ``inner(model_admin, request, ...)``。
只有把它定义成 **ModelAdmin 的类方法**，``getattr(self, 名字)`` 才能拿到绑定
方法；如果定义在模块顶层再塞进 ``actions_*`` 元组，Unfold 会在
``_get_instance_method`` 里抛 ``UnfoldException: Method ... does not exist``。
"""

from django.contrib import messages
from django.db.models import Count
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils import timezone

from django.contrib import admin

from unfold.admin import ModelAdmin
from unfold.decorators import action, display
from unfold.enums import ActionVariant

from .admin_actions import (
    SAMPLE_DIALOG,
    archive_task_record,
    bulk_mark_done,
    export_selected,
    mark_task_done,
    notify_after_save,
    send_task_reminder,
)
from .admin_filters import TASK_LIST_FILTER
from .datasets import ProjectReportDataset
from .inlines import CommentInline
from .models import Task, WeeklyReport


PRIORITY_LABEL_MAP = {
    "low": "default",
    "normal": "info",
    "high": "warning",
    "urgent": "danger",
}


# ---------------------------------------------------------------------------
# 模块级 @display 函数：第 09 讲
# ---------------------------------------------------------------------------
@display(description="优先级", label=PRIORITY_LABEL_MAP)
def priority_label(obj: Task) -> str:
    """``label`` 传 dict 时，value 作为 key 查**颜色变体名**，展示文本仍是 value。

    源码：unfold/utils.py::display_for_label
        if isinstance(label, dict) and value in label:
            label_type = label[value]
    变体名由 unfold/helpers/display_label.html 映射到 tailwind 类。
    """
    return obj.priority


@display(description="已完成", boolean=True)
def done_icon(obj: Task) -> bool:
    """``boolean=True`` 渲染成图标而非文字（unfold.utils._boolean_icon）。"""
    return obj.is_done


@display(description="截止", empty_value="未设置", ordering="due_date")
def due_column(obj: Task) -> str:
    """``empty_value`` 定制 None 的占位文本；``ordering`` 让表头可点击排序。"""
    if obj.due_date is None:
        return None

    delta = (obj.due_date - timezone.localdate()).days
    return f"{obj.due_date}（{delta:+d} 天）"


@display(description="快捷入口", dropdown=True)
def quick_actions(obj: Task) -> dict:
    """``dropdown=True`` 时返回值必须是 ``{"title": ..., "items": [...]}``。

    渲染模板：unfold/helpers/display_dropdown.html。模板读取的是
    ``value.title`` / ``value.items``，``items`` 里每一项才是 ``title``/``link``。
    直接返回 list 时模板会渲染出一个空单元格。
    """
    return {
        "title": "快捷入口",
        "items": [
            {
                "title": "查看项目",
                "link": (
                    f"/admin/workshop/project/{obj.project_id}/change/"
                    if obj.project_id
                    else "/admin/workshop/project/"
                ),
            },
            {
                "title": "查看评论",
                "link": f"/admin/workshop/comment/?task__id__exact={obj.pk}",
            },
        ],
    }


@admin.register(Task)
class TaskAdmin(ModelAdmin):
    # --- 列表页 [讲 09] ------------------------------------------------
    list_display = (
        "title",
        "project",
        "owner",
        priority_label,
        done_icon,
        due_column,
        "estimate_hours",
        quick_actions,
        "is_done",  # list_editable 要求字段必须在 list_display 中
    )
    list_display_links = ("title",)
    # list_editable 的字段必须同时出现在 list_display 里（Django admin.E122）。
    # 这里把 is_done 显式列进 list_display，不再依赖 done_icon 的图标。
    list_editable = ("is_done",)
    list_filter = TASK_LIST_FILTER
    list_filter_submit = True
    list_filter_sheet = True
    search_fields = ("title", "notes", "project__name", "owner__username")
    autocomplete_fields = ("project", "owner")
    list_select_related = ("project", "owner")
    list_per_page = 25
    date_hierarchy = "created_at"

    # --- 拖拽排序 [讲 08] ---------------------------------------------
    # 本模型没有专门的排序列，因此保持 None；讲义给完整写法与注意事项：
    #   ordering_field = "sort_order"   # 必须是可编辑的整数/浮点字段
    #   hide_ordering_field = True      # 隐藏该列但仍渲染拖拽手柄
    ordering_field = None

    # --- Django 原生 actions [讲 12] ----------------------------------
    actions = (bulk_mark_done, export_selected)

    # --- Unfold 四类动作 [讲 12][讲 13] -------------------------------
    actions_list = (
        "export_selected_unfold",  # 与原生同名会冲突？第 12 讲解释为什么分开
        {
            "title": "批量工具",
            "icon": "playlist_add_check",
            "variant": "primary",
            "items": ("bulk_mark_done_unfold", "export_selected_unfold"),
        },
    )
    actions_row = ("mark_done",)
    actions_detail = (
        "send_reminder",
        {
            "title": "危险操作",
            "icon": "dangerous",
            "variant": "danger",
            "items": ("archive_task",),
        },
    )
    actions_submit_line = ("save_and_notify",)

    # --- 注入点 [讲 16] -----------------------------------------------
    change_form_before_template = "workshop/injections/form_before.html"
    change_form_after_template = "workshop/injections/form_after.html"

    # --- 条件字段 [讲 16] ---------------------------------------------
    conditional_fields = {
        "notes": "priority == 'urgent'",
        "estimate_hours": "priority != 'low'",
    }

    # --- inline [讲 15] -----------------------------------------------
    inlines = (CommentInline,)

    # --- datasets [讲 18] ---------------------------------------------
    change_form_datasets = (ProjectReportDataset,)

    # --- 列表行展开 [讲 17] -------------------------------------------
    # 注意：这是**模板读取的鸭子类型属性**，ModelAdmin 类上没有定义它。
    # 写成 @property 是因为 Section 类需要延迟导入（避免循环引用）。
    @property
    def list_sections(self):
        from .sections import TaskCommentSection

        return (TaskCommentSection,)

    list_sections_classes = "grid-cols-1"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("project", "owner")
            .annotate(comment_total=Count("comments"))
        )

    # ==================================================================
    # 四类动作：写成实例方法，@action 才能被 getattr 找到 [讲 12]
    # ==================================================================
    @action(
        description="标记完成",
        url_path="mark-done",
        icon="task_alt",
        variant=ActionVariant.SUCCESS,
        permissions=["change"],
    )
    def mark_done(self, request: HttpRequest, object_id: str) -> HttpResponseRedirect:
        """``actions_row``：列表每一行右侧的按钮。"""
        mark_task_done(request, object_id)
        return HttpResponseRedirect(
            request.META.get("HTTP_REFERER")
            or reverse("admin:workshop_task_changelist")
        )

    @action(
        description="发送提醒",
        url_path="send-reminder",
        icon="notifications",
        variant=ActionVariant.WARNING,
        permissions=["change"],
        dialog=SAMPLE_DIALOG,
    )
    def send_reminder(self, request, form, object_id) -> HttpResponseRedirect:
        """``actions_detail`` + dialog。

        有 ``dialog`` 时，装饰器会先构造并校验表单：
          - 表单无效 → 直接渲染 ``unfold/helpers/dialog.html``（GET 也走这条路）
          - 表单有效 → 才调用本方法

        ⚠ 参数顺序是本讲最容易踩的坑。装饰器内层是：

            return func(model_admin, request, form, *args, **kwargs)

        ``form`` 是**第 3 个位置参数**，而 ``object_id`` 来自 URL 捕获，
        通过 ``**kwargs`` 传入。因此方法签名必须是
        ``(self, request, form, object_id)``。
        写成 ``(self, request, object_id, form)`` 会得到
        ``TypeError: got multiple values for argument 'object_id'``。
        """
        send_task_reminder(
            request,
            object_id,
            delay_days=form.cleaned_data["delay_days"],
            remark=form.cleaned_data["remark"],
        )
        return HttpResponseRedirect(
            reverse("admin:workshop_task_change", args=[object_id])
        )

    @action(
        description="归档任务",
        url_path="archive",
        icon="archive",
        variant=ActionVariant.DANGER,
        permissions=["delete"],
    )
    def archive_task(self, request: HttpRequest, object_id: str) -> HttpResponseRedirect:
        """``actions_detail`` 下拉里的危险动作。"""
        archive_task_record(request, object_id)
        return HttpResponseRedirect(reverse("admin:workshop_task_changelist"))

    @action(
        description="保存并通知",
        url_path="save-and-notify",
        icon="send",
        variant=ActionVariant.DEFAULT,
    )
    def save_and_notify(self, request: HttpRequest, obj=None) -> None:
        """``actions_submit_line``：由 ``save_model()`` 在保存后调用。

        返回值被忽略（见 mixins/action_model_admin.py::save_model），
        所以这里不能靠 redirect 控制流程。
        """
        notify_after_save(request, obj)

    @action(
        description="导出所选",
        url_path="export",
        icon="download",
        variant=ActionVariant.DEFAULT,
        permissions=["view"],
    )
    def export_selected_unfold(self, request: HttpRequest) -> HttpResponse:
        """``actions_list``：不需要先勾选记录，自己决定导出范围。

        与 Django 原生 action（需要 queryset）的差别是：
        这里拿到的是整个 request，没有 queryset 参数。
        """
        messages.success(
            request, f"已导出全部 {Task.objects.count()} 条任务（演示）。"
        )
        return HttpResponseRedirect(reverse("admin:workshop_task_changelist"))

    @action(
        description="批量完成",
        url_path="bulk-done",
        icon="done_all",
        variant=ActionVariant.PRIMARY,
        permissions=["change"],
    )
    def bulk_mark_done_unfold(self, request: HttpRequest) -> HttpResponse:
        updated = Task.objects.filter(is_done=False).update(is_done=True)
        messages.success(request, f"已将 {updated} 条任务标记为完成。")
        return HttpResponseRedirect(reverse("admin:workshop_task_changelist"))


@admin.register(WeeklyReport)
class WeeklyReportAdmin(ModelAdmin):
    """第二个业务模型：验证 Unfold 的 ModelAdmin 在多个模型上一致生效。"""

    list_display = ("project", "week_start", "summary")
    list_filter = ("project",)
    search_fields = ("summary", "project__name", "project__code")
    autocomplete_fields = ("project",)
    list_select_related = ("project",)