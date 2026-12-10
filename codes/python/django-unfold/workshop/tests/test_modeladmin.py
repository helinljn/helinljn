"""第 08-09 讲：ModelAdmin 的 MRO 与 @display 装饰器。"""

from __future__ import annotations

from django.contrib import admin
from django.test import SimpleTestCase

from unfold.admin import ModelAdmin
from unfold.decorators import display
from unfold.mixins import (
    ActionModelAdminMixin,
    DatasetModelAdminMixin,
    FormFieldModelAdminMixin,
    NestedInlinesModelAdminMixin,
)

from workshop.admin_layout import project_card, progress_bar, task_count_column
from workshop.admin_task import due_column, done_icon, priority_label, quick_actions
from workshop.models import Priority

from .base import AdminTestCase


class ModelAdminMroTests(SimpleTestCase):
    """第 08 讲：unfold.admin.ModelAdmin 是四个 mixin + Django ModelAdmin。"""

    def test_bases_order(self):
        bases = ModelAdmin.__bases__
        self.assertEqual(
            bases,
            (
                FormFieldModelAdminMixin,
                ActionModelAdminMixin,
                DatasetModelAdminMixin,
                NestedInlinesModelAdminMixin,
                admin.ModelAdmin,
            ),
        )

    def test_issubclass_of_django_modeladmin(self):
        self.assertTrue(issubclass(ModelAdmin, admin.ModelAdmin))

    def test_mro_contains_all_mixins(self):
        mro = ModelAdmin.__mro__
        for mixin in (
            FormFieldModelAdminMixin,
            ActionModelAdminMixin,
            DatasetModelAdminMixin,
            NestedInlinesModelAdminMixin,
            admin.ModelAdmin,
        ):
            with self.subTest(mixin=mixin.__name__):
                self.assertIn(mixin, mro)

    def test_unfold_specific_attributes_exist(self):
        for attr in (
            "action_form",
            "custom_urls",
            "ordering_field",
            "hide_ordering_field",
            "list_filter_submit",
            "list_filter_sheet",
            "list_fullwidth",
            "list_before_template",
            "list_after_template",
            "change_form_before_template",
            "change_form_after_template",
            "change_form_outer_before_template",
            "change_form_outer_after_template",
            "show_add_link",
            "readonly_preprocess_fields",
            "warn_unsaved_form",
            "changes_class" if False else "checks_class",
        ):
            with self.subTest(attr=attr):
                self.assertTrue(hasattr(ModelAdmin, attr))

    def test_template_ducktyped_attributes_are_not_class_attributes(self):
        # 这两个属性只在模板里被读取，ModelAdmin 类上**没有**定义。
        # 读者如果在 IDE 里看到「属性不存在」的告警，这是预期行为。
        for attr in ("list_sections", "list_sections_classes", "conditional_fields"):
            with self.subTest(attr=attr):
                self.assertFalse(hasattr(ModelAdmin, attr))

    def test_checks_class_is_unfold_specific(self):
        from unfold.checks import UnfoldModelAdminChecks

        self.assertIs(ModelAdmin.checks_class, UnfoldModelAdminChecks)


class DisplayDecoratorTests(SimpleTestCase):
    """第 09 讲：@display 的每个参数落到函数对象的哪个属性上。"""

    def test_description_sets_short_description(self):
        self.assertEqual(priority_label.short_description, "优先级")

    def test_boolean_flag(self):
        self.assertTrue(done_icon.boolean)

    def test_ordering_sets_admin_order_field(self):
        self.assertEqual(due_column.admin_order_field, "due_date")

    def test_empty_value_display(self):
        self.assertEqual(due_column.empty_value_display, "未设置")

    def test_label_dict_passthrough(self):
        self.assertEqual(
            priority_label.label,
            {"low": "default", "normal": "info", "high": "warning", "urgent": "danger"},
        )

    def test_dropdown_flag(self):
        self.assertTrue(quick_actions.dropdown)

    def test_header_flag(self):
        self.assertTrue(project_card.header)

    def test_display_boolean_and_empty_value_are_mutually_exclusive(self):
        with self.assertRaises(ValueError):
            display(boolean=True, empty_value="—")(lambda obj: None)

    def test_decorator_returns_same_function(self):
        def sample(obj):
            return "x"

        self.assertIs(display(description="d")(sample), sample)


class DisplayRenderingTests(AdminTestCase):
    """第 09 讲：装饰器返回值如何进入列表页 HTML。"""

    def test_boolean_column_renders_icon_markup(self):
        html = self.get_html("/admin/workshop/task/")
        # unfold/helpers/boolean.html 输出的是 svg/span 图标，不是 "True"
        self.assertNotIn("<td class=\"field-done_icon\">True</td>", html)
        self.assertIn("field-done_icon", html)

    def test_label_column_renders_badge(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn("field-priority_label", html)

    def test_header_column_renders_avatar_block(self):
        html = self.get_html("/admin/workshop/project/")
        # display_header.html 里首字母块用 rounded-full 的 span
        self.assertIn("field-project_card", html)

    def test_dropdown_column_rendered(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn("field-quick_actions", html)
        # 模板读取 value.title / value.items；只断言 class 会漏掉空单元格。
        self.assertIn("快捷入口", html)
        self.assertIn("查看项目", html)
        self.assertIn("查看评论", html)

    def test_ordering_column_present(self):
        html = self.get_html("/admin/workshop/project/")
        self.assertIn("field-task_count_column", html)

    def test_priority_value_appears(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn(Priority.HIGH.label, html)

    def test_tag_admin_uses_plain_django_modeladmin(self):
        # 第 09 讲的对照组：TagAdmin 故意继承 Django 原生 ModelAdmin
        from workshop.admin import TagAdmin

        self.assertIs(TagAdmin.__mro__[1], admin.ModelAdmin)
        self.assertNotIn(ModelAdmin, TagAdmin.__mro__)


class ProgressBarTests(SimpleTestCase):
    """自定义 HTML 列：返回值本身带标签。"""

    def test_progress_bar_contains_width(self):
        from workshop.models import Project

        project = Project(progress=45)
        html = progress_bar(project)
        self.assertIn("45%", html)

    def test_task_count_column_uses_annotation_when_present(self):
        from workshop.models import Project

        project = Project(code="P", name="n")
        project.task_count = 7
        self.assertEqual(task_count_column(project), 7)