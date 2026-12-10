"""第 19 讲：仪表盘回调、组件模板、自定义页面、命令面板。"""

from __future__ import annotations

from django.contrib import admin
from django.test import RequestFactory

from unfold.components import BaseComponent, ComponentRegistry, register_component
from unfold.paginator import InfinitePage, InfinitePaginator
from unfold.views import (
    BaseAutocompleteView,
    UnfoldModelAdminViewMixin,
    UnfoldSiteViewMixin,
)

from workshop.dashboard import (
    dashboard_callback,
    environment_callback,
    environment_title_prefix,
    global_callback,
    pending_task_badge,
    report_permission_callback,
)

from .base import AdminTestCase


class DashboardCallbackTests(AdminTestCase):
    """第 19 讲：DASHBOARD_CALLBACK 的签名与注入结果。"""

    def test_callback_signature(self):
        request = RequestFactory().get("/admin/")
        request.user = self.user
        context = dashboard_callback(request, {})
        self.assertIsInstance(context, dict)

    def test_callback_injects_stats(self):
        request = RequestFactory().get("/admin/")
        request.user = self.user
        context = dashboard_callback(request, {})
        self.assertIn("tutorial_stats", context)
        self.assertEqual(context["tutorial_stats"]["total"], 1)

    def test_callback_injects_kpis_for_card_component(self):
        request = RequestFactory().get("/admin/")
        request.user = self.user
        context = dashboard_callback(request, {})
        self.assertEqual(len(context["tutorial_kpis"]), 3)
        for item in context["tutorial_kpis"]:
            self.assertIn("title", item)
            self.assertIn("value", item)

    def test_index_view_calls_callback(self):
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("tutorial_stats", response.context)

    def test_index_renders_kpi_values(self):
        """DASHBOARD_CALLBACK 只注入 context；渲染需要覆盖 admin/index.html。

        本工程提供了 ``templates/admin/index.html``（extend 自 unfold 的同名模板），
        因此在 index 页能看到 KPI 卡片。若删掉那个文件，本节测试会失败，
        而 context 断言仍然成立 —— 这正好区分了「注入」与「渲染」两件事。
        """
        html = self.get_html("/admin/")
        self.assertIn("任务总数", html)
        self.assertIn("未完成", html)
        self.assertIn("任务完成热力条", html)

    def test_index_template_is_overridden_by_project(self):
        from django.template.loader import get_template

        origin = get_template("admin/index.html").origin.name.replace("\\", "/")
        self.assertIn("django-unfold/templates/admin/index.html", origin)

    def test_environment_callback_shape(self):
        request = RequestFactory().get("/admin/")
        value = environment_callback(request)
        self.assertEqual(len(value), 2)
        self.assertIn(value[1], {"info", "success", "warning", "danger", "primary"})

    def test_environment_title_prefix(self):
        self.assertEqual(environment_title_prefix(RequestFactory().get("/")), "[TUT] ")

    def test_environment_badge_rendered(self):
        html = self.get_html("/admin/")
        self.assertIn("本地开发", html)

    def test_title_prefix_rendered(self):
        html = self.get_html("/admin/")
        self.assertIn("[TUT]", html)

    def test_global_callback_reaches_context_everywhere(self):
        """GLOBAL_CALLBACK 在**每个** admin 请求都会执行（含登录页）。

        注意用**匿名** Client 访问 /admin/login/，否则已登录的 client
        会被 AdminSite.login 重定向（302）到 index。
        """
        from django.test import Client

        for client, url in (
            (self.client, "/admin/"),
            (self.client, "/admin/workshop/task/"),
            (Client(), "/admin/login/"),
        ):
            with self.subTest(url=url):
                response = client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn("tutorial_build", response.context)

    def test_global_callback_returns_dict(self):
        from workshop.dashboard import global_callback

        value = global_callback(RequestFactory().get("/admin/"))
        self.assertIsInstance(value, dict)
        self.assertEqual(value["tutorial_build"], "unfold 0.110.1")

    def test_logged_in_user_redirected_from_login_page(self):
        # UnfoldAdminSite.login 里：已登录且是 staff → 302 到 index
        response = self.client.get("/admin/login/")
        self.assertEqual(response.status_code, 302)

    def test_global_callback_rendered_where_template_allows(self):
        """注入 ≠ 渲染。

        - ``templates/admin/base_site.html`` 覆写了 ``{% block content %}``，
          所以 index / changeform / 自定义页都能看到 banner；
        - 但 ``change_list.html`` **自己定义了** ``block content`` 且没有
          ``{{ block.super }}``，所以 changelist 页看不到这个 banner。
          要在列表页显示横幅，应该用 ``ModelAdmin.list_before_template``
          （本工程已经这么做了，见 test_list_before_template_rendered）。
        """
        self.assertIn("unfold-tutorial-banner", self.get_html("/admin/"))
        self.assertIn(
            "unfold-tutorial-banner",
            self.get_html(f"/admin/workshop/project/{self.project.pk}/change/"),
        )
        self.assertIn("unfold-tutorial-banner", self.get_html("/admin/report/"))
        self.assertNotIn("unfold-tutorial-banner", self.get_html("/admin/workshop/task/"))

    def test_badge_and_permission_callbacks(self):
        request = RequestFactory().get("/admin/")
        request.user = self.user
        self.assertEqual(int(str(pending_task_badge(request))), 1)
        self.assertTrue(report_permission_callback(request))


class ComponentTests(AdminTestCase):
    """第 19 讲：{% component %} 标签与内置组件。"""

    def test_card_component_renders(self):
        from django.template import Context, Template
        from django.template.loader import get_template

        get_template("unfold/components/card.html")  # 存在性

        tpl = Template(
            '{% load unfold %}{% component "unfold/components/card.html" '
            'with title="标题" %}内容{% endcomponent %}'
        )
        html = tpl.render(Context({}))
        self.assertIn("标题", html)
        self.assertIn("内容", html)

    def test_button_component_renders(self):
        from django.template import Context, Template

        tpl = Template(
            '{% load unfold %}{% component "unfold/components/button.html" '
            'with variant="primary" %}按钮{% endcomponent %}'
        )
        html = tpl.render(Context({}))
        self.assertIn("按钮", html)

    def test_icon_component_renders(self):
        from django.template import Context, Template

        tpl = Template(
            '{% load unfold %}{% component "unfold/components/icon.html" %}school{% endcomponent %}'
        )
        html = tpl.render(Context({}))
        self.assertIn("material-symbols-outlined", html)
        self.assertIn("school", html)

    def test_tracker_component_renders(self):
        from django.template import Context, Template

        tpl = Template(
            '{% load unfold %}{% component "unfold/components/tracker.html" '
            'with data=rows %}{% endcomponent %}'
        )
        html = tpl.render(Context({"rows": [{"color": "bg-green-500", "tooltip": "ok"}]}))
        self.assertIn("bg-green-500", html)

    def test_chart_component_renders_canvas(self):
        from django.template import Context, Template

        tpl = Template(
            '{% load unfold %}{% component "unfold/components/chart/bar.html" '
            'with data=payload %}{% endcomponent %}'
        )
        html = tpl.render(Context({"payload": '{"labels":[],"datasets":[]}'}))
        self.assertIn("data-type=\"bar\"", html)

    def test_component_tag_requires_template_name(self):
        from django.template import Context, Template
        from django.template.exceptions import TemplateSyntaxError

        with self.assertRaises(TemplateSyntaxError):
            Template('{% load unfold %}{% component %}').render(Context({}))

    def test_component_unknown_option_rejected(self):
        from django.template import Context, Template
        from django.template.exceptions import TemplateSyntaxError

        with self.assertRaises(TemplateSyntaxError):
            Template(
                '{% load unfold %}{% component "unfold/components/card.html" bad=1 %}'
                "{% endcomponent %}"
            )

    def test_report_page_uses_components(self):
        html = self.get_html("/admin/report/")
        self.assertIn("任务总数", html)
        self.assertIn("rounded-default shadow-xs", html)  # card 的类名

    def test_component_registry(self):
        class MyComponent(BaseComponent):
            pass

        register_component(MyComponent)
        self.assertIs(ComponentRegistry.get_class("MyComponent"), MyComponent)
        instance = ComponentRegistry.create_instance("MyComponent", request=None)
        self.assertIsInstance(instance, MyComponent)

    def test_registering_non_component_raises(self):
        with self.assertRaises(ValueError):
            register_component(int)


class CustomPageTests(AdminTestCase):
    """第 19 讲：SITE_VIEWS 与 UnfoldSiteViewMixin。"""

    def test_report_page_renders(self):
        response = self.client.get("/admin/report/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("统计报表", response.content.decode())

    def test_report_page_uses_admin_layout(self):
        response = self.client.get("/admin/report/")
        names = [t.name for t in response.templates if t.name]
        self.assertIn("admin/base_site.html", names)
        self.assertIn("workshop/report.html", names)

    def test_report_section_query(self):
        response = self.client.get("/admin/report/?section=tasks")
        self.assertEqual(response.status_code, 200)
        self.assertIn("任务明细", response.content.decode())

    def test_report_requires_login(self):
        from django.test import Client

        response = Client().get("/admin/report/")
        self.assertEqual(response.status_code, 302)

    def test_report_requires_staff(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        User = get_user_model()
        user = User.objects.create_user(username="plain", password="plain12345")
        client = Client()
        client.force_login(user)
        response = client.get("/admin/report/")
        self.assertIn(response.status_code, (302, 403))

    def test_view_mixin_requires_title(self):
        from unfold.exceptions import UnfoldException

        class NoTitle(UnfoldSiteViewMixin):
            permission_required = ()

        view = NoTitle()
        view.admin_site = admin.site
        view.request = RequestFactory().get("/")
        view.request.user = self.user
        with self.assertRaises(UnfoldException):
            view.get_context_data()

    def test_view_mixin_requires_admin_site(self):
        from unfold.exceptions import UnfoldException

        class NoSite(UnfoldSiteViewMixin):
            title = "x"
            permission_required = ()

        view = NoSite()
        view.request = RequestFactory().get("/")
        with self.assertRaises(UnfoldException):
            view.get_context_data()

    def test_model_admin_view_mixin_requires_model_admin(self):
        from unfold.exceptions import UnfoldException

        class NoModelAdmin(UnfoldModelAdminViewMixin):
            title = "x"
            permission_required = ()

        view = NoModelAdmin()
        view.request = RequestFactory().get("/")
        with self.assertRaises(UnfoldException):
            view.get_context_data()

    def test_site_views_registered_in_urlconf(self):
        from django.urls import reverse

        self.assertEqual(reverse("admin:workshop_report"), "/admin/report/")


class CommandPaletteTests(AdminTestCase):
    """第 19 讲：UnfoldAdminSite.search 与 COMMAND 配置。"""

    def test_search_endpoint_returns_empty_for_blank(self):
        response = self.client.get("/admin/search/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_search_endpoint_finds_models(self):
        response = self.client.get("/admin/search/?s=task")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("command-results", html)

    def test_search_sets_hx_trigger_header(self):
        response = self.client.get("/admin/search/?s=task")
        self.assertEqual(response["HX-Trigger"], "search")

    def test_search_models_flag_enabled(self):
        from unfold.settings import get_config

        self.assertTrue(get_config()["COMMAND"]["search_models"])

    def test_command_palette_present_in_admin(self):
        html = self.get_html("/admin/")
        self.assertIn("searchCommand()", html)
        self.assertIn("hx-get=\"/admin/search/\"", html)


class PaginatorTests(AdminTestCase):
    """第 19 讲：unfold.paginator.InfinitePaginator 的取巧实现。"""

    def test_infinite_paginator_count_is_huge(self):
        paginator = InfinitePaginator([1, 2, 3], per_page=2)
        self.assertEqual(paginator.count, 9_999_999_999)

    def test_infinite_paginator_uses_infinite_page(self):
        paginator = InfinitePaginator([1, 2, 3], per_page=2)
        self.assertIsInstance(paginator.page(1), InfinitePage)

    def test_infinite_page_has_next(self):
        paginator = InfinitePaginator([1, 2, 3, 4], per_page=2)
        self.assertTrue(paginator.page(1).has_next())

    def test_infinite_page_empty_list_has_no_next(self):
        paginator = InfinitePaginator([], per_page=2)
        self.assertFalse(paginator.page(1).has_next())

    def test_paginator_template_name(self):
        self.assertEqual(
            InfinitePaginator.template_name, "unfold/helpers/pagination_infinite.html"
        )