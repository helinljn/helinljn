"""第 01、05、06 讲：纯后台项目的前置约定。

本工程是**后台演示模板**，没有前台页面。这组测试把"没有前台"这件事固定下来，
避免以后有人不小心又把 ``/`` 接回某个前台视图：

    - ``/`` 必须 302 到 ``/admin/``（而不是渲染任何页面）
    - ``SITE_URL`` 必须为空，否则登录页/用户下拉会出现指向 "/" 的死链
    - ``SITE_DROPDOWN`` 与 ``ACCOUNT.navigation`` 里不能再有指向前台的条目
"""

from __future__ import annotations

from django.test import SimpleTestCase
from django.urls import resolve, reverse

from accounts.forms import TutorialAdminLoginForm
from workshop.tests.base import AdminTestCase


class RootRedirectTests(SimpleTestCase):
    """第 01 讲：根路径只是一个重定向，不是页面。"""

    def test_root_redirects_to_admin_index(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("admin:index"))

    def test_root_requires_no_login(self):
        # 匿名也应该被重定向到 /admin/（再由 admin 自己决定跳到登录页），
        # 而不是 403 或 404。
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)

    def test_root_uses_non_permanent_redirect(self):
        # permanent=False → 302。用 301 会让浏览器长期缓存，
        # 以后真要加前台首页时极难排查。
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(response.status_code, 301)

    def test_root_url_name_resolves(self):
        # RedirectView 用的是 pattern_name，所以反查 "index" 本身也成立
        self.assertEqual(resolve("/").url_name, "index")

    def test_no_frontend_view_module(self):
        # workshop/views.py 已删除：纯后台项目不该有前台视图模块
        import importlib

        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("workshop.views")


class SiteUrlDisabledTests(AdminTestCase):
    """第 05 讲：``SITE_URL`` 为空时，两个"回到前台"的入口整块不渲染。"""

    def test_site_url_is_none(self):
        from django.contrib import admin
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/")
        request.user = self.user
        self.assertIsNone(admin.site.each_context(request)["site_url"])

    def test_login_page_has_no_return_to_site(self):
        from django.test import Client

        html = Client().get("/admin/login/").content.decode()
        self.assertNotIn("Return to site", html)

    def test_admin_has_no_view_site_link(self):
        html = self.get_html("/admin/")
        self.assertNotIn("View site", html)

    def test_account_links_render_instead(self):
        # ACCOUNT.navigation 非空时，account_links.html 走 if 分支渲染它，
        # 跳过默认的"修改密码"链接 —— 所以配置里必须自己补回来。
        html = self.get_html("/admin/")
        self.assertIn("/admin/report/", html)
        self.assertIn("/admin/password_change/", html)

    def test_account_navigation_has_no_frontend_link(self):
        from unfold.settings import get_config

        for item in get_config()["ACCOUNT"]["navigation"]:
            with self.subTest(title=str(item["title"])):
                self.assertTrue(
                    str(item["link"]).startswith("/admin/"),
                    f"ACCOUNT 里不应再有指向前台的链接：{item['link']}",
                )


class SiteDropdownTests(AdminTestCase):
    """第 05 讲：``SITE_DROPDOWN`` 只放后台内部页面与外链。"""

    def test_dropdown_has_no_root_link(self):
        from unfold.settings import get_config

        links = [item["link"] for item in get_config()["SITE_DROPDOWN"]]
        self.assertNotIn("/", links)

    def test_dropdown_rendered_with_internal_page(self):
        html = self.get_html("/admin/")
        self.assertIn("统计报表", html)

    def test_dropdown_item_points_to_admin(self):
        from unfold.settings import get_config

        internal = [
            item for item in get_config()["SITE_DROPDOWN"]
            if str(item["link"]).startswith("/admin/")
        ]
        self.assertTrue(internal, "SITE_DROPDOWN 里应至少有一个后台内部页面")


class NoFrontendRoutesTests(AdminTestCase):
    """确保旧的 "/" 视图确实没有被绕过保留下来。"""

    def test_root_is_not_a_200_page(self):
        response = self.client.get("/")
        self.assertNotEqual(response.status_code, 200)

    def test_admin_still_works_after_redirect(self):
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 200)

    def test_login_form_unchanged(self):
        # 这次改动不应该影响第 14 讲的登录表单
        from django.contrib import admin

        self.assertIs(admin.site.login_form, TutorialAdminLoginForm)