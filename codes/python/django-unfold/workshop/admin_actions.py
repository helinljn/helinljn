"""动作系统的「素材层」：dialog 表单、业务实现、Django 原生 action。

四类 ``@action`` 方法本身定义在 ``admin_task.py`` 的 ``TaskAdmin`` 类里，
因为 **@action 修饰的是方法**，只有写在 ModelAdmin 内部，``getattr(self, 名字)``
才能取到绑定方法。本模块只提供它们共用的部分。

对应讲义：

    第 12 讲  Django 原生 actions 与 Unfold actions 的区别
    第 13 讲  BaseDialogForm 的构造签名与 _form_submitted 隐藏字段
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _

from unfold.forms import BaseDialogForm

from .models import Task


# ---------------------------------------------------------------------------
# dialog 表单：第 13 讲
# ---------------------------------------------------------------------------
class ReminderDialogForm(BaseDialogForm):
    """``BaseDialogForm.__init__(self, request, object_id=None, *args, **kwargs)``。

    装饰器里的构造方式（unfold/decorators.py::action）是：

        form_class(data=request.POST or None, request=request,
                   object_id=kwargs.get("object_id"))

    子类**不要**覆盖 ``__init__`` 的签名前两个关键字参数，否则会 TypeError。
    基类还自带一个 ``_form_submitted`` 隐藏必填字段，所以自定义表单不能
    改用普通 ``forms.Form``——那样对话框提交会永远无效。
    """

    delay_days = forms.IntegerField(
        label=_("延迟天数"), min_value=1, max_value=30, initial=1
    )
    remark = forms.CharField(label=_("备注"), required=False, max_length=100)


SAMPLE_DIALOG = {
    "title": _("发送提醒"),
    "description": _("确认发送提醒邮件给任务负责人。"),
    "form_class": ReminderDialogForm,
    "form_submit_text": _("确认发送"),
}


# ---------------------------------------------------------------------------
# 业务实现（被 TaskAdmin 里的 @action 方法调用）
# ---------------------------------------------------------------------------
def mark_task_done(request: HttpRequest, object_id: int | str) -> None:
    task = Task.objects.filter(pk=object_id).first()
    if task is None:
        messages.error(request, "任务不存在。")
        return

    if task.is_done:
        messages.info(request, f"任务 #{task.pk} 已经是完成状态。")
        return

    task.is_done = True
    task.save(update_fields=["is_done"])
    messages.success(request, f"任务 #{task.pk} 已标记完成。")


def send_task_reminder(
    request: HttpRequest, object_id: int | str, *, delay_days: int, remark: str = ""
) -> None:
    """教程不引入邮件后端，只把表单内容回显成一条 message。"""
    task = Task.objects.filter(pk=object_id).first()
    if task is None:
        messages.error(request, "任务不存在。")
        return

    messages.success(
        request,
        f"已为「{task.title}」登记提醒：{delay_days} 天后发送。"
        f"备注：{remark or '（空）'}",
    )


def archive_task_record(request: HttpRequest, object_id: int | str) -> None:
    """「归档」演示实现：不建 status 字段，直接置为已完成。"""
    updated = Task.objects.filter(pk=object_id).update(is_done=True)
    if updated:
        messages.warning(request, "任务已归档（本演示仅置为已完成）。")
    else:
        messages.error(request, "任务不存在。")


def notify_after_save(request: HttpRequest, obj: Any) -> None:
    """``actions_submit_line``：保存后才触发，此时 obj 已入库。"""
    messages.info(request, f"保存后已投递通知：{obj.title}")


# ---------------------------------------------------------------------------
# Django 原生 actions：第 12 讲用来做对比
#
# 它们与 Unfold 的四类动作**互不相干**：
#   - 原生 action 走 changelist 顶部的 action 下拉框 + 复选框选择；
#   - Unfold 的 actions_list/row/detail 是独立 URL + 独立按钮。
# 两者可以在同一个 ModelAdmin 上并存。
# ---------------------------------------------------------------------------
def export_selected(modeladmin, request: HttpRequest, queryset: QuerySet) -> None:
    """返回 None → Django 重新显示 changelist，并把 messages 渲染出来。"""
    count = queryset.count()
    messages.success(request, f"已导出 {count} 条任务（演示，不产生文件）。")


export_selected.short_description = "导出所选任务"


def bulk_mark_done(modeladmin, request: HttpRequest, queryset: QuerySet) -> None:
    with transaction.atomic():
        updated = queryset.filter(is_done=False).update(is_done=True)
    messages.success(request, f"已将 {updated} 条任务标记为完成。")


bulk_mark_done.short_description = "批量标记完成"