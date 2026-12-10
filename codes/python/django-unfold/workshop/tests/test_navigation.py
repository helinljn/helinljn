"""第 06-07 讲：SIDEBAR 导航与 TABS 页签。"""

from __future__ import annotations

from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory

from unfold.templatetags.unfold import _get_tabs_list, has_nav_item_active

from .base import AdminTestCase


class SidebarTests(AdminTestCase):
    """第 06 讲：get_sidebar_list / _get_navigation_items / _get_is_active。"""

    def _sidebar(self, user):
        request = RequestFactory().get("/admin/")
        request.user = user
        return admin.site.get_sidebar_list(request)

    def test_navigation_groups_present(self):
        groups = self._sidebar(self.user)
        titles = [g["title"] for g in groups]
        self.assertIn("仪表盘", titles)
        self.assertIn("业务数据", titles)
        self.assertIn("系统", titles)

    def test_collapsible_flag_survives(self):
        groups = self._sidebar(self.user)
        by_title = {g["title"]: g for g in groups}
        self.assertFalse(by_title["仪表盘"]["collapsible"])
        self.assertTrue(by_title["业务数据"]["collapsible"])

    def test_badge_callback_is_resolved(self):
        groups = self._sidebar(self.user)
        items = {item["title"]: item for item in groups[0]["items"]}
        badge = items["待办任务"]["badge_callback"]
        # _get_navigation_items 里是 item["badge_callback"] = lazy(callback)(request)，
        # 拿到的是 Django 的 lazy 代理（__proxy__），不是裸 int。
        # 模板里 {{ }} 会自动转 str，Python 侧要显式 str() 再转数字。
        self.assertEqual(badge.__class__.__name__, "__proxy__")
        self.assertEqual(int(str(badge)), 1)

    def test_permission_callback_filters_nothing_for_staff(self):
        groups = self._sidebar(self.user)
        items = {item["title"]: item for item in groups[0]["items"]}
        self.assertTrue(items["统计报表"]["has_permission"])

    def test_permission_callback_marks_item_hidden_for_anonymous(self):
        # 要点：_get_navigation_items **不删除**条目，只写 has_permission；
        # 真正的隐藏发生在模板 unfold/helpers/app_list.html 的
        # {% if item.has_permission %} 上。所以这里是 False 而不是条目消失。
        groups = self._sidebar(AnonymousUser())
        items = {item["title"]: item for item in groups[0]["items"]}
        self.assertFalse(items["统计报表"]["has_permission"])
        # 没有 permission 回调的条目对匿名用户依然是 True
        self.assertTrue(items["首页"]["has_permission"])

    def test_each_context_empties_sidebar_for_anonymous(self):
        # 真正的「对匿名用户不返回侧边栏」发生在 each_context：
        #   "sidebar_navigation": self.get_sidebar_list(request)
        #                          if self.has_permission(request) else []
        request = RequestFactory().get("/admin/")
        request.user = AnonymousUser()
        self.assertEqual(admin.site.each_context(request)["sidebar_navigation"], [])

    def test_active_flag_for_index(self):
        request = RequestFactory().get("/admin/")
        request.user = self.user
        groups = admin.site.get_sidebar_list(request)
        items = {item["title"]: item for item in groups[0]["items"]}
        self.assertTrue(items["首页"]["active"])

    def test_active_flag_for_changelist(self):
        request = RequestFactory().get("/admin/workshop/task/")
        request.user = self.user
        groups = admin.site.get_sidebar_list(request)
        business = {g["title"]: g for g in groups}["业务数据"]
        items = {item["title"]: item for item in business["items"]}
        self.assertTrue(items["任务"]["active"])
        self.assertFalse(items["项目"]["active"])

    def test_link_attrs_passthrough(self):
        groups = self._sidebar(self.user)
        system = {g["title"]: g for g in groups}["系统"]
        items = {item["title"]: item for item in system["items"]}
        self.assertEqual(items["Django 站点外链"]["link_attrs"]["target"], "_blank")

    def test_has_nav_item_active_filter(self):
        groups = self._sidebar(self.user)
        self.assertTrue(has_nav_item_active(groups[0]["items"]))
        self.assertFalse(has_nav_item_active([{"active": False}]))

    def test_sidebar_rendered_in_html(self):
        html = self.get_html("/admin/")
        self.assertIn("仪表盘", html)
        self.assertIn("业务数据", html)


class TabsTests(AdminTestCase):
    """第 07 讲：TABS 结构与 _get_tabs_list 的匹配规则。"""

    def _tabs(self):
        request = RequestFactory().get("/admin/workshop/task/")
        request.user = self.user
        return admin.site.get_tabs_list(request)

    def test_tabs_built_from_settings(self):
        tabs = self._tabs()
        self.assertEqual(len(tabs), 2)
        self.assertEqual(tabs[0]["models"], ["workshop.task"])
        self.assertEqual(tabs[1]["page"], "report")

    def test_tab_links_are_resolved_for_changelist(self):
        tabs = self._tabs()
        items = tabs[0]["items"]
        # 因为 settings 里用的是 lambda，get_tabs_list 不会就地替换 link，
        # 而是把求值结果放进 link_callback（见 unfold/sites.py::get_tabs_list）。
        for item in items:
            with self.subTest(title=item["title"]):
                self.assertTrue(callable(item["link"]))
                self.assertIn("/admin/", str(item["link_callback"]))

    def test_tab_query_string_survives(self):
        tabs = self._tabs()
        done = [i for i in tabs[0]["items"] if i["title"] == "已完成"][0]
        self.assertIn("is_done__exact=1", str(done["link_callback"]))

    def test_get_tabs_list_matches_changelist(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/task/")
        request.user = self.user
        context = {"tab_list": site.get_tabs_list(request)}
        items = _get_tabs_list(context, "changelist", self.task._meta)
        self.assertEqual(len(items), 4)

    def test_get_tabs_list_returns_empty_for_other_model(self):
        from django.contrib.admin.sites import site

        request = RequestFactory().get("/admin/workshop/comment/")
        request.user = self.user
        context = {"tab_list": site.get_tabs_list(request)}
        items = _get_tabs_list(context, "changelist", self.project._meta)
        self.assertEqual(items, [])

    def test_tab_active_matching(self):
        tabs = self._tabs()
        first = tabs[0]["items"][0]
        self.assertTrue(first["active"])

    def test_tabs_rendered_in_changelist_html(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn("全部任务", html)
        self.assertIn("已完成", html)
        self.assertIn("tabs-wrapper", html)


class FieldsetTabTests(AdminTestCase):
    """第 07 讲：fieldsets 里的 "tab" class 触发字段集页签。"""

    def test_project_changeform_has_fieldset_tabs(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        # unfold/helpers/fieldsets_tabs.html 渲染的结构
        self.assertIn("activeFieldsetTab", html)
        self.assertIn("基本信息", html)
        self.assertIn("预算与进度", html)

    def test_tab_rendering_requires_tab_class(self):
        from workshop.admin_layout import ProjectAdmin

        tab_fieldset = ProjectAdmin.fieldsets[0]
        self.assertIn("tab", tab_fieldset[1]["classes"])

    def test_hidden_tab_field_present_in_dom(self):
        """字段集页签用 ``x-show`` 而不是 ``x-if``，所以未激活页签的字段
        仍渲染在 DOM 里，浏览器提交表单时会一并带上。

        第 07 讲实验 D 用这条断言代替「手工构造 POST」那种脆弱写法。
        """
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        # code 在第一个页签（基本信息），tags 在第二个页签（预算与进度）
        for field_name in ("code", "budget", "progress", "start_date", "tags"):
            with self.subTest(field=field_name):
                self.assertIn(f'name="{field_name}"', html)