"""自定义字段类（第 14 讲 8.3 节）：``unfold/fields.py`` 里 4 个类的用法。

**先分清三层**，这是本模块存在的意义 —— 很多人只知道 widget 层：

    Model 字段      models.CharField / ForeignKey / models.JSONField
        ↓ formfield()
    Form 字段       forms.CharField / ModelChoiceField / UnfoldAdminJSONSchemaField
        ↓ widget
    Widget          UnfoldAdminTextInputWidget / Select2 / ...

Unfold 在 **Form 字段层** 提供了 4 个东西：

    AutocompleteFieldMixin                        —— 只负责注入 data-ajax--url
    UnfoldAdminAutocompleteModelChoiceField       —— 单选 autocomplete
    UnfoldAdminMultipleAutocompleteModelChoiceField —— 多选 autocomplete
    UnfoldAdminJSONSchemaField                    —— 带 schema 的 JSON 字段

它们和 ``autocomplete_fields`` 的关系值得说清楚：
``ModelAdmin.autocomplete_fields`` 是**声明式**的（Unfold 帮你换 widget）；
而这里的字段类是**手动**指定 —— 当你的字段不在 ``autocomplete_fields``
能覆盖的位置（比如自定义表单、非 ModelAdmin 的普通 Form）时才需要。

对应讲义：第 14 讲 8.3 节。
"""

from __future__ import annotations

from typing import Any

from django import forms

from unfold.fields import (
    UnfoldAdminAutocompleteModelChoiceField,
    UnfoldAdminJSONSchemaField,
    UnfoldAdminMultipleAutocompleteModelChoiceField,
)

from .models import Project, Tag

# ---------------------------------------------------------------------------
# 1. JSON Schema 字段
# ---------------------------------------------------------------------------
# 用途：给 JSONField 一个 schema，前端编辑器据此提示/校验。
#
# ⚠ 本机**没有安装** jsonschema 包，但这个字段**照样能用** ——
#   它只把 schema 塞进 widget 的 attrs，前端用。
#   真正需要 jsonschema 的是 ``unfold.models.fields.JSONSchemaField.validate()``，
#   而那个依赖是**可选**的（缺包时 validate 直接 return）。
TAG_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "title": "名称"},
        "weight": {"type": "integer", "title": "权重", "minimum": 0, "maximum": 10},
    },
    "required": ["name"],
}


class TagMetaForm(forms.Form):
    """演示 ``UnfoldAdminJSONSchemaField`` 的构造签名。

    注意签名是 ``__init__(self, schema, *args, **kwargs)`` ——
    ``schema`` 是**第一个位置参数**，且是必填的。
    """

    meta = UnfoldAdminJSONSchemaField(
        schema=TAG_SCHEMA,
        label="标签元数据",
        required=False,
        help_text="保存后前端会按 schema 校验（本工程未接后端校验）。",
    )


# ---------------------------------------------------------------------------
# 2. Autocomplete 字段（手动版）
# ---------------------------------------------------------------------------
class ManualAutocompleteForm(forms.Form):
    """不用 ``autocomplete_fields``，手动构造 autocomplete 字段。

    第一个位置参数是 **URL name**（不是 URL 路径），
    ``widget_attrs`` 会把它 ``reverse`` 成 ``data-ajax--url``。

    实测：

        f = UnfoldAdminAutocompleteModelChoiceField('admin:autocomplete',
                                                    queryset=Project.objects.all())
        f.widget_attrs(f.widget)   # {'data-ajax--url': '/admin/autocomplete/'}
    """

    project = UnfoldAdminAutocompleteModelChoiceField(
        "admin:autocomplete",
        queryset=Project.objects.all(),
        label="项目（单选 autocomplete）",
        required=False,
    )
    tags = UnfoldAdminMultipleAutocompleteModelChoiceField(
        "admin:autocomplete",
        queryset=Tag.objects.all(),
        label="标签（多选 autocomplete）",
        required=False,
    )


# ---------------------------------------------------------------------------
# 3. 对照：同一个字段用「声明式」vs「手动」
# ---------------------------------------------------------------------------
class DeclarativeVsManualForm(forms.Form):
    """两个字段渲染结果**应该一样**，但配置成本不同。

    - ``project_declarative``：靠 ModelAdmin.autocomplete_fields（隐式）
    - ``project_manual``：自己写字段类（显式）

    本工程主链用的是前者（见 ProjectAdmin.autocomplete_fields）；
    后者只在"表单不在 ModelAdmin 里"时才需要。
    """

    project_declarative = forms.ModelChoiceField(
        queryset=Project.objects.all(),
        label="声明式（自动应用 Unfold widget）",
        required=False,
    )
    project_manual = UnfoldAdminAutocompleteModelChoiceField(
        "admin:autocomplete",
        queryset=Project.objects.all(),
        label="手动（显式指定字段类）",
        required=False,
    )


def describe_field_layers(field: forms.Field) -> dict[str, Any]:
    """调试用：打印一个字段的三层类型与关键属性。

    讲义里用它说明「你改的是哪一层」：

        describe_field_layers(ManualAutocompleteForm().fields["project"])
        # {'form_field': 'UnfoldAdminAutocompleteModelChoiceField',
        #  'widget': 'UnfoldAdminAutocompleteModelChoiceFieldWidget',
        #  'url_path': 'admin:autocomplete',
        #  'attrs': {'data-ajax--url': '/admin/autocomplete/'}}
    """
    info: dict[str, Any] = {
        "form_field": type(field).__name__,
        "widget": type(field.widget).__name__,
    }

    if hasattr(field, "url_path"):
        info["url_path"] = field.url_path

    try:
        info["attrs"] = field.widget_attrs(field.widget)
    except Exception as exc:  # noqa: BLE001 - 仅调试辅助
        info["attrs"] = f"<{type(exc).__name__}: {exc}>"

    return info
