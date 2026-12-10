"""第 03-05 讲：UNFOLD 配置字典、get_config 合并语义、each_context、主题。"""

from __future__ import annotations

from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase, override_settings

from unfold.settings import CONFIG_DEFAULTS, get_config
from unfold.utils import convert_color, hex_to_values


class ConfigMergeTests(SimpleTestCase):
    """第 03 讲：get_config 是**递归**合并，不是浅覆盖。"""

    def test_defaults_present_when_unfold_empty(self):
        with override_settings(UNFOLD={}):
            config = get_config()
        self.assertEqual(config["SHOW_HISTORY"], CONFIG_DEFAULTS["SHOW_HISTORY"])
        self.assertEqual(set(config.keys()), set(CONFIG_DEFAULTS.keys()))

    def test_partial_color_override_keeps_other_shades(self):
        with override_settings(
            UNFOLD={"COLORS": {"primary": {"500": "#ff0000"}}}
        ):
            config = get_config()

        self.assertEqual(config["COLORS"]["primary"]["500"], "#ff0000")
        # 未覆盖的档位仍来自默认值 —— 这是深度合并的直接证据
        self.assertEqual(
            config["COLORS"]["primary"]["50"], CONFIG_DEFAULTS["COLORS"]["primary"]["50"]
        )
        # 其他色板完全不受影响
        self.assertEqual(
            config["COLORS"]["base"]["500"], CONFIG_DEFAULTS["COLORS"]["base"]["500"]
        )

    def test_nested_sidebar_defaults_survive_partial_override(self):
        with override_settings(
            UNFOLD={"SIDEBAR": {"navigation": [{"title": "X", "items": []}]}}
        ):
            config = get_config()

        self.assertFalse(config["SIDEBAR"]["show_search"])  # 默认值
        self.assertEqual(len(config["SIDEBAR"]["navigation"]), 1)  # 覆盖值

    def test_non_dict_value_replaces_wholesale(self):
        with override_settings(UNFOLD={"SITE_TITLE": "覆盖标题"}):
            config = get_config()
        self.assertEqual(config["SITE_TITLE"], "覆盖标题")
        self.assertEqual(config["SITE_HEADER"], CONFIG_DEFAULTS["SITE_HEADER"])


class ColorConversionTests(SimpleTestCase):
    """第 05 讲：Unfold 把颜色统一转成 CSS 变量值。

    源码 unfold/utils.py::convert_color 的分支顺序：

        value[0] == "#"                    → f"rgb({hex_to_values(value)})"
        startswith("rgb") / "oklch"        → 原样返回
        空格分隔的纯数字                   → f"rgb({a, b, c})"
        逗号分隔的纯数字                   → f"rgb({a, b, c})"
        其他                               → 原样返回

    也就是说 **HEX 不会被原样保留**，而是被改写成 rgb()。
    """

    def test_hex_is_converted_to_rgb(self):
        self.assertEqual(convert_color("#4f46e5"), "rgb(79, 70, 229)")

    def test_oklch_passthrough(self):
        value = "oklch(62.7% .265 303.9)"
        self.assertEqual(convert_color(value), value)

    def test_rgb_passthrough(self):
        self.assertEqual(convert_color("rgb(1, 2, 3)"), "rgb(1, 2, 3)")

    def test_space_separated_digits(self):
        self.assertEqual(convert_color("255 0 0"), "rgb(255, 0, 0)")

    def test_comma_separated_digits(self):
        self.assertEqual(convert_color("255, 0, 0"), "rgb(255, 0, 0)")

    def test_hex_to_values_uses_comma(self):
        # unfold/utils.py::hex_to_values → ", ".join(...)
        self.assertEqual(hex_to_values("#ff0000"), "255, 0, 0")

    def test_admin_site_colors_are_converted(self):
        # _get_colors 会对每个权重调用 convert_color
        request = RequestFactory().get("/admin/")
        request.user = AnonymousUser()
        colors = admin.site.each_context(request)["colors"]
        self.assertEqual(colors["primary"]["500"], "rgb(79, 70, 229)")
        # 未覆盖的档位保持默认的 oklch
        self.assertTrue(colors["primary"]["50"].startswith("oklch"))


class EachContextTests(SimpleTestCase):
    """第 04 讲：each_context 把 UNFOLD 配置变成模板变量。"""

    def _context(self):
        request = RequestFactory().get("/admin/")
        request.user = AnonymousUser()
        return admin.site.each_context(request)

    def test_core_keys_present(self):
        context = self._context()
        for key in (
            "site_title",
            "site_header",
            "site_subheader",
            "site_version",
            "site_url",
            "site_symbol",
            "colors",
            "form_classes",
            "show_history",
            "theme",
            "sidebar_navigation",
            "tab_list",
            "scripts",
            "styles",
        ):
            with self.subTest(key=key):
                self.assertIn(key, context)

    def test_site_title_not_the_django_default(self):
        context = self._context()
        self.assertEqual(context["site_title"], "Unfold 教程后台")

    def test_styles_lambda_is_resolved_to_url(self):
        context = self._context()
        self.assertTrue(any("tutorial.css" in s for s in context["styles"]))

    def test_sidebar_navigation_empty_for_anonymous(self):
        # each_context 里：has_permission(request) 为假时返回 []
        context = self._context()
        self.assertEqual(context["sidebar_navigation"], [])

    def test_global_callback_injects_context(self):
        # GLOBAL_CALLBACK 返回的 dict 会 update 进 each_context
        context = self._context()
        self.assertIn("tutorial_banner", context)
        self.assertEqual(context["tutorial_build"], "unfold 0.110.1")

    def test_environment_callback_returns_pair(self):
        context = self._context()
        self.assertEqual(context["environment"], ["本地开发", "warning"])

    def test_environment_title_prefix(self):
        context = self._context()
        self.assertEqual(context["environment_title_prefix"], "[TUT] ")