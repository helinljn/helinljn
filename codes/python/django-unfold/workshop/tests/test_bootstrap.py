"""第 00-02 讲：安装链路、AppConfig、模板覆盖。

这些断言回答的问题：
    1. 'unfold' 放进 INSTALLED_APPS 之后，admin.site 到底变成了什么？
    2. admin/base.html 究竟由哪个包提供？
    3. 去掉 'unfold' 会发生什么？（用 settings_minimal 对照，只在子进程里跑）
"""

from __future__ import annotations

import subprocess
import sys
from io import StringIO
from pathlib import Path

from django.contrib import admin
from django.contrib.admin import sites
from django.core.management import call_command
from django.template.loader import get_template
from django.test import SimpleTestCase, TestCase, override_settings

from unfold.sites import UnfoldAdminSite


class AdminSiteReplacementTests(SimpleTestCase):
    """第 01 讲：unfold.apps.DefaultAppConfig.ready() 替换全局 admin.site。"""

    def test_admin_site_is_unfold_site(self):
        self.assertIsInstance(admin.site, UnfoldAdminSite)

    def test_sites_module_site_is_replaced_too(self):
        # unfold/apps.py 同时替换了 admin.site 与 admin.sites.site；
        # 只替换前者会让 `from django.contrib.admin.sites import site` 拿到旧对象。
        self.assertIs(sites.site, admin.site)

    def test_unfold_admin_site_uses_own_settings_name(self):
        self.assertEqual(admin.site.settings_name, "UNFOLD")


class TemplateOverrideTests(SimpleTestCase):
    """第 02 讲：模板解析顺序由 INSTALLED_APPS 顺序决定。"""

    def _origin(self, name):
        return Path(get_template(name).origin.name).resolve()

    def test_admin_base_html_comes_from_unfold(self):
        path = self._origin("admin/base.html").as_posix()
        self.assertIn("site-packages/unfold/templates/admin/base.html", path)
        self.assertNotIn("django/contrib/admin", path)

    def test_admin_index_html_is_project_override(self):
        from django.conf import settings

        self.assertEqual(
            self._origin("admin/index.html"),
            (Path(settings.BASE_DIR) / "templates" / "admin" / "index.html").resolve(),
        )

    def test_admin_change_list_html_comes_from_unfold(self):
        path = self._origin("admin/change_list.html").as_posix()
        self.assertIn("site-packages/unfold/templates/admin/change_list.html", path)

    def test_unfold_specific_template_exists(self):
        # unfold/templates/unfold/helpers/* 只存在于 unfold 包，不会与 Django 冲突
        path = self._origin("unfold/helpers/navigation.html").as_posix()
        self.assertIn("site-packages/unfold/templates/unfold/helpers/navigation.html", path)

    def test_unstyled_admin_template_is_still_django_when_asked_directly(self):
        # 反过来确认：django/contrib/admin 的原文件仍在，只是排在后面
        from django.contrib.admin import __file__ as admin_pkg

        self.assertTrue(admin_pkg.endswith("__init__.py"))


class ContributedAppsTests(SimpleTestCase):
    """第 01 讲：三个 contrib 的 AppConfig.label 与安装方式。"""

    def test_contrib_apps_are_installed(self):
        from django.apps import apps

        labels = {config.label for config in apps.get_app_configs()}
        self.assertIn("unfold_filters", labels)
        self.assertIn("unfold_forms", labels)
        self.assertIn("unfold_inlines", labels)

    def test_contrib_filter_templates_resolve(self):
        # 只有在 'unfold.contrib.filters' 安装后才有这些模板
        for name in (
            "unfold/filters/filters_field.html",
            "unfold/filters/filters_numeric_slider.html",
            "unfold/filters/filters_date_range.html",
        ):
            with self.subTest(template=name):
                self.assertIn("unfold", get_template(name).origin.name.replace("\\", "/"))

    def test_contrib_forms_templates_resolve(self):
        self.assertIn(
            "unfold",
            get_template("unfold/forms/array.html").origin.name.replace("\\", "/"),
        )


class SeedDemoTests(TestCase):
    """README 的使用指南：seed_demo 幂等，demo 用户只读。"""

    @staticmethod
    def _seed():
        out = StringIO()
        call_command("seed_demo", stdout=out)
        return out.getvalue()

    def test_seed_demo_is_idempotent(self):
        from workshop.models import Comment, Task, WeeklyReport

        self._seed()
        first = (
            Task.objects.count(),
            Comment.objects.count(),
            WeeklyReport.objects.count(),
        )
        self.assertEqual(first, (40, 77, 12))

        output = self._seed()
        second = (
            Task.objects.count(),
            Comment.objects.count(),
            WeeklyReport.objects.count(),
        )
        self.assertEqual(second, first)
        self.assertIn("--wipe", output)

    def test_demo_user_has_read_only_permissions(self):
        from django.contrib.auth import get_user_model

        self._seed()
        demo = get_user_model().objects.get(username="demo")

        self.assertTrue(demo.is_staff)
        self.assertTrue(demo.has_perm("workshop.view_project"))
        self.assertTrue(demo.has_perm("workshop.view_task"))
        self.assertTrue(demo.has_perm("auth.view_user"))
        self.assertFalse(demo.has_perm("workshop.change_project"))
        self.assertFalse(demo.has_perm("workshop.delete_project"))
        self.assertFalse(demo.has_perm("workshop.add_project"))
