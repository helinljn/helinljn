"""第 10-11 讲：高级过滤器。

测试重点不是「页面能打开」，而是：

    1. 每个过滤器类的**形态**（SimpleListFilter vs FieldListFilter）；
    2. 参数解析（``lookup_choices`` / ``used_parameters`` / ``value()``）；
    3. 类型约束（如 RangeNumericFilter 遇到非数值字段抛 TypeError）；
    4. 渲染约束（模板必须由 unfold.contrib.filters 提供）。
"""

from __future__ import annotations

from django.contrib import admin as django_admin
from django.contrib.admin.sites import site
from django.http import QueryDict
from django.test import RequestFactory, SimpleTestCase

from unfold.contrib.filters.admin import (
    AutocompleteSelectFilter,
    BooleanRadioFilter,
    CheckboxFilter,
    ChoicesCheckboxFilter,
    ChoicesDropdownFilter,
    ChoicesRadioFilter,
    DropdownFilter,
    FieldTextFilter,
    RangeDateFilter,
    RangeDateTimeFilter,
    RangeNumericFilter,
    RelatedDropdownFilter,
    SingleNumericFilter,
    SliderNumericFilter,
    TextFilter,
)

from workshop.admin_filters import (
    PriorityCheckboxFilter,
    StatusDropdownFilter,
    TitleKeywordFilter,
)
from workshop.admin_task import TaskAdmin

from .base import AdminTestCase


class FilterFormTests(SimpleTestCase):
    """第 10 讲：过滤器类的形态判定。"""

    SIMPLE_FILTERS = (
        DropdownFilter,
        CheckboxFilter,
        TextFilter,
        StatusDropdownFilter,
        PriorityCheckboxFilter,
        TitleKeywordFilter,
    )

    FIELD_FILTERS = (
        FieldTextFilter,
        SingleNumericFilter,
        RangeNumericFilter,
        SliderNumericFilter,
        RangeDateFilter,
        RangeDateTimeFilter,
        BooleanRadioFilter,
        ChoicesDropdownFilter,
        ChoicesRadioFilter,
        ChoicesCheckboxFilter,
        RelatedDropdownFilter,
        AutocompleteSelectFilter,
    )

    def test_simple_filters_inherit_simple_list_filter(self):
        for cls in self.SIMPLE_FILTERS:
            with self.subTest(cls=cls.__name__):
                self.assertTrue(issubclass(cls, django_admin.SimpleListFilter))

    def test_field_filters_inherit_field_list_filter(self):
        for cls in self.FIELD_FILTERS:
            with self.subTest(cls=cls.__name__):
                self.assertTrue(issubclass(cls, django_admin.FieldListFilter))

    def test_field_filters_are_not_simple_list_filters(self):
        # 形态混淆是本节最常见的错误；这里把事实固定下来
        for cls in (RangeNumericFilter, SliderNumericFilter):
            with self.subTest(cls=cls.__name__):
                self.assertFalse(issubclass(cls, django_admin.SimpleListFilter))

    def test_custom_simple_filter_lookups(self):
        rf = RequestFactory().get("/admin/workshop/project/")
        model_admin = site._registry[self._model()]
        # 要点：SimpleListFilter.__init__ 会对 params 做 params.pop(...)，
        # 直接传 rf.GET 会拿到 immutable 的 QueryDict 而抛 AttributeError。
        # 真实调用链里 cl.get_filters() 传的是 mutable 的 request.GET.copy()。
        filt = StatusDropdownFilter(rf, {}, self._model(), model_admin)
        self.assertEqual(
            list(filt.lookups(rf, model_admin)),
            [("planning", "规划中"), ("active", "进行中"), ("paused", "已暂停"), ("done", "已完成")],
        )

    @staticmethod
    def _model():
        from workshop.models import Project

        return Project

    def test_checkbox_filter_value_uses_getlist(self):
        params = QueryDict(mutable=True)
        params.setlist("priority", ["high", "urgent"])
        rf = RequestFactory().get("/admin/workshop/task/", {"priority": ["high", "urgent"]})
        from workshop.models import Task

        model_admin = site._registry[Task]
        filt = PriorityCheckboxFilter(rf, params, Task, model_admin)
        self.assertEqual(filt.value(), ["high", "urgent"])

    def test_text_filter_value(self):
        params = QueryDict(mutable=True)
        params["title"] = "迁移"
        rf = RequestFactory().get("/admin/workshop/task/", {"title": "迁移"})
        from workshop.models import Task

        model_admin = site._registry[Task]
        filt = TitleKeywordFilter(rf, params, Task, model_admin)
        self.assertEqual(filt.value(), "迁移")


class FilterInstantiationTests(AdminTestCase):
    """第 11 讲：FieldListFilter 的真实构造依赖 cl（ChangeList）。"""

    def change_list(self, url="/admin/workshop/project/"):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        # 记下 request：SimpleListFilter 的某些子类（如 MultipleDropdownFilter）
        # 会在 __init__ 里读 request.GET，get_filters() 必须收到真实的 request。
        self.last_request = response.wsgi_request
        return response.context["cl"]

    def test_project_filters_instantiated(self):
        cl = self.change_list()
        filters = cl.get_filters(self.last_request)
        self.assertTrue(filters, "项目的 list_filter 未产生任何过滤器实例")

    def test_task_filters_instantiated(self):
        cl = self.change_list("/admin/workshop/task/")
        # ⚠ 必须传真实的 request（而不是 []）：
        #   MultipleDropdownFilter.__init__ 会读 self.request.GET，
        #   传 list 会抛 AttributeError: 'list' object has no attribute 'GET'
        filters = cl.get_filters(self.last_request)
        self.assertTrue(filters)

    def test_range_numeric_filter_rejects_non_numeric_field(self):
        """把 RangeNumericFilter 挂到日期字段上，实例化时会抛 TypeError。

        注意：直接 new 一个 FieldListFilter 是**行不通**的，因为
        ``admin.ListFilter.__init__`` 先从 field 取 title。真实路径是
        ``ChangeList.get_filters()`` → ``FieldListFilter.create()``，
        那里 title 已就绪，随后才进入 Unfold 的类型检查。
        """
        from workshop.admin_task import TaskAdmin
        from workshop.models import Task

        original = TaskAdmin.list_filter
        TaskAdmin.list_filter = (("due_date", RangeNumericFilter),)
        try:
            model_admin = site._registry[Task]
            model_admin.list_filter = TaskAdmin.list_filter
            with self.assertRaises(TypeError):
                self.client.get("/admin/workshop/task/")
        finally:
            TaskAdmin.list_filter = original
            site._registry[Task].list_filter = original

    def test_range_date_filter_rejects_non_date_field(self):
        from workshop.admin_task import TaskAdmin
        from workshop.models import Task

        original = TaskAdmin.list_filter
        TaskAdmin.list_filter = (("estimate_hours", RangeDateFilter),)
        try:
            site._registry[Task].list_filter = TaskAdmin.list_filter
            with self.assertRaises(TypeError):
                self.client.get("/admin/workshop/task/")
        finally:
            TaskAdmin.list_filter = original
            site._registry[Task].list_filter = original

    def test_query_string_filters_queryset(self):
        response = self.client.get(
            "/admin/workshop/task/", {"priority__exact": ["high", "urgent"]}
        )
        self.assertEqual(response.status_code, 200)
        cl = response.context["cl"]
        self.assertLessEqual(cl.result_count, 1)

    def test_list_filter_submit_flag(self):
        from workshop.models import Task

        self.assertTrue(TaskAdmin.list_filter_submit)
        self.assertTrue(TaskAdmin.list_filter_sheet)

    def test_filter_templates_come_from_contrib(self):
        for name in (
            "unfold/filters/filters_field.html",
            "unfold/filters/filters_numeric_range.html",
            "unfold/filters/filters_numeric_slider.html",
            "unfold/filters/filters_date_range.html",
            "unfold/filters/filters_datetime_range.html",
        ):
            with self.subTest(template=name):
                from django.template.loader import get_template

                origin = get_template(name).origin.name.replace("\\", "/")
                self.assertIn("unfold/contrib/filters", origin)

    def test_filter_panel_rendered(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn("changelist-filter", html)


class AllFilterClassesCoveredTests(SimpleTestCase):
    """第 10 讲 3.3 节：23 个类要么直接挂载、要么被子类化，不允许"漏讲"。"""

    def _mounted_names(self):
        from workshop.admin_filters import PROJECT_LIST_FILTER, TASK_LIST_FILTER

        def name_of(item):
            if isinstance(item, tuple):
                return item[1].__name__
            return getattr(item, "__name__", str(item))

        return {name_of(i) for i in (*PROJECT_LIST_FILTER, *TASK_LIST_FILTER)}

    def test_every_exported_class_is_used(self):
        """每个可用类都应"直接挂载 / 被子类化 / 显式列为 extra"三者之一。"""
        import unfold.contrib.filters.admin as f

        from workshop.admin_filters import EXTRA_FILTER_CLASSES_FOR_DOCS

        mounted = self._mounted_names()
        # 挂载项里出现的类，连同它们的全部基类，算作"已使用"
        used = set()
        for name in mounted:
            cls = getattr(f, name, None)
            if cls is None:  # 本地子类（workshop.admin_filters 里定义的）
                from workshop import admin_filters as local

                cls = getattr(local, name)
            used.update(c.__name__ for c in cls.__mro__)

        # 显式标注为"仅讲义演示"的也算已交代
        used.update(c.__name__ for c in EXTRA_FILTER_CLASSES_FOR_DOCS)

        exported = {n for n in f.__all__ if hasattr(f, n)}
        missing = sorted(exported - used)
        self.assertEqual(
            missing,
            [],
            f"这些类既没挂载、没被子类化、也没列进 EXTRA_FILTER_CLASSES_FOR_DOCS：{missing}",
        )

    def test_three_classes_documented_as_extra(self):
        """明确"未挂载"的类必须和讲义说法一致（3 个）。"""
        from workshop.admin_filters import EXTRA_FILTER_CLASSES_FOR_DOCS

        names = sorted(c.__name__ for c in EXTRA_FILTER_CLASSES_FOR_DOCS)
        self.assertEqual(
            names,
            [
                "AllValuesCheckboxFilter",
                "MultipleChoicesDropdownFilter",
                "RangeNumericListFilter",
            ],
        )

    def test_mount_counts(self):
        """ProjectAdmin 10 项、TaskAdmin 16 项，合计 26 个挂载项。"""
        from workshop.admin_filters import PROJECT_LIST_FILTER, TASK_LIST_FILTER

        self.assertEqual(len(PROJECT_LIST_FILTER), 10)
        self.assertEqual(len(TASK_LIST_FILTER), 16)


class NewlyMountedFiltersRenderTests(AdminTestCase):
    """第 10 讲 3.3 节：三个原本没挂的类现在真的渲染在页面上。"""

    def test_radio_filter_renders(self):
        html = self.get_html("/admin/workshop/project/")
        self.assertIn("status_radio", html)
        self.assertIn("状态（单选）", html)

    def test_multiple_dropdown_filter_renders(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn("priority_multi", html)
        self.assertIn("优先级（多选下拉）", html)

    def test_related_checkbox_filter_renders(self):
        html = self.get_html("/admin/workshop/task/")
        # RelatedCheckboxFilter 用 project 字段生成复选框组
        self.assertIn("project", html)