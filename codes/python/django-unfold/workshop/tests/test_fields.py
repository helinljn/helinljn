"""第 14 讲 8.3 节：``unfold/fields.py`` 的 4 个类。

要固定的关键事实（都是本机实测）：

1. ``AutocompleteFieldMixin.__init__`` 的第一个位置参数是 **URL name**
2. 它只负责注入 ``data-ajax--url``，其余交给父类
3. ``UnfoldAdminJSONSchemaField`` **不需要** ``jsonschema`` 包
4. 两个 JSONSchemaField 不是一回事（表单字段 vs 模型字段）
"""

from __future__ import annotations

import importlib.util

from django import forms
from django.test import SimpleTestCase, TestCase

from unfold.fields import (
    AutocompleteFieldMixin,
    UnfoldAdminAutocompleteModelChoiceField,
    UnfoldAdminJSONSchemaField,
    UnfoldAdminMultipleAutocompleteModelChoiceField,
)

from workshop.fields_demo import (
    TAG_SCHEMA,
    ManualAutocompleteForm,
    TagMetaForm,
    describe_field_layers,
)


class AutocompleteFieldMixinTests(SimpleTestCase):
    def test_url_path_is_first_positional_arg(self):
        """签名是 (self, url_path, *args, **kwargs)，url_path 必须能按位置传。"""
        field = UnfoldAdminAutocompleteModelChoiceField(
            "admin:autocomplete", queryset=None
        )
        self.assertEqual(field.url_path, "admin:autocomplete")

    def test_widget_attrs_injects_ajax_url(self):
        field = UnfoldAdminAutocompleteModelChoiceField(
            "admin:autocomplete", queryset=None
        )
        attrs = field.widget_attrs(field.widget)
        self.assertEqual(attrs, {"data-ajax--url": "/admin/autocomplete/"})

    def test_mixin_is_shared_by_both_fields(self):
        for cls in (
            UnfoldAdminAutocompleteModelChoiceField,
            UnfoldAdminMultipleAutocompleteModelChoiceField,
        ):
            with self.subTest(cls=cls.__name__):
                self.assertTrue(issubclass(cls, AutocompleteFieldMixin))

    def test_single_is_modelchoice_multiple_is_modelmultiplechoice(self):
        self.assertTrue(
            issubclass(UnfoldAdminAutocompleteModelChoiceField, forms.ModelChoiceField)
        )
        self.assertTrue(
            issubclass(
                UnfoldAdminMultipleAutocompleteModelChoiceField,
                forms.ModelMultipleChoiceField,
            )
        )


class JSONSchemaFieldTests(SimpleTestCase):
    def test_schema_is_first_positional_arg(self):
        field = UnfoldAdminJSONSchemaField({"type": "object"})
        self.assertEqual(field.schema, {"type": "object"})

    def test_widget_attrs_contains_schema(self):
        field = UnfoldAdminJSONSchemaField({"type": "object"})
        self.assertEqual(field.widget_attrs(field.widget)["schema"], {"type": "object"})

    def test_form_field_is_a_jsonfield(self):
        self.assertTrue(issubclass(UnfoldAdminJSONSchemaField, forms.JSONField))

    def test_does_not_require_jsonschema_package(self):
        """⚠ 这是最容易误解的一点：表单字段层**不需要** jsonschema。"""
        # 本机确实没装（若装了，这条断言会提醒我们去更新讲义）
        self.assertIsNone(importlib.util.find_spec("jsonschema"))

        # 即便如此，字段照样能构造和取 attrs
        field = UnfoldAdminJSONSchemaField(TAG_SCHEMA)
        self.assertEqual(field.widget_attrs(field.widget)["schema"], TAG_SCHEMA)

    def test_model_field_is_a_different_class(self):
        """两个 JSONSchemaField 名字一样、位置不同，别混淆。"""
        from unfold.fields import UnfoldAdminJSONSchemaField as FormField
        from unfold.models.fields import JSONSchemaField as ModelField

        self.assertIsNot(FormField, ModelField)
        self.assertTrue(issubclass(FormField, forms.JSONField))
        self.assertFalse(issubclass(FormField, ModelField))


class FieldsDemoFormTests(TestCase):
    """工程里那份示例表单要真的能构造、能取到预期的层信息。"""

    def test_manual_autocomplete_form_layers(self):
        form = ManualAutocompleteForm()
        info = describe_field_layers(form.fields["project"])

        self.assertEqual(info["form_field"], "UnfoldAdminAutocompleteModelChoiceField")
        self.assertEqual(
            info["widget"], "UnfoldAdminAutocompleteModelChoiceFieldWidget"
        )
        self.assertEqual(info["url_path"], "admin:autocomplete")
        self.assertEqual(info["attrs"], {"data-ajax--url": "/admin/autocomplete/"})

    def test_multiple_field_uses_multiple_widget(self):
        form = ManualAutocompleteForm()
        info = describe_field_layers(form.fields["tags"])
        self.assertEqual(
            info["widget"], "UnfoldAdminMultipleAutocompleteModelChoiceFieldWidget"
        )

    def test_json_schema_form_layers(self):
        form = TagMetaForm()
        info = describe_field_layers(form.fields["meta"])
        self.assertEqual(info["form_field"], "UnfoldAdminJSONSchemaField")
        self.assertIn("schema", info["attrs"])

    def test_declarative_form_has_plain_widget(self):
        """对照：普通 ModelChoiceField 不会自动变成 autocomplete。"""
        from workshop.fields_demo import DeclarativeVsManualForm

        form = DeclarativeVsManualForm()
        info = describe_field_layers(form.fields["project_declarative"])
        self.assertEqual(info["form_field"], "ModelChoiceField")
        # 没有 url_path，也不会有 data-ajax--url
        self.assertNotIn("url_path", info)
