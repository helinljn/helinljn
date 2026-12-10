# 第 10 讲：高级过滤器（一）——选择类

> 前置知识：Django 的 `SimpleListFilter` 与 `FieldListFilter`、`ChangeList.get_filters()`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`contrib/filters/admin/dropdown_filters.py` 与 `choice_filters.py`；【机制精读】`contrib/filters/forms.py` 的 11 个 Form。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `unfold.contrib.filters` 提供的过滤器分成哪两类？怎么区分？
2. 为什么有的过滤器直接写类名，有的必须写 `("字段名", 类)` 元组？
3. `DropdownFilter` / `RadioFilter` / `CheckboxFilter` 各自渲染成什么？
4. `Choices*Filter` 与 `Related*Filter` 有什么区别？
5. `list_filter_submit` 与 `list_filter_sheet` 分别控制什么？

**不在本讲**：数值/日期/文本/autocomplete 过滤器（第 11 讲）、`@display`（第 09 讲）。

## 2. 先分清两种形态（本讲最重要的一节）

Django 的 admin 有两套过滤器基类，Unfold 的每个过滤器类都继承其中**一个**：

| 基类 | 构造签名 | `list_filter` 里怎么写 |
|---|---|---|
| `admin.SimpleListFilter` | `(request, params, model, model_admin)` | **直接写类名** |
| `admin.FieldListFilter` | `(field, request, params, model, model_admin, field_path)` | **必须写 `("字段名", 类)`** |

写错的典型后果：

```python
# ❌ DropdownFilter 是 SimpleListFilter，写成元组
list_filter = (("status", DropdownFilter),)
# TypeError: SimpleListFilter.__init__() takes 5 positional arguments but 7 were given

# ❌ RangeNumericFilter 是 FieldListFilter，只写类名
list_filter = [RangeNumericFilter]
# admin.E114: The value of 'list_filter[0]' must NOT inherit from 'FieldListFilter'.
# （Django 显式拒绝“裸类形式的 FieldListFilter”，不是把它当 SimpleListFilter 校验）
```

本工程测试把两类分开：

```python
SIMPLE_FILTERS = (DropdownFilter, CheckboxFilter, TextFilter, StatusDropdownFilter, ...)
FIELD_FILTERS  = (FieldTextFilter, SingleNumericFilter, RangeNumericFilter, ...)

def test_simple_filters_inherit_simple_list_filter(self):
    for cls in self.SIMPLE_FILTERS:
        self.assertTrue(issubclass(cls, admin.SimpleListFilter))

def test_field_filters_inherit_field_list_filter(self):
    for cls in self.FIELD_FILTERS:
        self.assertTrue(issubclass(cls, admin.FieldListFilter))
```

## 3. 全部过滤器类清单

本机 `site-packages/unfold/contrib/filters/admin/__init__.py` 的 `__all__` 声明了
25 个名字，其中 **1 个不存在**（`MultipleRelatedCheckboxFilter`）、
**1 个重复**（`RangeDateFilter` 出现两次），去重后是 24 个不同名、23 个真实类：

```text
dropdown_filters.py (6)
    DropdownFilter                 Simple
    MultipleDropdownFilter         Simple
    ChoicesDropdownFilter          Field
    MultipleChoicesDropdownFilter  Field
    RelatedDropdownFilter          Field
    MultipleRelatedDropdownFilter  Field

choice_filters.py (7)
    RadioFilter                    Simple
    CheckboxFilter                 Simple
    ChoicesRadioFilter             Field
    ChoicesCheckboxFilter          Field
    RelatedCheckboxFilter          Field
    AllValuesCheckboxFilter        Field
    BooleanRadioFilter             Field

numeric_filters.py (4)       ← 第 11 讲
    SingleNumericFilter            Field
    RangeNumericFilter             Field
    RangeNumericListFilter         **Simple**   ← 注意！不是 Field
    SliderNumericFilter            Field

datetime_filters.py (2)      ← 第 11 讲
    RangeDateFilter / RangeDateTimeFilter        Field

text_filters.py (2)          ← 第 11 讲
    TextFilter (Simple) / FieldTextFilter (Field)

autocomplete_filters.py (2)  ← 第 11 讲
    AutocompleteSelectFilter / AutocompleteSelectMultipleFilter    Field
```

**准确的分类结果**（本机用 `issubclass` 实测）：

```text
SimpleListFilter 子类   6 个
    CheckboxFilter  DropdownFilter  MultipleDropdownFilter
    RadioFilter     RangeNumericListFilter  TextFilter

FieldListFilter 子类   17 个
    AllValuesCheckboxFilter        AutocompleteSelectFilter
    AutocompleteSelectMultipleFilter  BooleanRadioFilter
    ChoicesCheckboxFilter          ChoicesDropdownFilter
    ChoicesRadioFilter             FieldTextFilter
    MultipleChoicesDropdownFilter  MultipleRelatedDropdownFilter
    RangeDateFilter                RangeDateTimeFilter
    RangeNumericFilter             RelatedCheckboxFilter
    RelatedDropdownFilter          SingleNumericFilter
    SliderNumericFilter

                 ──────────
                 6 + 17 = 23 个可用类
```

### 3.1 上游的一个 bug：`__all__` 里有个不存在的名字

`contrib/filters/admin/__init__.py` 的 `__all__` 有 **25** 项，但其中
`"MultipleRelatedCheckboxFilter"` **在模块里并不存在**。

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
import unfold.contrib.filters.admin as f
print(len(f.__all__))
print([n for n in f.__all__ if not hasattr(f, n)])
"
# 25
# ['MultipleRelatedCheckboxFilter']
```

后果：

- 直接 `from unfold.contrib.filters.admin import MultipleRelatedCheckboxFilter`
  → `ImportError`
- `from unfold.contrib.filters.admin import *` → 同样抛 `AttributeError`
  （因为 `import *` 会按 `__all__` 逐个 `getattr`）

**所以永远不要用 `import *`**，显式列名即可。本工程全部显式导入。

### 3.2 `RangeNumericListFilter` 是 Simple，不是 Field

它定义在 `numeric_filters.py` 里、名字带 `Range...`，很容易被当成
`FieldListFilter`。实测：

```python
issubclass(RangeNumericListFilter, admin.SimpleListFilter)   # True
issubclass(RangeNumericListFilter, admin.FieldListFilter)    # False
```

所以放进 `list_filter` 时**要写类名**，不能写 `("字段名", 类)`。
这是第四种"形态写错"的情况，第 11 讲会再提一次。

**本讲讲前 13 个**（dropdown 6 + choice 7），其余 10 个下一讲。

### 3.3 本工程实际挂了哪些

23 个类不会都直接写进 `list_filter`：其中 5 个（`DropdownFilter` /
`RadioFilter` / `CheckboxFilter` / `MultipleDropdownFilter` / `TextFilter`）
是**给你继承的基类**，直接挂上去没有 `lookups()` 会报错，所以本工程用子类：

| 基类 | 本工程的子类 | 挂在哪 |
|---|---|---|
| `DropdownFilter` | `StatusDropdownFilter` | `ProjectAdmin` |
| `RadioFilter` | `StatusRadioFilter` | `ProjectAdmin` |
| `CheckboxFilter` | `PriorityCheckboxFilter` | `TaskAdmin` |
| `MultipleDropdownFilter` | `PriorityMultiDropdownFilter` | `TaskAdmin` |
| `TextFilter` | `TitleKeywordFilter` | `TaskAdmin` |

其余 15 个直接以类名或 `("字段名", 类)` 元组挂载。合计
**`ProjectAdmin` 10 项 + `TaskAdmin` 16 项 = 26 个挂载项**。

还剩 3 个类**未挂载**（讲义里讲源码，工程里不演示），原因写在
`admin_filters.py` 的 `EXTRA_FILTER_CLASSES_FOR_DOCS` 上方：

- `AllValuesCheckboxFilter` —— 需要自己重定义 `get_choices` 覆盖全部值
- `RangeNumericListFilter` —— 需要多值字段（如 M2M 计数）
- `MultipleChoicesDropdownFilter` —— 需要多值 choices 字段

## 4. `DropdownFilter`：最常用的 SimpleListFilter

```python
class DropdownFilter(admin.SimpleListFilter):
    template = "unfold/filters/filters_field.html"
    form_class = DropdownForm
    all_option = ["", _("All")]

    def choices(self, changelist):
        add_facets = getattr(changelist, "add_facets", False)
        facet_counts = self.get_facet_queryset(changelist) if add_facets else None
        choices = [self.all_option] if self.all_option else []

        for i, choice in enumerate(self.lookup_choices):
            if add_facets and facet_counts:
                count = facet_counts[f"{i}__c"]
                choices.append((choice[0], f"{choice[1]} ({count})"))
            else:
                choices.append(choice)

        yield {
            "form": self.form_class(
                label=_(" By %(filter_title)s ") % {"filter_title": self.title},
                name=self.parameter_name,
                choices=choices,
                data={self.parameter_name: self.value()},
            ),
        }
```

三个要点：

1. **不用重写 `choices()`**：你只需要实现 `lookups()` 和 `queryset()`。
2. **重写 `choices()` 的返回值是"一个 dict"**，里面装一个 form 实例。
   Django 原生的 `choices()` 返回的是"选项目录"，Unfold 改成"表单实例"。
3. **支持 facets**（Django 4.0+ 的 `show_facets`）：在选项后加计数。

### 4.1 本工程的自定义过滤器

```python
class StatusDropdownFilter(DropdownFilter):
    title = "状态（下拉）"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return ProjectStatus.choices

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(status=self.value())
        return queryset
```

用法：

```python
PROJECT_LIST_FILTER = [
    StatusDropdownFilter,          # ← 直接写类名
    ...
]
```

### 4.2 `MultipleDropdownFilter`

```python
class MultipleDropdownFilter(DropdownFilter):
    multiple = True
    used_parameters: dict[str, list[str]]

    def __init__(self, request, params, model, model_admin):
        self.request = request
        super().__init__(request, params, model, model_admin)
    ...
```

它读 `request.GET.getlist(parameter_name)`，支持多选。
`choices()` 里的 `multiple=self.multiple` 会让 `DropdownForm` 渲染成 `<select multiple>`。

### 4.3 `ChoicesDropdownFilter`：按字段的 choices

```python
class ChoicesDropdownFilter(ValueMixin, ChoicesMixin, admin.ChoicesFieldListFilter):
    form_class = DropdownForm
    all_option = ["", _("All")]
```

它的 `__init__` 用 `admin.ChoicesFieldListFilter` 的，也就是：

```python
def __init__(self, field, request, params, model, model_admin, field_path):
```

**必须写成元组**：

```python
("status", ChoicesDropdownFilter)
```

它会自动从字段的 `choices` 生成选项，不需要你写 `lookups()`。

### 4.4 `RelatedDropdownFilter`：外键

```python
class RelatedDropdownFilter(DropdownMixin, admin.RelatedFieldListFilter):
    form_class = DropdownForm
```

同样必须写元组：

```python
("project", RelatedDropdownFilter)
```

它从关联表的 queryset 生成选项。**外键对象多时会很慢**——每个选项都是一行，
且没有搜索。这时候要用 `AutocompleteSelectFilter`（第 11 讲）。

### 4.5 `MultipleRelatedDropdownFilter` / `MultipleChoicesDropdownFilter`

多选版本。同样要元组。

## 5. `RadioFilter` / `CheckboxFilter`：SimpleListFilter 的另一类外观

```python
class RadioFilter(admin.SimpleListFilter):
    template = "unfold/filters/filters_field.html"
    form_class = RadioForm
    all_option = ["", _("All")]
    ...

class CheckboxFilter(RadioFilter):
    form_class = CheckboxForm
    all_option = None            # ← 没有"全部"选项

    def value(self):             # ← 重写：返回列表
        if self.parameter_name:
            return self.request.GET.getlist(self.parameter_name)
```

两个区别：

1. `CheckboxFilter` 的 `all_option = None`，所以多选时只有具体选项。
2. `CheckboxFilter.value()` 返回 **list**（`getlist`），不是字符串。

本工程：

```python
class PriorityCheckboxFilter(CheckboxFilter):
    title = "优先级（多选）"
    parameter_name = "priority"

    def lookups(self, request, model_admin):
        return Priority.choices

    def queryset(self, request, queryset):
        values = self.value()
        if values:
            return queryset.filter(priority__in=values)
        return queryset
```

注意 `queryset()` 里用 `__in`，因为 `value()` 是列表。

**踩坑提醒**：`SimpleListFilter.__init__` 会对 `params` 做 `params.pop(...)`。
直接传 `request.GET`（immutable `QueryDict`）会抛：

```text
AttributeError: This QueryDict instance is immutable
```

本工程测试里用的是 `QueryDict(mutable=True)`：

```python
params = QueryDict(mutable=True)
params.setlist("priority", ["high", "urgent"])
filt = PriorityCheckboxFilter(rf, params, Task, model_admin)
```

真实调用链里 `cl.get_filters()` 传的是可变副本，所以生产代码不受影响。

## 6. `Choices*Filter` / `Related*Filter`：FieldListFilter 家族

这四个是"字段驱动"的，不用写 `lookups()`：

| 类 | 字段类型 | 外观 |
|---|---|---|
| `ChoicesRadioFilter` | `choices` | 单选按钮 |
| `ChoicesCheckboxFilter` | `choices` | 复选框（多选） |
| `RelatedCheckboxFilter` | 外键 | 关联对象复选框 |
| `AllValuesCheckboxFilter` | 任意 | 列出该字段所有值 |

```python
PROJECT_LIST_FILTER = [
    ("status", ChoicesDropdownFilter),
    ("tags", RelatedDropdownFilter),
    ("tags", MultipleRelatedDropdownFilter),
]
```

### 6.1 `BooleanRadioFilter`

```python
class BooleanRadioFilter(ValueMixin, admin.BooleanFieldListFilter):
    template = "unfold/filters/filters_field.html"
    form_class = HorizontalRadioForm
    all_option = ["", _("All")]
    ...
```

布尔字段专用的单选。选项是"是"/"否"/"全部"。

```python
("is_archived", BooleanRadioFilter)
```

## 7. `list_filter_submit` 与 `list_filter_sheet`

```python
class ModelAdmin(...):
    list_filter_submit = False      # 是否有"应用筛选"按钮
    list_filter_sheet = True        # 是否用抽屉式面板
    list_filter_options: dict[str, ListFilterOptionsItem] = {}
```

| 属性 | 默认 | 效果 |
|---|---|---|
| `list_filter_submit` | `False` | `True` 时筛选面板底部出现"提交"按钮 |
| `list_filter_sheet` | `True` | `True` 时筛选在右侧滑出抽屉里；`False` 时在左侧常驻 |
| `list_filter_options` | `{}` | 按过滤器名单独配置（标签、是否横向） |

**为什么需要 `list_filter_submit`**：Unfold 的过滤器是**表单**，不是链接。
默认情况下表单在 `change` 事件时自动提交（需要 JS）。数值/日期范围这类
需要"填完两个框再提交"的过滤器，必须开这个开关，否则用户填了第一个框
页面就刷新了。

本工程：

```python
list_filter_submit = True      # Project 与 Task 都开了
list_filter_sheet = True
```

`list_filter_options` 的用法（本工程未用，留作知识）：

```python
list_filter_options = {
    "status": {"label": "状态", "horizontal": True},
}
```

对应 `ListFilterOptionsItem` TypedDict：

```python
class ListFilterOptionsItem(TypedDict):
    label: "StrOrPromise | None"
    horizontal: bool | None
```

## 8. 过滤器模板

```bash
find site-packages/unfold/contrib/filters/templates -type f
```

```text
unfold/filters/filters_date_range.html
unfold/filters/filters_datetime_range.html
unfold/filters/filters_field.html
unfold/filters/filters_numeric_range.html
unfold/filters/filters_numeric_single.html
unfold/filters/filters_numeric_slider.html
```

六个模板对应六种输入形态：

| 模板 | 谁用 |
|---|---|
| `filters_field.html` | 所有 Simple 过滤器 + FieldTextFilter + Choices/Related 类 |
| `filters_numeric_single.html` | `SingleNumericFilter` |
| `filters_numeric_range.html` | `RangeNumericFilter` / `RangeNumericListFilter` |
| `filters_numeric_slider.html` | `SliderNumericFilter` |
| `filters_date_range.html` | `RangeDateFilter` |
| `filters_datetime_range.html` | `RangeDateTimeFilter` |

**这些模板只存在于 `unfold.contrib.filters`**。没装那个 app 就会
`TemplateDoesNotExist`（第 01 讲讲过的）。

## 9. 表单类

`contrib/filters/forms.py` 有 11 个 Form：

```python
class SearchForm(forms.Form)                 # TextFilter
class AutocompleteDropdownForm(forms.Form)   # Autocomplete*Filter
class CheckboxForm(forms.Form)               # CheckboxFilter
class RadioForm(CheckboxForm)                # RadioFilter
class HorizontalRadioForm(RadioForm)         # BooleanRadioFilter
class DropdownForm(forms.Form)               # DropdownFilter
class SingleNumericForm(forms.Form)          # SingleNumericFilter
class RangeNumericForm(forms.Form)           # RangeNumericFilter
class SliderNumericForm(RangeNumericForm)    # SliderNumericFilter
class RangeDateForm(forms.Form)              # RangeDateFilter
class RangeDateTimeForm(forms.Form)          # RangeDateTimeFilter
```

它们都吃 `label` / `name` / `data` 三个关键字，`CheckboxForm` 与 `DropdownForm`
还吃 `choices` 和 `multiple`。

## 10. 可重复实验

### 10.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_filters --noinput
# Ran 14 tests ... OK
```

其中选择类相关的 9 条：

```text
test_simple_filters_inherit_simple_list_filter
test_field_filters_inherit_field_list_filter
test_field_filters_are_not_simple_list_filters
test_custom_simple_filter_lookups
test_checkbox_filter_value_uses_getlist
test_project_filters_instantiated
test_task_filters_instantiated
test_filter_templates_come_from_contrib
test_filter_panel_rendered
```

### 10.2 学习者在隔离环境验证

**实验 A：打印每个过滤器的基类**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
import unfold.contrib.filters.admin as f
names = [n for n in dir(f) if n.endswith(('Filter','FilterSet'))]
for n in sorted(names):
    cls = getattr(f, n)
    base = 'Simple' if issubclass(cls, admin.SimpleListFilter) else ('Field' if issubclass(cls, admin.FieldListFilter) else '?')
    print(f'{base:7} {n}')
"
```

**实验 B：验证形态写错的报错**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from unfold.contrib.filters.admin import DropdownFilter

class Bad(admin.ModelAdmin):
    list_filter = (('status', DropdownFilter),)

from workshop.models import Project
from django.contrib.auth import get_user_model
from django.test import RequestFactory

ma = Bad(Project, admin.site)
r = RequestFactory().get('/admin/workshop/project/')
r.user = get_user_model().objects.filter(is_superuser=True).first()
try:
    cl = ma.get_changelist_instance(r)
    print(cl.get_filters([]))
except Exception as e:
    print(type(e).__name__, str(e)[:100])
"
```

更简单的方式：改 `workshop/admin_filters.py` 故意写错，跑 `manage.py check`。

**实验 C：验证 facets**

Django 4.0+ 支持 `show_facets`。在 `list_filter` 里加
`("is_done", BooleanRadioFilter)` 并在 URL 上加 `?facets=` 观察计数。

### 10.3 不要做的事

- 不要把 `FieldListFilter` 写成类名。
- 不要把 `SimpleListFilter` 写成元组。
- 不要在 `CheckboxFilter.queryset()` 里用 `==` 比较（`value()` 是 list，要用 `__in`）。
- 不要忘记 `list_filter_submit = True`（数值/日期范围必须开）。

## 11. 常见误区

| 误区 | 事实 |
|---|---|
| "所有 Unfold 过滤器都写元组" | 只有 `FieldListFilter` 家族要元组 |
| "`DropdownFilter` 要自己写 `choices()`" | 不用，写 `lookups()` + `queryset()` 即可 |
| "`CheckboxFilter.value()` 返回字符串" | 返回 list（`getlist`） |
| "`ChoicesDropdownFilter` 需要写 `lookups`" | 不需要，从字段 choices 自动生成 |
| "`list_filter_sheet=False` 是禁用筛选" | 是改成左侧常驻面板 |
| "过滤器模板来自 `unfold` 主包" | 来自 `unfold.contrib.filters`，不装就没有 |

## 12. 熟练使用清单

- [ ] 能在 10 秒内判断一个过滤器类该写类名还是元组
- [ ] 能说出 6 个 `SimpleListFilter` 子类与 17 个 `FieldListFilter` 子类（合计 23）
- [ ] 知道 `__all__` 里有个不存在的 `MultipleRelatedCheckboxFilter`，所以不能用 `import *`
- [ ] 能写一个自定义 `DropdownFilter`（`lookups` + `queryset`）
- [ ] 知道 `CheckboxFilter` 与 `RadioFilter` 的三个区别
- [ ] 知道 `list_filter_submit` 什么时候必须开
- [ ] 能说出六种过滤器模板分别对应哪些类

## 13. 自测与独立任务

**自测**

1. `admin.E115` 是怎么触发的？给一个最小复现。
2. `DropdownFilter.choices()` 返回的是"选项列表"还是"表单实例"？为什么？
3. `AllValuesCheckboxFilter` 需要你实现什么方法？

**独立任务**

给 `WeeklyReport` 加三个过滤器：

- 项目（下拉，`RelatedDropdownFilter`）
- 是否有摘要（`BooleanRadioFilter`，按 `summary` 是否为空）
- 自定义的"最近 N 周"（`DropdownFilter`，选项 1/2/4/8 周）

要求：

1. 三种形态都用上（Simple + Field）；
2. `list_filter_submit = True`；
3. 写测试断言每个过滤器都能被实例化（`cl.get_filters([])`）。

**待验证 / 已补测**

- [x] `MultipleDropdownFilter` 的多选提交格式 —— **已验证**
- [ ] facets 计数在 Unfold 过滤器上的渲染 —— **部分验证（开关可开，计数渲染需浏览器）**
- [x] `list_filter_options` 的 `horizontal` 效果 —— **已验证：`label` 与 `horizontal` 都有效**

### ① 多选的提交格式

`CheckboxFilter` / `MultipleDropdownFilter` 读的是 `request.GET.getlist(...)`，
所以 URL 是**重复键**而不是逗号分隔：

```text
?priority=high&priority=urgent          ← 正确
?priority=high,urgent                   ← 错误（会被当成一个值）
```

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import RequestFactory
rq = RequestFactory().get('/admin/workshop/task/?priority=high&priority=urgent')
print(rq.GET.getlist('priority'))      # ['high', 'urgent']
"
```

### ② facets

参数名是 **`_facets`**（不是 `facets`），由 Django 的 `IS_FACETS_VAR` 决定：

```text
/admin/workshop/task/?facets=priority     -> 302（被当成非法参数）
/admin/workshop/task/?_facets=priority    -> 200
```

`ModelAdmin.show_facets` 默认是 `ShowFacets.ALLOW`，所以加 `_facets=` 即可开启。
开关能确认，但**计数数字是否真的渲染到下拉选项上**需要浏览器/模板渲染验证，
本机只能确认请求成功。

### ③ `list_filter_options` 的 `horizontal`

```python
list_filter_options = {"status": {"horizontal": True, "label": "状态X"}}
```

**两个键都有效。** 实测：

```text
spec 数: 9
  StatusDropdownFilter                 -> 'status'
  ChoicesDropdownFilter                -> 'status'
  RelatedDropdownFilter                -> 'tags'
  ...
横向过滤器: ['StatusDropdownFilter', 'ChoicesDropdownFilter']

label 状态X: True
oninput=this.submit() 表单(横向特征): True
横向块含 状态X: True
```

机制（`templatetags/unfold_list.py`）：

- `unfold_horizontal_filters(cl)` 把 `options.get("horizontal")` 为真的 spec 挑出来
- `unfold_vertical_filters(cl)` 收其余的全部
- 横向的那些进 `change_list_filter_horizontal.html`，渲染成一个
  `<form method="get" oninput="this.submit()">`（边输边提交）
- `label` 由 `unfold_admin_list_filter` 直接传给模板的 `label` 变量

**取字段路径的规则**：

```python
if hasattr(spec, "field_path"):
    field_path = spec.field_path          # FieldListFilter
elif hasattr(spec, "parameter_name"):
    field_path = spec.parameter_name      # SimpleListFilter
```

所以 `list_filter_options` 的 key 必须是**字段名**（Field 形态）或
**`parameter_name`**（Simple 形态）——本工程 `StatusDropdownFilter.parameter_name
= "status"`，与字段名恰好相同，所以用 `"status"` 能同时命中两个过滤器。

**踩坑提醒**：验证这条时不要用 `response.context`——非测试运行时它是 `None`：

```python
r = client.get('/admin/workshop/project/')
r.context          # None
r.context_data['cl']   # ✅ 用它
```

## 下一讲

[第 11 讲：高级过滤器（二）——数值、日期、文本与 autocomplete](11-filters-range.md)。
讲清"为什么 `RangeNumericFilter` 挂在日期字段上会抛 `TypeError`"。