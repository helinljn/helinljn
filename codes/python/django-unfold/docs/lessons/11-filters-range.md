# 第 11 讲：高级过滤器（二）——数值、日期、文本与 autocomplete

> 前置知识：Django `FieldListFilter`、`parse_qs`、日期格式。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`numeric_filters.py` / `datetime_filters.py` / `text_filters.py` / `autocomplete_filters.py`；【机制精读】`contrib/filters/forms.py` 的参数解析。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. 六种"范围/数值/日期"过滤器的参数名是什么？为什么是 `_from` / `_to`？
2. 为什么把 `RangeNumericFilter` 挂到日期字段上会抛 `TypeError`？在哪一步抛？
3. `SingleNumericFilter` / `RangeNumericFilter` / `SliderNumericFilter` /
   `RangeNumericListFilter` 四者的差异？
4. `TextFilter` 与 `FieldTextFilter` 为什么一个写类名一个写元组？
5. `AutocompleteSelectFilter` 的 URL 走哪条路径？对性能有什么影响？

**不在本讲**：选择类过滤器（第 10 讲）、`@display`（第 09 讲）。

## 2. 数值类：四个过滤器

```python
# unfold/contrib/filters/admin/numeric_filters.py

class SingleNumericFilter(admin.FieldListFilter):
    template = "unfold/filters/filters_numeric_single.html"

    def __init__(self, field, request, params, model, model_admin, field_path):
        super().__init__(field, request, params, model, model_admin, field_path)

        if not isinstance(field, DecimalField | IntegerField | FloatField | AutoField):
            raise TypeError(
                f"Class {type(self.field)} is not supported for {self.__class__.__name__}."
            )
        ...


class RangeNumericFilter(admin.FieldListFilter):
    template = "unfold/filters/filters_numeric_range.html"
    ...
    def __init__(self, field, request, params, model, model_admin, field_path):
        super().__init__(...)
        # 同样的 isinstance 校验
        ...


class SliderNumericFilter(RangeNumericFilter):
    template = "unfold/filters/filters_numeric_slider.html"
    # 用 min/max 渲染成滑块
```

### 2.1 一个反直觉的地方：`RangeNumericListFilter` 不是 `RangeNumericFilter` 的子类

名字很像，但实际定义是：

```python
# unfold/contrib/filters/admin/numeric_filters.py（本机实际源码）
class RangeNumericListFilter(RangeNumericMixin, admin.SimpleListFilter):
    def __init__(self, request, params, model, model_admin):
        super().__init__(request, params, model, model_admin)
        self.request = request
        self.init_used_parameters(params)
```

实测 MRO：

```text
RangeNumericListFilter
  → RangeNumericMixin
    → SimpleListFilter          ← 不是 FieldListFilter！
      → FacetsMixin
        → ListFilter
          → object
```

验证：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.contrib.filters.admin import RangeNumericListFilter, RangeNumericFilter
from django.contrib import admin
print('是 SimpleListFilter:', issubclass(RangeNumericListFilter, admin.SimpleListFilter))
print('是 RangeNumericFilter 子类:', issubclass(RangeNumericListFilter, RangeNumericFilter))
"
# 是 SimpleListFilter: True
# 是 RangeNumericFilter 子类: False
```

**后果**：它必须**直接写类名**（Simple 形态），不能写 `("字段名", 类)`。
这和它所在文件的另外三个类（`Single*` / `Range*` / `Slider*` 都是 Field）
正好相反 —— 是"形态写错"的第 4 种情况。

### 2.1b 但它**不能直接用**：必须子类化

这一点比"Simple 还是 Field"更关键，是我补测时才发现的。

直接把类写进 `list_filter`：

```python
ma.list_filter = (RangeNumericListFilter,)
```

会抛：

```text
django.core.exceptions.ImproperlyConfigured:
    The list filter 'RangeNumericListFilter' does not specify a 'title'.
```

原因看源码就知道了——它其实是个**半成品基类**：

```python
class RangeNumericListFilter(RangeNumericMixin, admin.SimpleListFilter):
    def __init__(self, request, params, model, model_admin):
        super().__init__(request, params, model, model_admin)
        self.request = request
        self.init_used_parameters(params)

    def lookups(self, request, model_admin):
        return (("dummy", "dummy"),)      # ← 占位，不是真选项
```

没有 `title`、没有 `parameter_name`、`lookups` 返回占位值。
正确的用法是**子类化**：

```python
class BudgetBandFilter(RangeNumericListFilter):
    title = "预算区间"
    parameter_name = "budget"
```

实测：

```text
子类化后 status: 200
spec: ['BudgetBandFilter']
渲染出标题 预算区间: True
渲染占位选项 dummy: False
```

**结论**：

| 类 | 能否直接用 |
|---|---|
| `SingleNumericFilter` / `RangeNumericFilter` / `SliderNumericFilter` | ✅ 能（Field 形态，`("字段名", 类)`） |
| `RangeNumericListFilter` | ❌ 不能（缺 `title`，必须子类化；且是 Simple 形态） |

这是个**文档里看不出来**的坑：包的 `__all__` 把它和另外三个并列导出，
看起来是同级别的可用类，实际是"需要你自己补完"的基类。
本工程的 `admin_filters.py` 把它放进 `EXTRA_FILTER_CLASSES_FOR_DOCS`
而不是挂到真实 ModelAdmin 上，正是为了避免这个错误。

### 2.2 类型校验发生在哪一步

```python
def __init__(self, field, request, params, model, model_admin, field_path):
    super().__init__(field, request, params, model, model_admin, field_path)   # ← 先调父类
    if not isinstance(field, DecimalField | IntegerField | FloatField | AutoField):
        raise TypeError(...)                                                    # ← 再校验
```

**先调父类再校验**。父类 `admin.FieldListFilter.__init__` 会：

```python
def __init__(self, field, request, params, model, model_admin, field_path):
    self.field_generic = f"{field_path}__"
    self.date_params = {k: v for k, v in params.items() if k.startswith(self.field_generic)}
    super().__init__(request, params, model, model_admin)      # ← ListFilter.__init__
    self.lookup_kwarg = ...
```

而 Django 5.2 的 `FieldListFilter.__init__` 会先用字段的 `verbose_name` 填 `title`，
只有 `title is None` 才抛 `ImproperlyConfigured`：

```python
self.title = getattr(field, "verbose_name", field_path)
if self.title is None:
    raise ImproperlyConfigured(...)
```

所以：

- 用**真实字段**直接构造 `RangeNumericFilter(field=..., ...)`，title 有值，
  会先走到 `RangeNumericFilter` 的类型校验，抛 `TypeError`；
- 只有 `RangeNumericListFilter` 这种 `SimpleListFilter` 子类，没传 `title` 时
  才会先撞 `ImproperlyConfigured: does not specify a 'title'`。

本工程测试最初用真实字段直接构造，期望的其实是后者，入口搞错了；后来改成走
真实的 `ChangeList.get_filters()` 路径：

```python
def test_range_numeric_filter_rejects_non_numeric_field(self):
    from workshop.admin_task import TaskAdmin
    original = TaskAdmin.list_filter
    TaskAdmin.list_filter = (("due_date", RangeNumericFilter),)
    try:
        with self.assertRaises(TypeError):
            self.client.get("/admin/workshop/task/")
    finally:
        TaskAdmin.list_filter = original
```

真实路径：

```text
ChangeList.get_filters()
  → FieldListFilter.create(f, request, params, model, model_admin, field_path)
       f.register 里已经有 title
  → RangeNumericFilter(...)
       super().__init__() 通过（title 有值）
       isinstance 校验失败 → TypeError
```

**这是本讲第一个"教学价值高于实用性"的细节**：错误信息的层次取决于你从哪一层进入。

### 2.3 参数名：`_from` / `_to`

```python
class RangeNumericFilter(...):
    def __init__(self, ...):
        ...
        if self.parameter_name + "_from" in params:
            value = params.pop(self.field_path + "_from")
            ...
            self.used_parameters[self.field_path + "_from"] = value

        if self.parameter_name + "_to" in params:
            ...
            self.used_parameters[self.field_path + "_to"] = value

    def expected_parameters(self):
        return [self.lookup_kwarg_from, self.lookup_kwarg_to]
```

所以 URL 是：

```text
/admin/workshop/project/?budget_from=10&budget_to=100
```

不是 `?budget=10`。

### 2.4 `RangeDateFilter` 的参数名同理

```text
/admin/workshop/project/?start_date_from=2026-01-01&start_date_to=2026-12-31
```

`RangeDateFilter` 用 `unfold.utils.parse_date_str` 解析，`RangeDateTimeFilter`
用 `parse_datetime_str`。

```python
# unfold/utils.py
def parse_date_str(value):
    for format in settings.DATE_INPUT_FORMATS:
        try:
            return datetime.datetime.strptime(value, format).date()
        except (ValueError, TypeError):
            continue

def parse_datetime_str(value):
    for format in settings.DATETIME_INPUT_FORMATS:
        try:
            return datetime.datetime.strptime(value, format)
        except (ValueError, TypeError):
            continue
```

**解析失败返回 `None`**，不抛异常。所以传 `?start_date_from=abc` 会被静默忽略。
注意 `DATETIME_INPUT_FORMATS` 默认是空格分隔格式，`2026-01-01T10:00:00`
（带 `T`）不会被接受；要写 `2026-01-01 10:00:00`。

### 2.5 `SliderNumericFilter` 的特殊之处

它需要知道字段的取值范围，才能渲染滑块的 min/max：

```python
class SliderNumericFilter(RangeNumericFilter):
    template = "unfold/filters/filters_numeric_slider.html"
    ...
    def __init__(self, ...):
        ...
        if params.get(...):
            ...
        # 从 queryset 里取 Min/Max
        changelist = ...
```

实际实现依赖 `RangeNumericMixin`，从 `queryset.aggregate(Min(...), Max(...))` 取值。
**这意味着每次渲染列表都会多两条聚合查询**。字段很多时要注意性能。

## 3. 文本类：`TextFilter` 与 `FieldTextFilter`

```python
class TextFilter(admin.SimpleListFilter):          # ← Simple
    template = "unfold/filters/filters_field.html"
    form_class = SearchForm

    def has_output(self):
        return True                                 # ← 总是显示

    def lookups(self, request, model_admin):
        return ()                                   # ← 空元组

    def choices(self, changelist):
        yield {
            "form": self.form_class(
                name=self.parameter_name,
                label=_(" By %(filter_title)s ") % {"filter_title": self.title},
                data={self.parameter_name: self.value()},
            ),
        }


class FieldTextFilter(ValueMixin, admin.FieldListFilter):   # ← Field
    template = "unfold/filters/filters_field.html"
    form_class = SearchForm

    def __init__(self, field, request, params, model, model_admin, field_path):
        self.lookup_kwarg = f"{field_path}__icontains"
        self.lookup_val = params.get(self.lookup_kwarg)
        super().__init__(...)

    def expected_parameters(self):
        return [self.lookup_kwarg]
```

对比：

| | `TextFilter` | `FieldTextFilter` |
|---|---|---|
| 基类 | `SimpleListFilter` | `FieldListFilter` |
| `list_filter` 里写 | 类名 | `("字段名", 类)` |
| 参数名 | 你自定义的 `parameter_name` | `{field_path}__icontains` |
| 需要写 `queryset()` 吗 | **要**（自己实现过滤逻辑） | **不要**（父类自动 `icontains`） |
| 查找方式 | 自己指定（可 `icontains` / `startswith` / 正则） | 固定 `icontains` |

本工程两个都用：

```python
class TitleKeywordFilter(TextFilter):       # 自定义查找逻辑
    title = "标题关键词"
    parameter_name = "title"

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(title__icontains=self.value())
        return queryset


TASK_LIST_FILTER = [
    TitleKeywordFilter,                     # ← 类名
    ...
    ("notes", FieldTextFilter),             # ← 元组
]
```

**作者踩过的坑**：最初写成 `("notes", TextFilter)`，`manage.py check` 报：

```text
<class 'workshop.admin_task.TaskAdmin'>: (admin.E115)
The value of 'list_filter[13][1]' must inherit from 'FieldListFilter'.
```

因为 Django 看到元组就按 `FieldListFilter` 校验，而 `TextFilter` 不是。
`config/settings.py` 里没有这个坑，是 `workshop/admin_filters.py` 里改的。

## 4. autocomplete 类：两个

```python
class AutocompleteSelectFilter(AutocompleteMixin, RelatedDropdownFilter):
    form_class = AutocompleteDropdownForm


class AutocompleteSelectMultipleFilter(AutocompleteMixin, MultipleRelatedDropdownFilter):
    form_class = AutocompleteDropdownForm
```

它们继承对应的 `RelatedFieldListFilter` / `MultipleRelatedDropdownFilter`，
表单换成带 `AutocompleteSelect` 的版本；`field_choices` 只返回空选项，
实际选项由 select2 从 `/admin/autocomplete/` 拉取。

### 4.1 autocomplete 的 URL

`AutocompleteMixin` 会给 form 传一个 `data-autocomplete-url`，指向：

```python
class BaseAutocompleteView(ListView):
    paginate_by = 20
    ...
    def get(self, request, *args, **kwargs):
        super().get(request, *args, **kwargs)
        context = self.get_context_data()
        return JsonResponse({
            "results": [{"id": str(obj.pk), "text": str(obj)} for obj in context["object_list"]],
            "pagination": {"more": context["page_obj"].has_next()},
        })
```

注册在 `UnfoldAdminSite.get_urls()` 里？**不是**。

本机实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
for u in admin.site.get_urls():
    if 'autocomplete' in str(u): print(u)
"
```

实际输出：

```text
<URLPattern 'autocomplete/' [name='autocomplete']>
```

它来自 `super().get_urls()`（Django 的 `AdminSite.get_urls()`），不是 Unfold 自己加的。
Unfold 的 `UnfoldAdminSite.get_urls()` 是：

```python
[
    path("search/", self.admin_view(self.search), name="search"),
] + self._get_extra_urls() + super().get_urls()
```

autocomplete 走的是 Django 原生的 `admin:autocomplete`（在 `super().get_urls()` 里）。
`BaseAutocompleteView` 是给**自定义** autocomplete 视图用的基类，不是给过滤器用的。

`AutocompleteSelectFilter` 也不是“前端本地过滤”：它用 Django 的
`AutocompleteSelect` 控件，渲染出 `data-ajax--url="/admin/autocomplete/"`，
每次输入由 select2 发服务端请求；`field_choices` 只返回一个空选项。
`autocomplete_fields` 和这个过滤器走的是同一套 `/admin/autocomplete/` 服务。

| 名字里的 "autocomplete" | 实际行为 |
|---|---|
| `AutocompleteSelectFilter`（过滤器） | 服务端 select2，走 `/admin/autocomplete/` |
| `autocomplete_fields`（ModelAdmin） | 服务端 select2，走 `/admin/autocomplete/` |

## 5. 性能对比

| 过滤器 | 查询次数 | 适用场景 |
|---|---|---|
| `RelatedDropdownFilter` | 1 次（查全部关联对象） | 关联对象 < 1000 |
| `AutocompleteSelectFilter` | 每次输入 1 次 `/admin/autocomplete/` | 关联对象很多，需要搜 |
| `autocomplete_fields` | 每次搜索 1 次 | 关联对象很多 |
| `SliderNumericFilter` | 2~3 次（count + Min/Max 聚合） | 数值分布已知 |
| `RangeNumericFilter` | 0 次额外 | 任意 |

## 6. 本工程的完整过滤器清单

`workshop/admin_filters.py`：

```python
PROJECT_LIST_FILTER = [
    StatusDropdownFilter,                    # Simple，自定义 lookups
    ("status", ChoicesDropdownFilter),       # Field
    ("tags", RelatedDropdownFilter),         # Field
    ("tags", MultipleRelatedDropdownFilter), # Field
    ("tags", AutocompleteSelectMultipleFilter),  # Field
    ("is_archived", BooleanRadioFilter),     # Field
    ("start_date", RangeDateFilter),         # Field
    ("budget", RangeNumericFilter),          # Field
    ("progress", SliderNumericFilter),       # Field
]

TASK_LIST_FILTER = [
    PriorityCheckboxFilter,                  # Simple
    TitleKeywordFilter,                      # Simple
    ("is_done", BooleanRadioFilter),         # Field
    ("priority", ChoicesCheckboxFilter),     # Field
    ("priority", ChoicesRadioFilter),        # Field
    ("project", RelatedDropdownFilter),      # Field
    ("project", AutocompleteSelectFilter),   # Field
    ("project", MultipleRelatedDropdownFilter),  # Field
    ("estimate_hours", SingleNumericFilter), # Field
    ("estimate_hours", RangeNumericFilter),  # Field
    ("estimate_hours", SliderNumericFilter), # Field
    ("due_date", RangeDateFilter),           # Field
    ("created_at", RangeDateTimeFilter),     # Field
    ("notes", FieldTextFilter),              # Field
]
```

注意 `Task` 的 `project` 挂了三个过滤器（`RelatedDropdownFilter` /
`AutocompleteSelectFilter` / `MultipleRelatedDropdownFilter`），
这在真实项目里是**反模式**（用户会困惑），本工程是故意堆叠做演示。

## 7. 可重复实验

### 7.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_filters --noinput
# Ran 14 tests ... OK
```

其中范围/数值/文本相关的 5 条：

```text
test_range_numeric_filter_rejects_non_numeric_field
test_range_date_filter_rejects_non_date_field
test_query_string_filters_queryset
test_list_filter_submit_flag
test_task_filters_instantiated
```

### 7.2 学习者在隔离环境验证

**实验 A：验证参数名**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
for qs in ('?budget_from=10&budget_to=100',
           '?start_date_from=2020-01-01&start_date_to=2030-12-31',
           '?budget_from=abc'):
    r = c.get('/admin/workshop/project/' + qs)
    print(f'{qs:50} {r.status_code} count={r.context[\"cl\"].result_count if r.context else \"?\"}')
"
```

**实验 B：验证日期解析失败静默**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.utils import parse_date_str, parse_datetime_str
print(parse_date_str('2026-01-01'))    # date(2026, 1, 1)
print(parse_date_str('abc'))           # None
print(parse_datetime_str('2026-01-01T10:00:00'))
print(parse_datetime_str('abc'))       # None
"
```

**实验 C：验证 Slider 的额外查询**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.contrib.auth import get_user_model
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
with CaptureQueriesContext(connection) as ctx:
    c.get('/admin/workshop/project/')
sqls = [q['sql'] for q in ctx.captured_queries]
print('总查询数:', len(sqls))
print('含 MIN/MAX 的查询:', [s[:80] for s in sqls if 'MIN' in s.upper() or 'MAX' in s.upper()])
"
```

预期：能看到带 `MIN` / `MAX` 的聚合（来自 `SliderNumericFilter`）。

**实验 D：形态写错的最小复现**

把 `TASK_LIST_FILTER` 里的 `("notes", FieldTextFilter)` 改成
`("notes", TextFilter)`，跑 `manage.py check`，观察 `admin.E115`。

### 7.3 不要做的事

- 不要直接 `new RangeNumericFilter(...)` 做类型校验测试——会先撞上 `title` 缺失。
- 不要给同一个字段挂 3 个过滤器（本工程是反例，只为演示）。
- 不要指望 `?budget=10` 能生效（参数名是 `budget_from`）。
- 不要再给 `SliderNumericFilter` 加 `list_filter_submit=True`（它自己处理）。

## 8. 常见误区

| 误区 | 事实 |
|---|---|
| "范围过滤器的参数是 `?budget=10`" | 是 `?budget_from=10&budget_to=100` |
| "把 RangeNumericFilter 挂到日期字段会抛 TypeError" | 会；用真实字段直接构造也是先抛 TypeError，不是 title 错误 |
| "`TextFilter` 和 `FieldTextFilter` 一样" | 基类不同，一个要自定义 `queryset`，一个自动 `icontains` |
| "`AutocompleteSelectFilter` 走前端本地搜索" | 走服务端 `/admin/autocomplete/`；和 `autocomplete_fields` 是同一套 |
| "日期解析失败会 400" | 静默返回 `None`，条件被忽略 |
| "`SliderNumericFilter` 零成本" | 每次渲染多两条 `MIN/MAX` 聚合查询 |

## 9. 熟练使用清单

- [ ] 能写出四个数值过滤器、两个日期过滤器、两个文本过滤器、两个 autocomplete 过滤器的正确形态
- [ ] 知道 `_from` / `_to` 参数名规则
- [ ] 能解释 `TypeError` 与 `ImproperlyConfigured` 的触发顺序
- [ ] 能区分"过滤器里的 autocomplete"与"`autocomplete_fields`"
- [ ] 知道 `SliderNumericFilter` 的性能代价
- [ ] 知道 `parse_date_str` 失败返回 `None`

## 10. 自测与独立任务

**自测**

1. 为什么 `FieldTextFilter` 的 `lookup_kwarg` 是 `f"{field_path}__icontains"`？
   如果想让它是 `startswith`，要怎么做？
2. `RangeDateFilter.__init__` 里为什么先 `params.pop(...)` 再写 `used_parameters`？
3. 如果给 `Task.estimate_hours` 同时挂 `SingleNumericFilter` 和 `RangeNumericFilter`，
   URL 参数会冲突吗？

**独立任务**

给 `Project` 加一个自定义的"预算区间"过滤器，要求：

- 选项是固定的四档（`0-10万`、`10-50万`、`50-200万`、`200万+`）
- 用 `DropdownFilter` 实现（Simple 形态）
- `queryset()` 里用 `budget__gte` / `budget__lt` 组合

然后写测试验证每一档的筛选结果数量。

**待验证 / 已补测**

- [x] `RangeNumericListFilter` 在真实 `list_filter` 里的用法 —— **已验证：必须子类化**（见 2.1b）
- [x] `SliderNumericFilter` 在空数据库上的表现 —— **已验证**
- [ ] `AutocompleteSelectFilter` 的前端搜索交互 —— **需要浏览器**

### ① 空数据库上的 Min/Max

`SliderNumericFilter` 靠 `queryset.aggregate(Min(...), Max(...))` 取滑块范围。
空 QuerySet 时：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.db.models import Min, Max
from workshop.models import Project
print(Project.objects.none().aggregate(Min('budget'), Max('budget')))
"
```

```text
{'budget__min': None, 'budget__max': None}
```

**结论**：不报错，返回 `None`。但模板的条件是
`{% if choice.min is not None and choice.max is not None and choice.step %}`，
任一为 `None` 就整块显示 `Not enough data.`，**根本不渲染滑块**；
不是“退化成 0~100”。

**另一个风险**在**有数据但只有一个值**时：`SliderNumericFilter.choices` 只在
`total > 1` 时计算 max，所以单值/空库都会走 `Not enough data.` 分支。
本工程 `seed_demo` 的随机预算能避免这种情况，但真实项目里要小心单值字段。

### ② `AutocompleteSelectFilter` 的前端交互

这条**只能在浏览器里验证**。能确认的服务端事实（第 4.1 节）：

- 它的 `field_choices` 只返回空选项，实际选项来自 `/admin/autocomplete/`
- `form_class` 换成 `AutocompleteDropdownForm`，控件是 `AutocompleteSelect`
- 搜索是**服务端请求**，不是前端本地过滤

所以它适合关联对象很多的场景，和 `autocomplete_fields` 共用一套后端。

## 下一讲

[第 12 讲：动作系统 `@action`（一）——四类动作与 URL](12-actions-basic.md)。
从 `action_name = f"{app_label}_{model_name}_{方法名}"` 这一行出发。