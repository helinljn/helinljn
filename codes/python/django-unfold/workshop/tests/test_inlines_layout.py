"""第 15-16 讲：Inlines、条件字段、六个模板注入点。"""

from __future__ import annotations

from django.contrib import admin as django_admin
from django.test import SimpleTestCase

from unfold.admin import (
    BaseInlineMixin,
    GenericStackedInline,
    GenericTabularInline,
    ModelAdmin,
    StackedInline,
    TabularInline,
)
from unfold.forms import PaginationGenericInlineFormSet, PaginationInlineFormSet
from unfold.mixins import NestedInlinesModelAdminMixin

from workshop.admin_layout import ProjectAdmin
from workshop.admin_task import TaskAdmin
from workshop.inlines import CommentInline, TaskInline
from workshop.sections import ProjectSummarySection

from .base import AdminTestCase


class InlineBaseTests(SimpleTestCase):
    """第 15 讲：Unfold inline 的基类与额外属性。"""

    def test_tabular_inline_mro(self):
        self.assertTrue(issubclass(TabularInline, BaseInlineMixin))
        self.assertTrue(issubclass(TabularInline, django_admin.TabularInline))

    def test_stacked_inline_mro(self):
        self.assertTrue(issubclass(StackedInline, BaseInlineMixin))
        self.assertTrue(issubclass(StackedInline, django_admin.StackedInline))

    def test_generic_inlines_use_generic_formset(self):
        self.assertIs(GenericStackedInline.formset if False else GenericStackedInline.formset, PaginationGenericInlineFormSet)
        self.assertIs(TabularInline.formset, PaginationInlineFormSet)

    def test_unfold_inline_attributes(self):
        for attr in (
            "per_page",
            "show_count",
            "show_title",
            "hide_ordering_field",
            "collapsible",
            "tab",
            "ordering_field",
            "readonly_preprocess_fields",
        ):
            with self.subTest(attr=attr):
                self.assertTrue(hasattr(BaseInlineMixin, attr))

    def test_custom_inline_config(self):
        self.assertEqual(TaskInline.per_page, 5)
        self.assertTrue(TaskInline.collapsible)
        self.assertTrue(TaskInline.show_count)
        self.assertFalse(TaskInline.tab)

        self.assertEqual(CommentInline.per_page, 3)
        self.assertTrue(CommentInline.tab)

    def test_nested_inlines_mixin_in_modeladmin_mro(self):
        self.assertIn(NestedInlinesModelAdminMixin, ModelAdmin.__mro__)


class InlineRenderTests(AdminTestCase):
    """第 15 讲：inline 真的渲染出了分页与折叠结构。"""

    def test_project_changeform_has_task_inline(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("tasks", html)
        self.assertIn("示例任务", html)

    def test_inline_pagination_markers(self):
        # per_page 打开后，PaginatedInlineFormSet 会渲染 pagination_inline.html
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("inline-pagination", html.replace("_", "-"))
        # 分页控件一定带页码查询参数
        self.assertIn("tasks", html)

    def test_task_changeform_has_comment_inline_with_tab(self):
        html = self.get_html(f"/admin/workshop/task/{self.task.pk}/change/")
        self.assertIn("第一条评论", html)
        # tab=True 的 inline 会进 changeform 的页签栏
        self.assertIn("comments", html)

    def test_get_formset_kwargs_passes_per_page(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/project/1/change/")
        request.user = self.user
        model_admin = site._registry[self.project.__class__]
        inline = TaskInline(self.project.__class__, model_admin.admin_site)
        kwargs = model_admin.get_formset_kwargs(
            request, self.project, inline, "tasks"
        )
        # unfold/admin.py::get_formset_kwargs 会把 per_page / count 塞进去
        self.assertEqual(kwargs.get("per_page"), 5)


class ConditionalFieldTests(AdminTestCase):
    """第 16 讲：conditional_fields 与 changeform_data / changeform_condition。"""

    def test_conditional_fields_declared(self):
        self.assertIn("description", ProjectAdmin.conditional_fields)
        self.assertIn("notes", TaskAdmin.conditional_fields)

    def test_changeform_has_alpine_markers(self):
        html = self.get_html(f"/admin/workshop/task/{self.task.pk}/change/")
        self.assertIn("x-show", html)
        self.assertIn("x-model", html)

    def test_changeform_data_filter_outputs_json(self):
        from unfold.templatetags.unfold import changeform_data

        response = self.client.get(f"/admin/workshop/task/{self.task.pk}/change/")
        adminform = response.context["adminform"]
        payload = changeform_data(adminform)
        self.assertTrue(payload.startswith("{"))
        self.assertIn("priority", payload)

    def test_condition_expression_reaches_html(self):
        html = self.get_html(f"/admin/workshop/task/{self.task.pk}/change/")
        self.assertIn("priority == &#x27;urgent&#x27;", html)


class TemplateInjectionTests(AdminTestCase):
    """第 16 讲：六个 *_template 注入点。"""

    def test_list_before_template_rendered(self):
        html = self.get_html("/admin/workshop/project/")
        self.assertIn("list_before_template", html)

    def test_list_after_template_rendered(self):
        html = self.get_html("/admin/workshop/project/")
        self.assertIn("list_after_template", html)

    def test_change_form_before_template_inside_form(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("change_form_before_template 注入点", html)

    def test_change_form_after_template_inside_form(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("change_form_after_template 注入点", html)
        # 该模板里放了一个 hidden input，仍在 <form> 内
        self.assertIn('name="injected_by"', html)

    def test_change_form_outer_templates(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("change_form_outer_before_template 注入点", html)
        self.assertIn("change_form_outer_after_template 注入点", html)

    def test_outer_injection_is_outside_form(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")

        # change_form.html 的 <form id="{model_name}_form">
        marker = 'id="project_form"'
        self.assertIn(marker, html)
        form_start = html.rindex("<form", 0, html.index(marker))
        form_end = html.index("</form>", form_start)

        before_pos = html.index("change_form_outer_before_template 注入点")
        after_pos = html.index("change_form_outer_after_template 注入点")

        self.assertLess(before_pos, form_start, "outer_before 应在 <form> 之前")
        self.assertGreater(after_pos, form_end, "outer_after 应在 </form> 之后")

    def test_template_attributes_are_class_attributes(self):
        # 与 list_sections / conditional_fields 不同，这六个是**类属性**
        for attr in (
            "list_before_template",
            "list_after_template",
            "change_form_before_template",
            "change_form_after_template",
            "change_form_outer_before_template",
            "change_form_outer_after_template",
        ):
            with self.subTest(attr=attr):
                self.assertTrue(hasattr(ModelAdmin, attr))

    def test_injection_not_in_popup(self):
        # change_list.html 里条件是 `and not is_popup`；
        # 这里用 popup=1 复查一次，确认注入点消失。
        response = self.client.get("/admin/workshop/project/?_popup=1")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("list_before_template", response.content.decode())


class WarnUnsavedFormTests(AdminTestCase):
    """第 16 讲：warn_unsaved_form 的类名钩子。"""

    def test_flag_renders_class(self):
        self.assertTrue(ProjectAdmin.warn_unsaved_form)
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("warn-unsaved-form", html)

    def test_task_admin_does_not_set_flag(self):
        html = self.get_html(f"/admin/workshop/task/{self.task.pk}/change/")
        self.assertNotIn("warn-unsaved-form", html)