"""第 19 讲 4.4 节：自定义组件（register_component / BaseComponent）。

三个必须固定的行为：

1. ``@register_component`` 把类登记进 ``ComponentRegistry``，且重名会抛错
2. ``component_class=`` 走的是 ``create_instance(...).get_context_data(**values)``
3. 组件拿得到 ``request``（这是它相对 ``{% include %}`` 的核心优势）
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.template import RequestContext, Template
from django.test import RequestFactory, SimpleTestCase, TestCase

from unfold.components import BaseComponent, ComponentRegistry, register_component

from workshop.components import (
    ProjectBreakdownComponent,
    TaskKpiComponent,
    build_dashboard_summary,
)


class ComponentRegistryTests(SimpleTestCase):
    def test_components_are_registered_at_setup(self):
        """apps.ready() 里 import 了 workshop.components，所以启动后就在注册表里。"""
        self.assertIn("TaskKpiComponent", ComponentRegistry._registry)
        self.assertIn("ProjectBreakdownComponent", ComponentRegistry._registry)

    def test_register_component_returns_the_class(self):
        """装饰器必须原样返回类，否则 `@register_component` 会让名字变成 None。"""

        class Temp(BaseComponent):
            pass

        returned = register_component(Temp)
        self.assertIs(returned, Temp)

        # 清理，避免影响其他测试
        ComponentRegistry._registry.pop("Temp", None)

    def test_registering_twice_raises(self):
        class Dup(BaseComponent):
            pass

        register_component(Dup)
        try:
            with self.assertRaises(ValueError):
                register_component(Dup)
        finally:
            ComponentRegistry._registry.pop("Dup", None)

    def test_non_base_component_raises(self):
        class NotAComponent:
            pass

        with self.assertRaises(ValueError):
            register_component(NotAComponent)

    def test_unknown_class_name_raises(self):
        with self.assertRaises(ValueError):
            ComponentRegistry.create_instance("NoSuchComponent", request=None)


class BaseComponentContractTests(SimpleTestCase):
    """``BaseComponent`` 只有 4 行：存 request + 原样返回 kwargs。"""

    def test_base_get_context_data_returns_kwargs(self):
        component = BaseComponent(request=None)
        self.assertEqual(component.get_context_data(a=1, b=2), {"a": 1, "b": 2})

    def test_base_stores_request(self):
        sentinel = object()
        component = BaseComponent(request=sentinel)
        self.assertIs(component.request, sentinel)


class TaskKpiComponentTests(TestCase):
    def test_get_context_data_computes_summary(self):
        from workshop.models import Task

        Task.objects.create(title="t1", is_done=True)
        Task.objects.create(title="t2", is_done=False)

        data = TaskKpiComponent(request=None).get_context_data(title="总览")

        # with 传进来的变量必须原样保留
        self.assertEqual(data["title"], "总览")
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["done"], 1)
        self.assertEqual(data["open"], 1)
        self.assertEqual(data["percent"], 50.0)
        self.assertIn("已完成", data["summary"])

    def test_percent_is_zero_when_no_tasks(self):
        data = TaskKpiComponent(request=None).get_context_data()
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["percent"], 0.0)


class ProjectBreakdownComponentTests(TestCase):
    def test_superuser_sees_all_projects(self):
        from workshop.models import Project

        for i in range(5):
            Project.objects.create(code=f"P{i}", name=f"项目{i}")

        request = RequestFactory().get("/admin/")
        request.user = get_user_model()(is_superuser=True, is_staff=True)

        data = ProjectBreakdownComponent(request=request).get_context_data()
        self.assertEqual(len(data["projects"]), 5)
        self.assertFalse(data["limited"])

    def test_non_superuser_is_limited_to_three(self):
        from workshop.models import Project

        for i in range(5):
            Project.objects.create(code=f"P{i}", name=f"项目{i}")

        request = RequestFactory().get("/admin/")
        request.user = get_user_model()(is_superuser=False, is_staff=True)

        data = ProjectBreakdownComponent(request=request).get_context_data()
        self.assertEqual(len(data["projects"]), 3)
        self.assertTrue(data["limited"])


class ComponentRenderingTests(TestCase):
    """端到端：模板里 component_class= 真的能把组件算出的变量渲染出来。"""

    @classmethod
    def setUpTestData(cls):
        from workshop.models import Task

        Task.objects.create(title="done", is_done=True)
        Task.objects.create(title="open", is_done=False)

    def setUp(self):
        self.request = RequestFactory().get("/admin/")
        self.request.user = get_user_model()(is_superuser=True, is_staff=True)

    def render(self, source: str) -> str:
        return Template(source).render(RequestContext(self.request, {}))

    def test_component_class_injects_computed_values(self):
        html = self.render(
            '{% load unfold %}'
            '{% component "unfold/components/card.html" '
            'with component_class="TaskKpiComponent" title="任务总览" %}'
            "{{ summary }}|{{ percent }}"
            "{% endcomponent %}"
        )
        self.assertIn("已完成", html)
        self.assertIn("50.0", html)
        self.assertIn("任务总览", html)  # with 传的 title 仍然生效

    def test_card_wrapper_rendered(self):
        html = self.render(
            '{% load unfold %}'
            '{% component "unfold/components/card.html" '
            'with component_class="TaskKpiComponent" title="X" %}body{% endcomponent %}'
        )
        self.assertIn("bg-white", html)  # card.html 的外层 class

    def test_plain_component_without_class_has_no_computed_values(self):
        """不传 component_class 时，组件逻辑不会执行。"""
        html = self.render(
            '{% load unfold %}'
            '{% component "unfold/components/card.html" with title="Y" %}'
            "[{{ summary }}]"
            "{% endcomponent %}"
        )
        self.assertIn("[]", html)

    def test_unregistered_class_raises(self):
        with self.assertRaises(ValueError):
            self.render(
                '{% load unfold %}'
                '{% component "unfold/components/card.html" '
                'with component_class="Ghost" %}x{% endcomponent %}'
            )


class CallbackVsComponentTests(TestCase):
    """两种方案算出的数字必须一致 —— 否则讲义里的对照表就是错的。"""

    def test_same_numbers_as_dashboard_callback(self):
        from workshop.models import Task

        Task.objects.create(title="a", is_done=True)
        Task.objects.create(title="b", is_done=False)
        Task.objects.create(title="c", is_done=False)

        request = RequestFactory().get("/admin/")
        request.user = get_user_model()(is_superuser=True, is_staff=True)

        from_component = TaskKpiComponent(request=request).get_context_data()
        from_callback = build_dashboard_summary(request)

        for key in ("total", "done", "open", "percent", "summary"):
            self.assertEqual(from_component[key], from_callback[key], key)
