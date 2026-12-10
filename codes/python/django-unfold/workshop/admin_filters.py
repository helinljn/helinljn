"""高级过滤器：`unfold.contrib.filters.admin` 里的全部类，集中在一处演示。

对应讲义第 10、11 讲。素材来自本机安装的
``site-packages/unfold/contrib/filters/admin/``：

    dropdown_filters.py
        DropdownFilter / MultipleDropdownFilter
        ChoicesDropdownFilter / MultipleChoicesDropdownFilter
        RelatedDropdownFilter / MultipleRelatedDropdownFilter
    choice_filters.py
        RadioFilter / CheckboxFilter
        ChoicesRadioFilter / ChoicesCheckboxFilter
        RelatedCheckboxFilter / AllValuesCheckboxFilter / BooleanRadioFilter
    numeric_filters.py
        SingleNumericFilter / RangeNumericFilter / RangeNumericListFilter
        SliderNumericFilter
    datetime_filters.py
        RangeDateFilter / RangeDateTimeFilter
    text_filters.py
        TextFilter / FieldTextFilter
    autocomplete_filters.py
        AutocompleteSelectFilter / AutocompleteSelectMultipleFilter

**用法约定**：Unfold 的过滤器**有两种形态**，混用会报错：

1. ``admin.SimpleListFilter`` 子类（DropdownFilter / RadioFilter /
   CheckboxFilter / TextFilter）—— 放进 ``list_filter`` 时**直接写类名**，
   不需要元组。
2. ``admin.FieldListFilter`` 子类（所有 ``Range*`` / ``Single*`` / ``Slider*`` /
   ``FieldTextFilter`` / ``Choices*Filter`` / ``Related*Filter``）——
   必须写成 ``("字段名", 类名)`` 元组，因为它们的 ``__init__`` 需要
   ``(field, field_path)``。

写错形态的典型报错是 TypeError: __init__() missing N required positional arguments。
"""

from unfold.contrib.filters.admin import (
    AllValuesCheckboxFilter,
    AutocompleteSelectFilter,
    AutocompleteSelectMultipleFilter,
    BooleanRadioFilter,
    CheckboxFilter,
    ChoicesCheckboxFilter,
    ChoicesDropdownFilter,
    ChoicesRadioFilter,
    DropdownFilter,
    FieldTextFilter,
    MultipleChoicesDropdownFilter,
    MultipleDropdownFilter,
    MultipleRelatedDropdownFilter,
    RadioFilter,
    RangeDateFilter,
    RangeDateTimeFilter,
    RangeNumericFilter,
    RangeNumericListFilter,
    RelatedCheckboxFilter,
    RelatedDropdownFilter,
    SingleNumericFilter,
    SliderNumericFilter,
    TextFilter,
)

from .models import Priority, ProjectStatus


# ---------------------------------------------------------------------------
# 形态 1：SimpleListFilter 子类（直接写类名）
# ---------------------------------------------------------------------------
class StatusDropdownFilter(DropdownFilter):
    """自己实现 ``lookup_choices`` 的 SimpleListFilter。

    ``DropdownFilter`` 继承 ``admin.SimpleListFilter``，模板是
    ``unfold/filters/filters_field.html``，表单是 ``DropdownForm``。
    """

    title = "状态（下拉）"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return ProjectStatus.choices

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(status=self.value())
        return queryset


class PriorityCheckboxFilter(CheckboxFilter):
    """多选复选框。``CheckboxFilter`` 重写了 ``value()`` 返回 ``getlist``。"""

    title = "优先级（多选）"
    parameter_name = "priority"

    def lookups(self, request, model_admin):
        return Priority.choices

    def queryset(self, request, queryset):
        values = self.value()
        if values:
            return queryset.filter(priority__in=values)
        return queryset


class TitleKeywordFilter(TextFilter):
    """文本框搜索。``TextFilter.lookups()`` 返回空元组，由表单自己取值。"""

    title = "标题关键词"
    parameter_name = "title"

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(title__icontains=self.value())
        return queryset


class StatusRadioFilter(RadioFilter):
    """单选按钮组。与 ``DropdownFilter`` 同源，只是换了个模板。"""

    title = "状态（单选）"
    parameter_name = "status_radio"

    def lookups(self, request, model_admin):
        return ProjectStatus.choices

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(status=self.value())
        return queryset


class PriorityMultiDropdownFilter(MultipleDropdownFilter):
    """``<select multiple>`` 形态：一次选多个优先级。

    ``CheckboxFilter`` 重写了 ``value()`` 返回 ``getlist``，而
    ``MultipleDropdownFilter`` 在 ``__init__`` 里读 ``request.GET.getlist``，
    两者的多选语义一致，只是渲染形态不同。
    """

    title = "优先级（多选下拉）"
    parameter_name = "priority_multi"

    def lookups(self, request, model_admin):
        return Priority.choices

    def queryset(self, request, queryset):
        values = self.value()
        if values:
            return queryset.filter(priority__in=values)
        return queryset


# ---------------------------------------------------------------------------
# 形态 2：FieldListFilter 子类（必须写成 ("字段名", 类) 元组）
# ---------------------------------------------------------------------------
PROJECT_LIST_FILTER = [
    StatusDropdownFilter,  # 形态 1
    StatusRadioFilter,  # 形态 1：单选按钮
    ("status", ChoicesDropdownFilter),  # 形态 2：自动按 choices 生成
    ("tags", RelatedDropdownFilter),  # 形态 2：按关联对象生成
    ("tags", MultipleRelatedDropdownFilter),
    ("tags", AutocompleteSelectMultipleFilter),
    ("is_archived", BooleanRadioFilter),
    ("start_date", RangeDateFilter),
    ("budget", RangeNumericFilter),
    ("progress", SliderNumericFilter),
]

TASK_LIST_FILTER = [
    PriorityCheckboxFilter,  # 形态 1
    PriorityMultiDropdownFilter,  # 形态 1：多选下拉
    TitleKeywordFilter,  # 形态 1
    ("is_done", BooleanRadioFilter),  # 形态 2
    ("priority", ChoicesCheckboxFilter),
    ("priority", ChoicesRadioFilter),
    ("project", RelatedDropdownFilter),
    ("project", RelatedCheckboxFilter),  # 形态 2：按关联对象生成复选框
    ("project", AutocompleteSelectFilter),
    ("project", MultipleRelatedDropdownFilter),
    ("estimate_hours", SingleNumericFilter),
    ("estimate_hours", RangeNumericFilter),
    ("estimate_hours", SliderNumericFilter),
    ("due_date", RangeDateFilter),
    ("created_at", RangeDateTimeFilter),
    # 注意：`TextFilter` 是 SimpleListFilter 子类，**不能**写成 ("notes", TextFilter)
    # —— 那样 Django 会把它当 FieldListFilter 校验并报 admin.E115。
    # 想按字段做文本过滤要用 FieldTextFilter：("notes", FieldTextFilter)
    ("notes", FieldTextFilter),
]

# 以下几个类在教程里只在讲义中演示，不挂到真实 ModelAdmin 上，
# 因为它们要求特定的模型结构：
#   - AllValuesCheckboxFilter  需要重新定义 get_choices 覆盖全部值
#   - RangeNumericListFilter   需要用于多值字段（如 ManyToMany 的计数）
#   - MultipleChoicesDropdownFilter 的多值语义见第 10 讲
EXTRA_FILTER_CLASSES_FOR_DOCS = (
    AllValuesCheckboxFilter,
    RangeNumericListFilter,
    MultipleChoicesDropdownFilter,
)