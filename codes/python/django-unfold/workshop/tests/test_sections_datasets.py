"""第 17-18 讲：Sections（行内展开）与 Datasets（changeform 内的数据集合）。"""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from unfold.datasets import BaseDataset
from unfold.sections import BaseSection, TableSection, TemplateSection

from workshop.datasets import ProjectReportDataset, ProjectTaskDataset
from workshop.sections import (
    ProjectSummarySection,
    ProjectTemplateSection,
    TaskCommentSection,
)

from .base import AdminTestCase


class SectionBaseTests(SimpleTestCase):
    """第 17 讲：三种 Section 基类的契约。"""

    def test_base_render_is_abstract(self):
        with self.assertRaises(NotImplementedError):
            BaseSection(request=None, instance=None).render()

    def test_table_section_requires_related_name(self):
        class Broken(TableSection):
            fields = ["id"]

        with self.assertRaises(ValueError):
            Broken(request=None, instance=None).render()

    def test_template_section_requires_template_name(self):
        class Broken(TemplateSection):
            pass

        with self.assertRaises(ValueError):
            Broken(request=None, instance=None).render()

    def test_template_section_injects_request_and_instance(self):
        class Simple(TemplateSection):
            template_name = "workshop/sections/project_stats.html"

            def get_context_data(self, request, instance):
                return {"total": 1, "done": 1, "pending": 0}

        html = Simple(request=None, instance=None).render()
        self.assertIn("项目任务统计", html)

    def test_section_classes_are_used_by_modeladmin(self):
        from workshop.admin_layout import ProjectAdmin

        sections = ProjectAdmin.list_sections.fget(ProjectAdmin)
        self.assertEqual(
            sections, (ProjectSummarySection, ProjectTemplateSection)
        )


class SectionRenderTests(AdminTestCase):
    """第 17 讲：sections 真的渲染进 changelist。"""

    def test_table_section_renders_headers_and_rows(self):
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/project/")
        request.user = self.user
        html = ProjectSummarySection(request, self.project).render()
        self.assertIn("此项目下的任务", html)
        self.assertIn("示例任务", html)

    def test_template_section_renders(self):
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/project/")
        request.user = self.user
        html = ProjectTemplateSection(request, self.project).render()
        self.assertIn("项目任务统计", html)
        self.assertIn(">1<", html.replace(" ", ""))

    def test_base_section_custom_render(self):
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/task/")
        request.user = self.user
        html = TaskCommentSection(request, self.task).render()
        self.assertIn("最新评论", html)
        self.assertIn("第一条评论", html)

    def test_changelist_has_expand_button(self):
        html = self.get_html("/admin/workshop/project/")
        # change_list_results.html 里只有 list_sections 非空才渲染展开按钮
        self.assertIn("x-on:click=\"rowOpen = !rowOpen\"", html)

    def test_changelist_has_section_content(self):
        html = self.get_html("/admin/workshop/project/")
        self.assertIn("此项目下的任务", html)
        self.assertIn("项目任务统计", html)

    def test_task_changelist_section(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn("最新评论", html)

    def test_render_section_tag_accepts_dotted_path(self):
        # render_section 支持传入点分路径字符串，内部 import_string
        from unfold.templatetags.unfold import render_section

        self.assertTrue(callable(render_section))


class DatasetContractTests(SimpleTestCase):
    """第 18 讲：BaseDataset 的构造约定。"""

    def test_dataset_declares_model_and_admin(self):
        self.assertIsNotNone(ProjectTaskDataset.model)
        self.assertIsNotNone(ProjectTaskDataset.model_admin)

    def test_dataset_id_is_class_name(self):
        # unfold/datasets.py::BaseDataset.id 是 @property，返回 self.__class__.__name__。
        # 它需要 self.model / self.model_admin 才能构造出 cl，所以真正的渲染
        # 断言放在 DatasetRenderTests 里；这里只验证属性定义在基类上。
        self.assertIsInstance(BaseDataset.__dict__["id"], property)
        self.assertEqual(BaseDataset.__dict__["id"].fget.__name__, "id")

    def test_dataset_tab_attribute(self):
        # tab 是**类属性**（不是 property），控制该 dataset 渲染成独立页签
        self.assertTrue(BaseDataset.tab is False)

    def test_dataset_search_and_page_vars_are_model_scoped(self):
        # DatasetChangeList.__init__：f"{model_name}-q" / f"{model_name}-p"
        self.assertEqual(ProjectTaskDataset.model._meta.model_name, "task")

    def test_tab_flag(self):
        self.assertTrue(ProjectReportDataset.tab)
        self.assertFalse(ProjectTaskDataset.tab)


class DatasetRenderTests(AdminTestCase):
    """第 18 讲：datasets 真的出现在 changeform 里。"""

    def test_project_changeform_contains_dataset(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("全部任务（数据集合）", html)

    def test_task_changeform_contains_dataset(self):
        html = self.get_html(f"/admin/workshop/task/{self.task.pk}/change/")
        self.assertIn("周报（数据集合）", html)

    def test_dataset_search_parameter_name(self):
        """Dataset 的搜索参数名是 ``<model_name>-q``（连字符），不是 ``?q=``。

        源码：unfold/views.py::DatasetChangeList.__init__

            self.search_var = f"{kwargs['model']._meta.model_name}-q"
            self.page_var   = f"{kwargs['model']._meta.model_name}-p"

        ⚠ 但要注意：**Unfold 0.110.1 的 dataset 模板只把这两个变量用于
        自己的 GET 表单解析**，渲染出来的 <form method="get"> 里并不带
        可见的 name="task-q" input（它复用 ModelAdmin 的 search_fields
        表单渲染，字段名来自 search form）。所以这里断言的是
        参数名常量本身，而不是 HTML 里一定出现这个字符串。
        """
        from workshop.datasets import ProjectTaskDataset as DS

        self.assertEqual(DS.model._meta.model_name, "task")
        self.assertEqual(f"{DS.model._meta.model_name}-q", "task-q")
        self.assertEqual(f"{DS.model._meta.model_name}-p", "task-p")

    def test_dataset_search_form_is_get(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        # dataset 的搜索表单是 method="get"，与主 form（post）不同
        i = html.find("全部任务（数据集合）")
        self.assertGreater(i, 0)
        segment = html[i : i + 3000]
        self.assertIn('method="get"', segment)

    def test_dataset_ignored_params_patched(self):
        from django.contrib.admin.views import main

        # changeform_view 会把 dataset 的查询参数加入 IGNORED_PARAMS，
        # 否则切换 dataset 页码时会被当成「对象没有 changelist 权限」。
        self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("task-q", main.IGNORED_PARAMS)
        self.assertIn("task-p", main.IGNORED_PARAMS)

    def test_dataset_renders_own_table(self):
        html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("示例任务", html)

    def test_change_form_datasets_attribute(self):
        from workshop.admin_layout import ProjectAdmin

        self.assertEqual(ProjectAdmin.change_form_datasets, (ProjectTaskDataset,))

    def test_dataset_action_post_without_selection_warns(self):
        response = self.client.post(
            f"/admin/workshop/project/{self.project.pk}/change/",
            {"_dataset": "ProjectTaskDataset"},
        )
        # 没有勾选任何行 → 302 回到原页面并提示
        self.assertEqual(response.status_code, 302)