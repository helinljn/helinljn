"""自定义 ModelForm 与 widget 覆盖（第 14 讲）。

要验证两件事：

1. ``ModelAdmin.formfield_overrides`` 如何逐字段覆盖 widget；
2. ``unfold/overrides.py::FORMFIELD_OVERRIDES`` 已经在
   ``FormFieldModelAdminMixin.__init__`` 里预置了**全局默认覆盖**，
   自定义覆盖的优先级要在讲义里说清楚。
"""

from django import forms
from django.utils.translation import gettext_lazy as _

from unfold.contrib.forms.widgets import ArrayWidget
from unfold.widgets import (
    UnfoldAdminSelectWidget,
    UnfoldAdminTextareaWidget,
    UnfoldAdminTextInputWidget,
)

from .models import Project


class ProjectAdminForm(forms.ModelForm):
    """给「标签」字段换一个带提示的多行文本框。

    注意：``tags`` 是 ManyToManyField，Unfold 默认用
    ``UnfoldAdminCheckboxSelectMultipleWidget``；这里换成原生
    ``CheckboxSelectMultiple`` 并加 class，用于对照。
    """

    class Meta:
        model = Project
        fields = "__all__"
        widgets = {
            "code": UnfoldAdminTextInputWidget(
                attrs={"placeholder": "例如 PROJ-001", "class": "font-mono"}
            ),
            # ⚠ 这里故意用 UnfoldAdminTextareaWidget 而不是 Expandable 版本：
            # UnfoldAdminExpandableTextareaWidget.__init__ 会强制 attrs["rows"]=2，
            # 覆盖你自己传的行数（见 unfold/widgets.py）。
            "description": UnfoldAdminTextareaWidget(
                attrs={"rows": 4, "placeholder": "描述项目范围与验收标准"}
            ),
            "status": UnfoldAdminSelectWidget,
        }

    def clean_progress(self):
        value = self.cleaned_data["progress"]
        if value > 100:
            raise forms.ValidationError(_("进度不能超过 100。"))
        return value

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        tags = cleaned.get("tags")

        # 一条自定义业务规则，用来演示 ModelForm 校验错误如何进入 Unfold 的错误样式。
        if status == "done" and not tags:
            raise forms.ValidationError(_("状态为「已完成」时必须至少选择一个标签。"))

        return cleaned


class TagArrayForm(forms.Form):
    """演示 ``unfold.contrib.forms.widgets.ArrayWidget``（需装 contrib.forms）。

    ArrayWidget 继承 ``MultiWidget``，模板是 ``unfold/forms/array.html``，
    内部会把数据渲染成「可增删的多行输入」。它的 ``__init__`` 接受
    ``widget_class`` 或 ``choices`` 决定每一行用什么控件。
    """

    labels = forms.Field(
        label=_("标签示例"),
        required=False,
        widget=ArrayWidget(
            widget_class=UnfoldAdminTextInputWidget,
            attrs={"placeholder": "输入一个标签"},
        ),
    )