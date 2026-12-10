# 第 15 讲：Inlines——分页、折叠、页签与嵌套

> 前置知识：Django `InlineModelAdmin`、`BaseInlineFormSet`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`unfold/admin.py::BaseInlineMixin` + `forms.PaginationFormSetMixin`；【机制精读】`get_formset_kwargs` 的参数传递。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `unfold.admin.TabularInline` 相对 Django 版多了哪些属性？
2. `per_page` 是怎么变成分页控件的？参数名是什么？
3. `collapsible` / `tab` / `show_title` / `show_count` 分别控制什么？
4. 嵌套 inline 是怎么实现的？代价是什么？
5. `contrib.inlines` 的 `NonrelatedInline` 解决什么问题？

**不在本讲**：字段集页签（第 07 讲）、条件字段（第 16 讲）。

## 2. `BaseInlineMixin` 的 8 个业务属性（另有 `formfield_overrides`）

```python
# unfold/admin.py
class BaseInlineMixin:
    formfield_overrides = FORMFIELD_OVERRIDES_INLINE
    readonly_preprocess_fields = {}
    ordering_field = None
    per_page = None
    show_count = False
    show_title = True
    hide_ordering_field = False       # TODO: rename to show_ordering_field
    collapsible = False
    tab = False


class TabularInline(BaseInlineMixin, FormFieldModelAdminMixin, BaseTabularInline):
    formset = PaginationInlineFormSet


class StackedInline(BaseInlineMixin, FormFieldModelAdminMixin, BaseStackedInline):
    formset = PaginationInlineFormSet


class GenericStackedInline(BaseInlineMixin, FormFieldModelAdminMixin, BaseGenericStackedInline):
    formset = PaginationGenericInlineFormSet


class GenericTabularInline(BaseInlineMixin, FormFieldModelAdminMixin, BaseGenericTabularInline):
    formset = PaginationGenericInlineFormSet
```

| 属性 | 默认 | 效果 |
|---|---|---|
| `per_page` | `None` | 每页条数；`None` 不分页 |
| `show_count` | `False` | 在 inline 标题旁显示计数 badge；有 `get_count` 用它，否则用 `formset.queryset.count` |
| `show_title` | `True` | 是否显示 inline 标题（TabularInline 上默认模板忽略此项） |
| `collapsible` | `False` | StackedInline 的逐行折叠；TabularInline 请用 `classes = ["collapse"]` |
| `tab` | `False` | 是否进 changeform 页签条 |
| `ordering_field` | `None` | 拖拽排序字段 |
| `hide_ordering_field` | `False` | 隐藏排序列但仍渲染手柄 |
| `readonly_preprocess_fields` | `{}` | 只读字段的预处理函数 |

本工程：

```python
class TaskInline(TabularInline):
    model = Task
    per_page = 5
    show_count = True
    collapsible = True
    tab = False
    show_title = True


class CommentInline(StackedInline):
    model = Comment
    per_page = 3
    show_count = True
    collapsible = True
    tab = True            # ← 进页签条
```

## 3. `per_page` 的完整链路

这是本讲最值得逐行读的机制。

### 3.1 第一站：`ModelAdmin.get_formset_kwargs`

```python
# unfold/admin.py
def get_formset_kwargs(self, request, obj, inline, prefix):
    formset_kwargs = super().get_formset_kwargs(request, obj, inline, prefix)

    if hasattr(inline, "per_page") and inline.per_page:
        formset_kwargs["request"] = request
        formset_kwargs["per_page"] = inline.per_page

    if hasattr(inline, "show_count") and inline.show_count:
        if hasattr(inline, "get_count") and callable(inline.get_count):
            formset_kwargs["count"] = inline.get_count(request, obj)

        if hasattr(inline, "get_count_variant") and callable(inline.get_count_variant):
            formset_kwargs["count_variant"] = inline.get_count_variant(request, obj)

    return formset_kwargs
```

三个条件：

1. **`inline.per_page` 必须为真值**（`None` / `0` 都不传）
2. **`request` 也一起传**，因为 formset 要从 `request.GET` 读页码
3. **`show_count=True` 时才查计数**（`get_count` 是用户可选实现的方法，
   不实现就不传 `count`）

### 3.2 第二站：`PaginationFormSetMixin.__init__`

```python
# unfold/forms.py
class PaginationFormSetMixin:
    queryset = None
    request = None
    per_page = None

    def __init__(self, request=None, per_page=None, count=None, count_variant=None,
                 provided_queryset=None, *args, **kwargs):
        self.request = request
        self.per_page = per_page
        self.count = count
        self.count_variant = count_variant
        self.provided_queryset = provided_queryset

        super().__init__(*args, **kwargs)              # ← BaseInlineFormSet 初始化

        if self.provided_queryset is not None:
            self.queryset = self.provided_queryset

        if self.per_page:
            self.paginator = Paginator(self.queryset, self.per_page)
            self.page = self.get_page(self.paginator, self.get_page_num())
            self._queryset = self.page.object_list     # ← 只取当前页
```

关键：**`self._queryset = self.page.object_list`**。Django 的
`BaseModelFormSet` 在第一次访问 `forms`/`total_form_count` 时才读取
`self._queryset`（它们是 `cached_property`），不是 `super().__init__()` 里就按全量算好。
Unfold 在 `super().__init__()` **之后**改 `self._queryset`，所以：

- 第一次访问 `formset.forms` 时，用的是当前页的 `_queryset`
- `total_form_count = 当前页 initial + extra`，不是全量记录数

这个时序很精巧，也是它为什么必须在 `super()` 之后赋值。

### 3.3 页码参数名

```python
def get_pagination_key(self):
    return f"{self.prefix}-page"

def get_page_num(self):
    page = self.request.GET.get(self.get_pagination_key())
    if page and page.isnumeric() and page > "0":        # ← 字符串比较！
        return int(page)

    page = self.request.POST.get(self.get_pagination_key())
    if page and page.isnumeric() and page > "0":
        return int(page)

    return 1
```

**参数名是 `{prefix}-page`**，例如 inline 的 prefix 是 `tasks`：

```text
/admin/workshop/project/1/change/?tasks-page=2
```

**注意 `page > "0"` 是字符串比较**。`"10" > "0"` 为 `True`（因为 `"1" > "0"`），
`"9" > "0"` 也 `True`。但 `"0" > "0"` 是 `False`，所以 0 被排除。
这是个能工作的"技巧"，但不是好习惯。

### 3.4 越界兜底

```python
def get_page(self, paginator, page):
    if page <= paginator.num_pages:
        return paginator.page(page)
    return paginator.page(1)                 # ← 超过总页数 → 回第一页
```

不抛 `EmptyPage`，静默回第一页。

## 4. `show_count` 的计数 badge

当 `show_count=True` 时，`unfold/helpers/inline_count.html` 渲染一个 label：

```django
{% if inline.opts.show_count %}
    {% if inline.formset.count %}
        {% include "unfold/helpers/label.html" with text=inline.formset.count ... %}
    {% else %}
        {% include "unfold/helpers/label.html" with text=inline.formset.queryset.count ... %}
    {% endif %}
{% endif %}
```

两条路径：

- inline 实现了 `get_count(request, obj)` → `ModelAdmin.get_formset_kwargs()` 把返回值作为 `count` 传给 formset，模板显示它；
- 没实现 → 显示 `formset.queryset.count`（**全量**，不是当前页，也不是 `total_form_count`）。

它不是 “N / Total” 格式，也不回退到 `formset.total_form_count`。
`show_count=True` 即使不实现 `get_count` 也会显示，只是数字是 queryset 总数。

## 5. `tab=True`：inline 进页签条

第 07 讲过 `tab_list.html` 同时渲染 `tabs_list` + `inlines_list` + `datasets_list`。
这里补上 `inlines_list` 的来源：

```python
# templatetags/unfold.py :: tab_list
if page == "changeform" and len(data.get("tabs_list") or []) == 0:
    for inline in context.get("inline_admin_formsets") or []:
        if opts and getattr(inline.opts, "tab", False):
            inlines_list.append(inline)
    ...
```

**四个条件**同时满足才会出现在页签里：

1. 当前页面是 `changeform`；
2. 该模型**没有**配置 detail 级 `UNFOLD["TABS"]`（`tabs_list` 为空）；
3. inline 的 `tab = True`；
4. inline 有权限（`has_add_permission` / `has_change_permission`）。

第 2 条最容易漏：一旦给该模型配了 detail TABS，`inlines_list` 根本不会收集，
`tab=True` 的 inline 也不会进页签条。

**注意**：`tab=True` 的 inline **不会**再出现在表单主体里（`change_form.html` 的
`{% block inline_field_sets %}` 会跳过它们？不是——实际上它仍会渲染，
只是被 `x-show` 隐藏）。

更准确地说：`change_form.html` 里：

```django
{% block inline_field_sets %}
    {% for inline_admin_formset in inline_admin_formsets %}
        {% include inline_admin_formset.opts.template %}
    {% endfor %}
{% endblock %}
```

**所有** inline 都会被 include，包括 `tab=True` 的。`tab` 只是让页签条里多一个
锚点，点它时 `activeTab` 变化，对应的 inline 容器显示出来。

## 6. `collapsible`：折叠

`collapsible` 在不同 inline 类型上走两条路：

**TabularInline** 使用 Django 的 `inline_admin_formset.is_collapsible`（即
`"collapse" in inline_admin_formset.classes`）和原生 `<details>/<summary>`：

```django
{# admin/edit_inline/tabular.html #}
{% if inline_admin_formset.is_collapsible %}<details><summary>{% endif %}
    {% include "unfold/helpers/inline_heading.html" %}
{% if inline_admin_formset.is_collapsible %}</summary>{% endif %}
    ...
{% if inline_admin_formset.is_collapsible %}</details>{% endif %}
```

所以 `TabularInline` 上要写 `classes = ["collapse"]`，**不是** `collapsible = True`；
后者在 TabularInline 上默认无效。

**StackedInline** 的逐行折叠才用 `opts.collapsible` + Alpine `openRow`：

```django
{# unfold/helpers/edit_inline/stacked_list.html #}
<div ... {% if inline_admin_formset.opts.collapsible %}
     x-data="{ openRow: ... }"{% endif %}>
```

两种方式都不影响提交；区别只是 `<details>` 是原生 HTML，`openRow` 是 Alpine 状态。

## 7. 嵌套 inline

`NestedInlinesModelAdminMixin` 允许 inline 里再套 inline：

```python
class TaskInline(TabularInline):
    model = Task
    inlines = (CommentInline,)      # ← 任务下面再挂评论


class ProjectAdmin(ModelAdmin):
    inlines = (TaskInline,)
```

### 7.1 实现机制

```python
def _create_formsets(self, request, obj=None, change=False):
    formsets, inline_instances = super()._create_formsets(request, obj, change)
    self._build_nested_formsets(request, obj, formsets, inline_instances, change)
    return formsets, inline_instances


def _build_nested_formsets(self, request, obj, formsets, inline_instances, change):
    for formset, inline in zip(formsets, inline_instances):
        for form in formset.forms:
            nested_formsets = []

            if not hasattr(inline, "inlines"):
                continue

            for inline_class in inline.inlines:
                inline_formset = self._get_nested_formset(
                    request, obj, form, inline, inline_class, change
                )
                if not inline_formset:
                    continue

                inline_formset.inline_type = "stacked"
                if issubclass(inline_class, TabularInline):
                    inline_formset.inline_type = "tabular"

                nested_formsets.append(inline_formset)
                self.nested_formset_media += inline_formset.media      # ← 累加 media

            form.nested_formsets = nested_formsets                     # ← 挂在 form 上

        # 空表单（"添加"那一行）也要有 nested_formsets
        if hasattr(formset, "empty_form") and hasattr(inline, "inlines") and ...:
            formset.form.nested_formsets = []
            for inline_class in inline.inlines:
                ...
                formset.form.nested_formsets.append(inline_formset)
```

**关键设计**：`nested_formsets` 被挂在**每个 form 实例**上，而不是 formset 上。
模板里遍历 `form.nested_formsets` 渲染。

### 7.2 验证的 monkeypatch

```python
def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
    # Monkey patch all_valid to do nested formsets validation.
    options.all_valid = nested_all_valid
    return super().changeform_view(request, object_id, form_url, extra_context)
```

`nested_all_valid` 是一个替代函数，会递归检查嵌套 formset 的 `is_valid()`。

**副作用**：`django.contrib.admin.options.all_valid` 是模块级名字，
一旦某个 changeform 请求执行过这行，**整个进程**的所有 ModelAdmin 都用新版本。
由于 `NestedInlinesModelAdminMixin` 在 `ModelAdmin` 的 MRO 里，
**即使你没用嵌套 inline**，这个 monkeypatch 也会执行。

本工程的 `TaskAdmin` 没配 `inlines` 里的嵌套，但 mixin 在 MRO 里，
所以每次 changeform 请求都会 patch 一次。这是"不得不为"的妥协。

### 7.3 media 的处理

```python
class NestedInlinesModelAdminMixin:
    nested_formset_media = Media()

    # 在 ModelAdmin.media 里：
    @property
    def media(self):
        media = super().media
        if hasattr(self, "nested_formset_media"):
            media += self.nested_formset_media
        ...
```

`nested_formset_media` 是**实例属性**（通过 `+=` 累加），每次请求都会增长。
如果不重置，进程跑久了会越来越大。

**本工程未使用嵌套 inline**，这个坑标注为"待验证"。

## 8. `contrib.inlines`：非关联 inline

Django 的 inline 必须是"父对象的子对象"（有外键）。想在一个对象的详情页里
编辑**不相关**的模型，Django 不支持。

Unfold 的 `contrib.inlines` 提供了：

```python
# unfold/contrib/inlines/admin.py
class NonrelatedInlineMixin(InlineModelAdmin):
    checks_class = NonrelatedModelAdminChecks
    formset = NonrelatedInlineModelFormSet

    def get_form_queryset(self, obj):
        raise NotImplementedError("get_form_queryset must be implemented")

    def save_new_instance(self, parent, instance):
        raise NotImplementedError("save_new_instance must be implemented")


class NonrelatedStackedInline(NonrelatedInlineMixin, StackedInline):
    pass


class NonrelatedTabularInline(NonrelatedInlineMixin, TabularInline):
    pass
```

用法：

```python
class TagInline(NonrelatedTabularInline):
    model = Tag

    def get_form_queryset(self, obj):
        return Tag.objects.all()

    def save_new_instance(self, parent, instance):
        instance.save()
```

要求：

1. 实现 `get_form_queryset(obj)` —— **返回哪些对象**
2. 实现 `save_new_instance(parent, instance)` —— **保存时做什么**

**本工程未使用**（标签已经在 `Project.tags` 的 M2M 自动控件里了）。
标注为"未验证"。

## 9. 本工程的 inline 配置

```python
# workshop/inlines.py
class TaskInline(TabularInline):
    model = Task
    extra = 1
    fields = ("title", "owner", "priority", "is_done", "due_date")
    autocomplete_fields = ("owner",)
    per_page = 5
    show_count = True
    collapsible = True
    tab = False
    show_title = True
    ordering_field = None


class CommentInline(StackedInline):
    model = Comment
    extra = 0
    fields = ("author", "body", "created_at")
    readonly_fields = ("created_at",)
    autocomplete_fields = ("author",)
    per_page = 3
    show_count = True
    collapsible = True
    tab = True
    show_title = True
```

挂载：

```python
# workshop/admin_layout.py
class ProjectAdmin(ModelAdmin):
    inlines = (TaskInline,)        # ← Comment 没有指向 Project 的外键，不能挂在这

# workshop/admin_task.py
class TaskAdmin(ModelAdmin):
    inlines = (CommentInline,)     # ← tab=True，会进页签条
```

**作者踩过的坑**：最初把 `CommentInline` 同时挂在 `ProjectAdmin` 上，
`manage.py check` 报：

```text
<class 'workshop.inlines.CommentInline'>: (admin.E202)
'workshop.Comment' has no ForeignKey to 'workshop.Project'.
```

因为 `Comment` 的外键指向 `Task` 不是 `Project`。修正是把 `ProjectAdmin.inlines`
改成只有 `TaskInline`。

## 10. 可重复实验

### 10.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_inlines_layout --noinput
# Ran 24 tests ... OK
```

inline 相关的 10 条：

```text
test_tabular_inline_mro
test_stacked_inline_mro
test_generic_inlines_use_generic_formset
test_unfold_inline_attributes
test_custom_inline_config
test_nested_inlines_mixin_in_modeladmin_mro
test_project_changeform_has_task_inline
test_inline_pagination_markers
test_task_changeform_has_comment_inline_with_tab
test_get_formset_kwargs_passes_per_page
```

### 10.2 学习者在隔离环境验证

**实验 A：验证分页参数名**

> ⚠ **这个实验会往开发库里写数据**（12 条 `分页测试 N` 任务）。
> 跑完请用下面的清理命令删掉，否则第 17/18 讲的计数会变。

先造 12 个任务，然后访问 `?tasks-page=2`：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Project, Task
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
p = Project.objects.first()
for i in range(12):
    Task.objects.get_or_create(title=f'分页测试 {i}', defaults={'project': p})
for qs in ('', '?tasks-page=2', '?tasks-page=99'):
    r = c.get(f'/admin/workshop/project/{p.pk}/change/{qs}')
    print(f'{qs!r:20} {r.status_code}')
"
```

清理（跑完实验后执行）：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from workshop.models import Task
print('deleted', Task.objects.filter(title__startswith='分页测试').delete())
"
```

**实验 B：验证 `per_page` 不传时的行为**

把 `TaskInline.per_page` 改成 `None`，访问 changeform，
确认 `get_formset_kwargs` 不再传 `per_page`：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from workshop.models import Project
from workshop.inlines import TaskInline
ma = site._registry[Project]
inline = TaskInline(Project, ma.admin_site)
r = RequestFactory().get('/admin/workshop/project/1/change/')
# ⚠ r.user 必须是**真实用户对象**，不是 ModelAdmin：
#   get_formset_kwargs 会走到 has_view_permission -> request.user.has_perm(...)，
#   赋成 ModelAdmin 会抛 AttributeError: 'ProjectAdmin' object has no attribute 'has_perm'
r.user = get_user_model().objects.filter(is_superuser=True).first()
obj = Project.objects.first()
print('per_page=5 :', 'per_page' in ma.get_formset_kwargs(r, obj, inline, 'tasks'))
inline.per_page = None
print('per_page=None:', 'per_page' in ma.get_formset_kwargs(r, obj, inline, 'tasks'))
"
```

**实验 C：验证 `tab=True` 的 inline 在页签条里**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Task
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
t = Task.objects.first()
html = c.get(f'/admin/workshop/task/{t.pk}/change/').content.decode()
print('页签条存在:', 'tabs-wrapper' in html)
print('评论 inline 标题:', '评论' in html)
"
```

**实验 D：复现 `admin.E202`**

把 `CommentInline` 加到 `ProjectAdmin.inlines` 里，跑 `manage.py check`。

### 10.3 不要做的事

- 不要把 `per_page` 设成 `0`（会被当成假值，等于不分页）。
- 不要在 inline 上手动设 `formset`（会覆盖 `PaginationInlineFormSet`）。
- 不要把 `CommentInline` 挂到没有外键关系的 ModelAdmin 上。
- 不要指望 `nested_formset_media` 会重置（它只增不减）。

## 11. 常见误区

| 误区 | 事实 |
|---|---|
| "`per_page=0` 表示不分页" | `0` 为假值，不传参数，等价于不分页，但语义模糊 |
| "页码参数是 `?page=2`" | 是 `?{prefix}-page=2`，如 `?tasks-page=2` |
| "越界页码会 404" | 静默回第一页 |
| "`tab=True` 的 inline 不渲染在表单里" | 仍渲染，只是进页签条 |
| "`collapsible` 会影响提交" | 纯前端显隐 |
| "嵌套 inline 零成本" | 有进程级 monkeypatch + 媒体累加 |

## 12. 熟练使用清单

- [ ] 能说出 8 个 inline 属性及其默认值
- [ ] 能画出 `per_page` 的三站链路
- [ ] 知道页码参数名是 `{prefix}-page`
- [ ] 知道 `show_count` 的 badge 在没实现 `get_count` 时回退到 `formset.queryset.count`
- [ ] 知道 `tab=True` 的 inline 进页签条但仍渲染
- [ ] 知道嵌套 inline 的两处代价
- [ ] 知道 `NonrelatedInline` 要实现的 2 个方法

## 13. 自测与独立任务

**自测**

1. `PaginationFormSetMixin.__init__` 为什么在 `super().__init__()` **之后**
   才设 `self._queryset`？
2. `show_count=True` 但没实现 `get_count`，页面上显示什么？
3. 嵌套 inline 的 `nested_formsets` 挂在 form 上而不是 formset 上，为什么？

**独立任务**

给 `WeeklyReport` 做一个 inline 挂在 `Project` 上：

- `per_page = 3`
- `collapsible = True`
- `show_count = True`
- `get_count(request, obj)` 返回该项目周报总数
- `get_count_variant(request, obj)` 返回 `"success"`（如果全部有摘要）

要求：写测试验证 `get_formset_kwargs` 里 `count` 与 `count_variant` 都被传了。

**待验证 / 已补测**

- [ ] 嵌套 inline 的实际渲染 —— **需要真实的 `inlines` 配置，本工程未使用**
- [ ] `nested_formset_media` 的增长 —— 同上
- [x] `NonrelatedTabularInline` 的可用性 —— **已验证（类可用，需实现两个方法）**
- [ ] `ordering_field` 拖拽排序 —— **需要浏览器**

### ① `NonrelatedTabularInline` 的实际结构

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.contrib.inlines.admin import NonrelatedTabularInline
print([c.__name__ for c in NonrelatedTabularInline.__mro__[:5]])
"
```

```text
['NonrelatedTabularInline', 'NonrelatedInlineMixin', 'TabularInline',
 'BaseInlineMixin', 'FormFieldModelAdminMixin']
```

**继承链验证了正文的说法**：它复用了 `unfold.admin.TabularInline`（所以
`per_page` / `collapsible` / `tab` 等属性都能用），只是换了 formset 和校验类。

必须实现的两个方法（源码里是 `raise NotImplementedError`）：

```python
def get_form_queryset(self, obj):
    raise NotImplementedError("get_form_queryset must be implemented")

def save_new_instance(self, parent, instance):
    raise NotImplementedError("save_new_instance must be implemented")
```

**本工程未使用**（`Tag` 已经通过 `Project.tags` 的 M2M 控件编辑了）。
要真实验证需要新建一个"非关联 inline"的用例，标注为未覆盖。

### ② 嵌套 inline 与 `ordering_field`

这两项都需要真实配置或浏览器交互：

- **嵌套 inline**：要给某个 `TabularInline` 加 `inlines = (...)` 属性，
  本工程没配（第 7 节说明了代价）。
- **`ordering_field`**：拖拽依赖 `x-sort`（Alpine 插件），需要浏览器。

两者的服务端部分（`_build_nested_formsets` 生成 `form.nested_formsets`、
`ordering_field` 被加入 `list_editable`）都可以在源码里读到，
但"能不能拖、嵌套表格长什么样"只能人眼看。

## 下一讲

[第 16 讲：条件字段与模板注入点](16-conditional-injection.md)。
从 `conditional_fields` 这行配置出发，讲清"为什么这个属性不在类上也能工作"。