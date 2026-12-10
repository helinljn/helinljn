"""自定义组件：``register_component`` + ``BaseComponent``（第 19 讲 4.4 节）。

Unfold 的 ``{% component %}`` 标签默认只是 ``{% include %}`` 的增强版 ——
它渲染一个模板，并把 ``with`` 传进去的变量塞进 context。**没有任何计算能力**。

想在渲染前算点什么（比如把 queryset 聚合成图表数据），就要用
``component_class=`` 参数指向一个 ``BaseComponent`` 子类：

    {% component "unfold/components/card.html"
       with component_class="TaskKpiComponent" %}{% endcomponent %}

调用链（``unfold/templatetags/unfold.py::RenderComponentNode.render``）：

    if "component_class" in values:
        values = ComponentRegistry.create_instance(
            values["component_class"], request=request
        ).get_context_data(**values)

注意两个细节：

1. ``create_instance`` 只把 ``request=`` 传给**构造函数**；
   ``with`` 里的其他变量是传给 ``get_context_data(**values)`` 的。
   所以构造函数签名必须是 ``(self, request)``。
2. ``get_context_data`` 的**返回值**会成为模板 context，
   而不是原样返回 ``kwargs`` —— 你可以增删改。

对应讲义：第 19 讲 4.4 节。
"""

from __future__ import annotations

from typing import Any

from django.db.models import Count, Q
from django.http import HttpRequest

from unfold.components import BaseComponent, register_component

from .models import Project, Task


@register_component
class TaskKpiComponent(BaseComponent):
    """把任务的聚合结果算好，再交给 ``card.html`` 渲染。

    模板里这样用：

        {% component "unfold/components/card.html"
           with component_class="TaskKpiComponent"
                title="任务总览" icon="checklist" %}{% endcomponent %}

    ``card.html`` 会把 ``children`` 放在卡片正文里，所以这里额外
    提供了一个 ``summary`` 变量，模板侧再用 ``{{ summary }}`` 取。
    """

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        # kwargs 里是 with 传进来的全部变量（含 component_class 本身）
        total = Task.objects.count()
        done = Task.objects.filter(is_done=True).count()

        kwargs.update(
            {
                "summary": f"{done} / {total} 已完成",
                "total": total,
                "done": done,
                "open": total - done,
                # 百分比留一位小数，避免模板里做算术（Django 模板不支持整除）
                "percent": round(done * 100 / total, 1) if total else 0.0,
            }
        )
        return kwargs


@register_component
class ProjectBreakdownComponent(BaseComponent):
    """演示"组件可以读 request"：只统计当前用户有权看的项目。

    这是 ``BaseComponent`` 相对 ``{% include %}`` 的核心优势 ——
    它拿得到 ``request``，因此能做权限相关的计算。
    """

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        queryset = Project.objects.annotate(
            task_total=Count("tasks", filter=Q(tasks__is_done=False))
        ).order_by("-task_total")

        # 非超管只显示前 3 个（演示权限差异，不代表真实业务规则）
        limit = None if self.request.user.is_superuser else 3

        kwargs.update(
            {
                "projects": list(queryset[:limit] if limit else queryset),
                "limited": limit is not None,
            }
        )
        return kwargs


def build_dashboard_summary(request: HttpRequest) -> dict[str, Any]:
    """不用组件、纯回调的等价写法 —— 用来对照两种方案。

    第 19 讲会对比：

    - ``DASHBOARD_CALLBACK``：算一次，注入到**整个** index context
    - ``component_class``：算一次，只作用于**这一个**组件

    组件更适合"一个卡片一个查询"，回调更适合"多个卡片共享同一批数据"。
    """
    total = Task.objects.count()
    done = Task.objects.filter(is_done=True).count()
    return {
        "summary": f"{done} / {total} 已完成",
        "total": total,
        "done": done,
        "open": total - done,
        "percent": round(done * 100 / total, 1) if total else 0.0,
    }
