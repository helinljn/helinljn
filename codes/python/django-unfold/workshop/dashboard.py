"""回调集合：UNFOLD 字典里所有点分路径字符串都指到这里。

第 19 讲解 ``DASHBOARD_CALLBACK`` / ``ENVIRONMENT`` / ``GLOBAL_CALLBACK``
三者的调用时机与签名差异（它们**不是**同一个协议）。第 06 讲用
``report_permission_callback`` 和 ``pending_task_badge`` 解释侧边栏的
``permission`` / ``badge`` 回调。

重要：Unfold 的 ``_get_value`` 对字符串的处理是「先 ``import_string``，
成功就调用；抛 ``ImportError`` / ``ValueError`` 才把它当普通字符串返回」。
所以回调必须**可调用且签名正确**，否则会在渲染时炸掉整个请求。
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.urls import reverse_lazy
from django.utils import timezone

from .models import Task


def dashboard_callback(request: HttpRequest, context: dict[str, Any]) -> dict[str, Any]:
    """仪表盘上下文注入器。

    签名固定为 ``(request, context) -> context``。返回值会被
    ``UnfoldAdminSite.index()`` 直接用作 ``TemplateResponse`` 的 context，
    所以**必须返回 dict**（返回 None 会让 index 页崩掉）。
    """
    today = timezone.localdate()
    context.update(
        {
            "tutorial_stats": {
                "total": Task.objects.count(),
                "open": Task.objects.filter(is_done=False).count(),
                "done": Task.objects.filter(is_done=True).count(),
                "overdue": Task.objects.filter(
                    is_done=False, due_date__lt=today
                ).count(),
            },
            # card 组件需要的是 [{"title": ..., "value": ...}, ...]
            "tutorial_kpis": [
                {
                    "title": "任务总数",
                    "value": Task.objects.count(),
                    "icon": "inventory_2",
                },
                {
                    "title": "未完成",
                    "value": Task.objects.filter(is_done=False).count(),
                    "icon": "pending_actions",
                },
                {
                    "title": "已逾期",
                    "value": Task.objects.filter(
                        is_done=False, due_date__lt=today
                    ).count(),
                    "icon": "warning",
                },
            ],
            # tracker 组件需要 [{"color": "bg-...", "tooltip": "..."}, ...]
            "tutorial_tracker": [
                {
                    "color": "bg-green-500" if task.is_done else "bg-red-500",
                    "tooltip": task.title,
                }
                for task in Task.objects.order_by("id")[:30]
            ],
            # chart 组件的 data 会被 Chart.js 读取
            "tutorial_chart": {
                "labels": ["未完成", "已完成"],
                "datasets": [
                    {
                        "data": [
                            Task.objects.filter(is_done=False).count(),
                            Task.objects.filter(is_done=True).count(),
                        ],
                    }
                ],
            },
        }
    )
    return context


def environment_callback(request: HttpRequest) -> list[str]:
    """标题栏右侧的环境徽章。

    必须返回 ``[文本, 颜色]`` 两项，颜色取
    ``info | success | warning | danger | primary``。
    """
    return ["本地开发", "warning"]


def environment_title_prefix(request: HttpRequest) -> str:
    """浏览器 ``<title>`` 的前缀。返回空字符串表示不加。"""
    return "[TUT] "


def global_callback(request: HttpRequest) -> dict[str, Any]:
    """全局上下文注入器：对**每一个** admin 请求生效（含登录页）。

    与 ``DASHBOARD_CALLBACK`` 的区别：后者只在 ``index()`` 里调用。
    返回非 dict 会被 ``each_context`` 忽略，所以这里必须是 dict。
    """
    return {
        "tutorial_banner": "这是通过 UNFOLD['GLOBAL_CALLBACK'] 注入的全局提示条。",
        "tutorial_build": "unfold 0.110.1",
    }


def report_permission_callback(request: HttpRequest) -> bool:
    """侧边栏某项的可见性回调。

    ``UnfoldAdminSite._call_permission_callback`` 会把返回值与 ``True`` 比较，
    返回假值即隐藏该项。
    """
    return bool(request.user.is_staff)


def pending_task_badge(request: HttpRequest) -> int | str:
    """侧边栏徽章文本。返回 ``0`` 或空串时 Unfold 不渲染徽章。"""
    count = Task.objects.filter(is_done=False).count()
    return count if count else ""


def report_url() -> str:
    """``SITE_VIEWS`` 注册的报表页地址，供模板与文档引用。"""
    return str(reverse_lazy("admin:workshop_report"))