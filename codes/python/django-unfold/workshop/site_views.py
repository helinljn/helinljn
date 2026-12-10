"""自定义后台页面：通过 ``UNFOLD["SITE_VIEWS"]`` 注册进 AdminSite。

``UnfoldAdminSite._get_extra_urls()`` 读取 ``SITE_VIEWS`` 里的
``(路径, URL 名, 视图的点分路径)`` 三元组，然后：

    view = import_string(path_to_view).as_view(admin_site=self)
    path(url, self.admin_view(view), name=name)

所以视图必须接受 ``admin_site`` 关键字参数 —— 这正是
``unfold.views.UnfoldSiteViewMixin.__init__`` 做的事。
"""

from __future__ import annotations

from typing import Any

from django.db.models import Count
from django.views.generic import TemplateView

from unfold.views import UnfoldSiteViewMixin

from .models import Project, Task


class ReportView(UnfoldSiteViewMixin, TemplateView):
    """统计报表页。

    两个属性是**必需**的，缺一个就会抛 ``UnfoldException``：

        title              页面标题
        permission_required  权限元组，() 表示只要求 staff 登录

    ``get_context_data`` 会自动注入 ``admin_site.each_context(request)``，
    所以模板可以直接用侧边栏、主题色等后台上下文。
    """

    title = "统计报表"
    permission_required = ()
    template_name = "workshop/report.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)

        context["section"] = self.request.GET.get("section", "overview")
        context["project_stats"] = (
            Project.objects.annotate(task_total=Count("tasks"))
            .order_by("-task_total", "code")[:10]
        )
        context["task_total"] = Task.objects.count()
        context["task_done"] = Task.objects.filter(is_done=True).count()
        context["task_open"] = Task.objects.filter(is_done=False).count()
        context["task_list"] = Task.objects.select_related("project", "owner")[:20]
        return context