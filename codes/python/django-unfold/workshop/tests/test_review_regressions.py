"""第 08、10、18 讲的「易错点」回归测试。

这个文件里的每条用例都对应讲义里一处**曾经写错、经实测订正**的断言。
目的是防止文档与代码再次脱节——如果 Unfold 升级后行为变了，这里会先红。

对应讲义：

    第 08 讲 3.5 节     main.IGNORED_PARAMS 的写法（不是追加）
    第 09 讲 4.6/4.7 节 wrapper_class 作用于 <th>；image 是死参数
    第 10 讲 10.2-③    list_filter_options.horizontal 有效
    第 18 讲 6.2/6.3 节 IGNORED_PARAMS 覆盖而非累积、跨模型互挤
"""

from __future__ import annotations

import inspect

from django.contrib.admin.sites import site
from django.contrib.admin.views import main
from django.test import Client, RequestFactory, SimpleTestCase

from workshop.models import Project, Task

from .base import AdminTestCase


class IgnoredParamsTests(AdminTestCase):
    """第 18 讲 6.2 / 6.3：IGNORED_PARAMS 的**覆盖**语义。"""

    BASE = ("all", "o", "q", "_facets", "_popup", "_to_field")

    def test_patch_writes_dataset_params(self):
        self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("task-q", main.IGNORED_PARAMS)
        self.assertIn("task-p", main.IGNORED_PARAMS)
        self.assertIn("_changelist_filters", main.IGNORED_PARAMS)

    def test_does_not_accumulate(self):
        """两次相同请求，长度相同——不是"每次追加"。"""
        self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
        first = len(main.IGNORED_PARAMS)
        self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertEqual(len(main.IGNORED_PARAMS), first)
        self.assertEqual(first, len(self.BASE) + 3)

    def test_resets_when_model_has_no_dataset(self):
        """访问没有 dataset 的模型，会写回基线元组。"""
        from workshop.models import Comment

        self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("task-q", main.IGNORED_PARAMS)

        comment = Comment.objects.create(task=self.task, body="x")
        self.client.get(f"/admin/workshop/comment/{comment.pk}/change/")
        self.assertNotIn("task-q", main.IGNORED_PARAMS)
        self.assertEqual(len(main.IGNORED_PARAMS), len(self.BASE))

    def test_cross_model_displacement(self):
        """两个模型都挂 dataset 时，后请求的挤掉先前那个（真实缺陷）。"""
        from workshop.models import Task as T

        self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
        self.assertIn("task-q", main.IGNORED_PARAMS)

        self.client.get(f"/admin/workshop/task/{T.objects.first().pk}/change/")
        self.assertIn("weeklyreport-q", main.IGNORED_PARAMS)
        self.assertNotIn("task-q", main.IGNORED_PARAMS)

    def test_rhs_uses_import_time_snapshot(self):
        """源码右侧用的是 import 时绑定的元组，不是 main.IGNORED_PARAMS。"""
        from unfold.mixins import dataset_model_admin as dma

        self.assertEqual(dma.IGNORED_PARAMS, self.BASE)


class DisplayDecoratorAttributeTests(SimpleTestCase):
    """第 09 讲 4.6 / 4.7：@display 的属性到底被谁消费。"""

    def test_items_for_result_reads_formatting(self):
        from unfold.templatetags import unfold_list

        src = inspect.getsource(unfold_list.items_for_result)
        self.assertIn("formatting", src)

    def test_items_for_result_does_not_read_wrapper_class(self):
        from unfold.templatetags import unfold_list

        src = inspect.getsource(unfold_list.items_for_result)
        self.assertNotIn("wrapper_class", src)

    def test_result_headers_reads_wrapper_class(self):
        from unfold.templatetags import unfold_list

        src = inspect.getsource(unfold_list.result_headers)
        self.assertIn("wrapper_class", src)

    def test_image_attribute_is_written_but_never_read(self):
        """``image=True`` 在 0.110.1 里是死参数。

        判据：全包里只有 ``decorators.py`` **写** ``func.image``，
        没有任何地方**读** ``attr.image`` / ``hasattr(attr, "image")``。

        注意别把 ``LOGIN.image`` / ``SITE_ICON`` 这些配置键算进来——
        它们与 ``@display`` 无关，所以这里匹配的是 ``attr.image`` 形式。
        """
        import re
        from pathlib import Path

        import unfold

        root = Path(unfold.__file__).parent
        reads = []
        pattern = re.compile(r"(?:attr|field|func|method)\s*\.\s*image\b")
        for path in root.rglob("*.py"):
            if "__pycache__" in str(path):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if pattern.search(text) or 'hasattr(attr, "image")' in text:
                # decorators.py 里是 func.image = image（写），排除赋值行
                lines = [
                    ln for ln in text.splitlines()
                    if pattern.search(ln) and "=" not in ln.split("image")[1][:2]
                ]
                if lines:
                    reads.append((path.name, lines[:2]))
        self.assertEqual(reads, [], "image 属性不应有任何读取点")


class ListFilterOptionsTests(AdminTestCase):
    """第 10 讲：list_filter_options 的 label 与 horizontal 都有效。"""

    def _cl(self, url):
        response = self.client.get(url)
        # ⚠ 非 RequestFactory 场景下 response.context 可能为 None，要用 context_data
        return response.context_data["cl"]

    def test_horizontal_filter_selected(self):
        from unfold.templatetags.unfold_list import unfold_horizontal_filters

        model_admin = site._registry[Project]
        model_admin.list_filter_options = {"status": {"horizontal": True}}
        try:
            cl = self._cl("/admin/workshop/project/")
            names = [type(s).__name__ for s in unfold_horizontal_filters(cl)]
            self.assertIn("StatusDropdownFilter", names)
        finally:
            model_admin.list_filter_options = {}

    def test_label_rendered(self):
        model_admin = site._registry[Project]
        model_admin.list_filter_options = {"status": {"label": "状态X"}}
        try:
            html = self.get_html("/admin/workshop/project/")
            self.assertIn("状态X", html)
        finally:
            model_admin.list_filter_options = {}

    def test_horizontal_form_marker(self):
        model_admin = site._registry[Project]
        model_admin.list_filter_options = {"status": {"horizontal": True}}
        try:
            html = self.get_html("/admin/workshop/project/")
            self.assertIn('oninput="this.submit()"', html)
        finally:
            model_admin.list_filter_options = {}

    def test_vertical_picks_the_rest(self):
        from unfold.templatetags.unfold_list import unfold_vertical_filters

        model_admin = site._registry[Project]
        model_admin.list_filter_options = {"status": {"horizontal": True}}
        try:
            cl = self._cl("/admin/workshop/project/")
            names = [type(s).__name__ for s in unfold_vertical_filters(cl)]
            self.assertIn("RangeNumericFilter", names)
            self.assertNotIn("StatusDropdownFilter", names)
        finally:
            model_admin.list_filter_options = {}


class FacetsVariableTests(SimpleTestCase):
    """第 10 讲：facets 的参数名是 ``_facets``，不是 ``facets``。"""

    def test_is_facets_var(self):
        from django.contrib.admin.views.main import IS_FACETS_VAR

        self.assertEqual(IS_FACETS_VAR, "_facets")

    def test_show_facets_default_allows(self):
        from django.contrib.admin.options import ShowFacets

        # show_facets 在 ModelAdmin 上，不在 Model 上
        self.assertIs(site._registry[Task].show_facets, ShowFacets.ALLOW)
        self.assertFalse(hasattr(Task, "show_facets"))

class FormfieldOverridesIsolationTests(SimpleTestCase):
    """第 08 讲：deepcopy 让每个 ModelAdmin 的覆盖表互相独立。"""

    def test_instances_do_not_share_dict(self):
        from django.db import models
        from workshop.models import Comment, Project, Task

        a = site._registry[Project]
        b = site._registry[Task]
        c = site._registry[Comment]
        self.assertIsNot(
            a.formfield_overrides, b.formfield_overrides
        )
        self.assertIsNot(
            b.formfield_overrides, c.formfield_overrides
        )

    def test_mutation_does_not_leak(self):
        from django.db import models
        from unfold.overrides import FORMFIELD_OVERRIDES
        from workshop.models import Project, Task

        a = site._registry[Project]
        b = site._registry[Task]
        original = b.formfield_overrides[models.CharField]["widget"]
        try:
            a.formfield_overrides[models.CharField]["widget"] = "PROBE"
            self.assertIsNot(b.formfield_overrides[models.CharField]["widget"], "PROBE")
            # 全局常量也没被污染
            self.assertIs(
                FORMFIELD_OVERRIDES[models.CharField]["widget"], original
            )
        finally:
            a.formfield_overrides[models.CharField]["widget"] = original


class ChecksDatabaseNotReadyTests(SimpleTestCase):
    """第 08 讲：数据库未就绪时产生 admin.W129（Warning），不是 Error。"""

    def test_operational_error_yields_warning(self):
        from unittest.mock import patch

        from django.core import checks
        from django.db import OperationalError

        from workshop.admin_task import TaskAdmin

        admin_obj = site._registry[Task]
        fn = TaskAdmin.mark_done
        original = fn.allowed_permissions
        fn.allowed_permissions = ["workshop.change_task"]
        try:
            with patch("unfold.checks.Permission") as permission:
                permission.objects.filter.side_effect = OperationalError("not ready")
                errors = admin_obj.checks_class()._check_unfold_action_permission_methods(
                    admin_obj
                )
        finally:
            fn.allowed_permissions = original

        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].id, "admin.W129")
        self.assertIsInstance(errors[0], checks.Warning)
        self.assertNotIsInstance(errors[0], checks.Error)


class RangeNumericListFilterTests(SimpleTestCase):
    """第 11 讲：RangeNumericListFilter 是半成品基类，必须子类化。"""

    def test_is_simple_list_filter(self):
        from django.contrib import admin

        from unfold.contrib.filters.admin import RangeNumericListFilter

        self.assertTrue(issubclass(RangeNumericListFilter, admin.SimpleListFilter))
        self.assertFalse(issubclass(RangeNumericListFilter, admin.FieldListFilter))

    def test_lookups_are_placeholder(self):
        from unfold.contrib.filters.admin import RangeNumericListFilter

        self.assertEqual(
            RangeNumericListFilter.lookups(None, None, None), (("dummy", "dummy"),)
        )

    def test_has_no_title(self):
        from unfold.contrib.filters.admin import RangeNumericListFilter

        self.assertFalse("title" in RangeNumericListFilter.__dict__)
        self.assertFalse("parameter_name" in RangeNumericListFilter.__dict__)


class CrispyBoundaryTests(SimpleTestCase):
    """第 00 / 02 讲：不装 crispy_forms 时，这个边界的**精确**范围。

    - ``unfold/layout.py`` 是全包唯一的 crispy 导入点（Python 层完全不可用）
    - 24 个 ``unfold_crispy/`` 模板里 17 个能加载、7 个因标签库缺失而失败
    """

    def test_layout_module_is_not_importable(self):
        import importlib

        with self.assertRaises(ImportError):
            importlib.import_module("unfold.layout")

    def test_layout_is_the_only_crispy_importer(self):
        from pathlib import Path

        import unfold

        root = Path(unfold.__file__).parent
        importers = set()
        for path in root.rglob("*.py"):
            if "__pycache__" in str(path):
                continue
            if "from crispy_forms" in path.read_text(encoding="utf-8", errors="ignore"):
                importers.add(path.name)
        self.assertEqual(importers, {"layout.py"})

    def test_unfold_crispy_template_loadability(self):
        from pathlib import Path

        import unfold
        from django.template.loader import get_template

        root = Path(unfold.__file__).parent / "templates" / "unfold_crispy"
        ok, failed = 0, []
        for path in root.rglob("*.html"):
            name = "unfold_crispy/" + str(path.relative_to(root)).replace("\\", "/")
            try:
                get_template(name)
                ok += 1
            except Exception:
                failed.append(name)

        self.assertEqual(ok + len(failed), 24)
        self.assertEqual(ok, 17)
        self.assertEqual(len(failed), 7)

    def test_failed_templates_are_the_crispy_ones(self):
        expected = {
            "unfold_crispy/field.html",
            "unfold_crispy/uni_form.html",
            "unfold_crispy/whole_uni_form.html",
            "unfold_crispy/whole_uni_formset.html",
            "unfold_crispy/layout/checkbox.html",
            "unfold_crispy/layout/radio_checkbox_select.html",
            "unfold_crispy/layout/table_inline_formset.html",
        }
        from pathlib import Path

        import unfold
        from django.template.loader import get_template

        root = Path(unfold.__file__).parent / "templates" / "unfold_crispy"
        failed = set()
        for path in root.rglob("*.html"):
            name = "unfold_crispy/" + str(path.relative_to(root)).replace("\\", "/")
            try:
                get_template(name)
            except Exception:
                failed.add(name)
        self.assertEqual(failed, expected)
