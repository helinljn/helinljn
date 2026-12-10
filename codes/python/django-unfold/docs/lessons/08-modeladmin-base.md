# 第 08 讲：ModelAdmin 基类与四个 mixin

> 前置知识：Python 多继承与 MRO、`super()` 的链式调用。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`admin.py` 前 120 行 + 四个 mixin 的骨架；【暂缓】每个方法的完整实现（第 09、12~18 讲逐个展开）。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `unfold.admin.ModelAdmin` 的类层次是什么？为什么不直接改 Django 的类？
2. 四个 mixin 各自负责什么？谁会覆盖谁？
3. 哪些属性是"类上真的有"，哪些是"模板读取的鸭子类型"？
4. `ModelAdmin` 提供了哪些自定义钩子（`custom_urls`、`get_changelist` 等）？
5. 为什么 `checks_class` 被换掉了？它检查什么？

**不在本讲**：`@display` 的细节（第 09 讲）、`@action` 的细节（第 12、13 讲）、
inline 的细节（第 15 讲）、dataset（第 18 讲）。

## 2. 类层次

```python
# unfold/admin.py
class ModelAdmin(
    FormFieldModelAdminMixin,
    ActionModelAdminMixin,
    DatasetModelAdminMixin,
    NestedInlinesModelAdminMixin,
    BaseModelAdmin,                    # ← django.contrib.admin.ModelAdmin
):
    action_form = ActionForm
    custom_urls = ()
    ordering_field = None
    hide_ordering_field = False
    list_filter_submit = False
    list_filter_sheet = True
    list_filter_options: dict[str, ListFilterOptionsItem] = {}
    list_fullwidth = False
    list_disable_select_all = False
    list_before_template = None
    list_after_template = None
    change_form_before_template = None
    change_form_after_template = None
    change_form_outer_before_template = None
    change_form_outer_after_template = None
    show_add_link = True
    readonly_preprocess_fields = {}
    warn_unsaved_form = False
    checks_class = UnfoldModelAdminChecks
```

MRO（本机实测）：

```text
workshop.admin_task.TaskAdmin
  → unfold.admin.ModelAdmin
    → FormFieldModelAdminMixin
      → ActionModelAdminMixin
        → DatasetModelAdminMixin
          → NestedInlinesModelAdminMixin
            → django.contrib.admin.options.ModelAdmin
              → BaseModelAdmin
                → object
```

**为什么用 mixin 而不是直接改 Django 的类**：三个原因。

1. 不改别人的包（升级 Django 不会冲突）。
2. 用户可以只挑一部分（比如不继承 `ModelAdmin` 只继承 `TabularInline`）。
3. 每个 mixin 有明确职责，便于按需覆盖。

## 3. 四个 mixin 的职责

| mixin | 文件 | 行数 | 负责 | 覆盖的关键方法 |
|---|---|---:|---|---|
| `FormFieldModelAdminMixin` | `mixins/formfield_model_admin.py` | 185 | 字段 → widget 映射 | `__init__`、`formfield_for_dbfield`、`formfield_for_choice_field`、`formfield_for_foreignkey`、`formfield_for_manytomany`、`formfield_for_nullboolean_field` |
| `ActionModelAdminMixin` | `mixins/action_model_admin.py` | 360 | 四类自定义动作 | `changelist_view`、`changeform_view`、`save_model`、`get_urls`（在 `admin.py` 里） |
| `DatasetModelAdminMixin` | `mixins/dataset_model_admin.py` | 112 | changeform 内嵌数据集合 | `changeform_view` |
| `NestedInlinesModelAdminMixin` | `mixins/nested_inlines_model_admin.py` | 248 | 嵌套 inline | `_create_formsets`、`changeform_view`、`save_formset` |

### 3.1 `FormFieldModelAdminMixin.__init__`：合并 widget 覆盖表

```python
def __init__(self, model, admin_site):
    overrides = copy.deepcopy(FORMFIELD_OVERRIDES)

    for k, v in self.formfield_overrides.items():
        overrides.setdefault(k, {}).update(v)

    self.formfield_overrides = overrides

    super().__init__(model, admin_site)
```

语义：

1. 先深拷贝 Unfold 的全局覆盖表；
2. 再把**你的** `formfield_overrides` 合并进去（你的优先）；
3. 结果赋回实例属性。

所以你在 `ModelAdmin` 里写：

```python
formfield_overrides = {
    models.CharField: {"widget": MyWidget},
}
```

会覆盖 Unfold 对 `CharField` 的默认处理（`UnfoldAdminTextInputWidget`）。

**注意**：`copy.deepcopy` 是必要的，否则多个 ModelAdmin 实例会共享同一份
`FORMFIELD_OVERRIDES`，你的覆盖会污染全局。

### 3.2 `formfield_for_dbfield` 的 RelatedFieldWidgetWrapper 处理

```python
def formfield_for_dbfield(self, db_field, request, **kwargs):
    if isinstance(db_field, models.BooleanField) and db_field.null is True:
        return self.formfield_for_nullboolean_field(db_field, request, **kwargs)

    formfield = super().formfield_for_dbfield(db_field, request, **kwargs)

    if formfield and isinstance(formfield.widget, RelatedFieldWidgetWrapper):
        formfield.widget.template_name = "unfold/widgets/related_widget_wrapper.html"

    return formfield
```

`RelatedFieldWidgetWrapper` 是 Django 给外键套的"外壳"（带着"添加"、"编辑"、
"删除"、"查看"四个小图标）。Django 原版模板是 `admin/widgets/related_widget_wrapper.html`，
Unfold 换成自己的版本，把那四个图标渲染成带文字的下拉菜单。

**这解释了为什么外键控件在 Unfold 里长得不一样**：不是因为换了 widget，
而是因为换了 wrapper 的模板。

### 3.3 `_show_ui_warnings` 与 autocomplete 警告

```python
def _show_ui_warnings(self, request):
    return (
        request.method == "GET"
        and settings.DEBUG
        and get_setting_value("SHOW_UI_WARNINGS", request) is True
    )
```

三个条件同时满足才显示警告：

1. `GET` 请求（不在 POST 后弹）
2. `DEBUG=True`
3. `UNFOLD["SHOW_UI_WARNINGS"] is True`（注意是 `is True`，不是真值判断）

警告内容来自 `_display_autocomplete_fields_warnings`：当一个外键/M2M 字段
**没有加入** `autocomplete_fields`（且不在 readonly / raw_id_fields /
FilteredSelectMultiple / 排除列表中）时，它会提示
“Field ... is not an autocomplete field. Please add it to the `autocomplete_fields` list.”。
和 `list_filter` 无关。本工程没开这个开关。

### 3.4 `ActionModelAdminMixin` 的两个 `*_view`

```python
def changelist_view(self, request, extra_context=None):
    extra_context = extra_context or {}
    actions_row = [...]                       # 行动作
    actions_list = self._get_actions_navigation(...)   # 列表动作（支持下拉）
    extra_context.update({
        "actions_list_hide_default": self.actions_list_hide_default,
        "actions_list": actions_list,
        "actions_row": actions_row,
    })
    return super().changelist_view(request, extra_context)

def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
    extra_context = extra_context or {}
    if object_id:
        actions_submit_line = self.get_actions_submit_line(request, object_id)
        actions_detail = self._get_actions_navigation(...)
        extra_context.update({
            "actions_detail_hide_default": self.actions_detail_hide_default,
            "actions_submit_line": actions_submit_line,
            "actions_detail": actions_detail,
        })
    return super().changeform_view(request, object_id, form_url, extra_context)
```

**都是往 `extra_context` 里塞变量**，没有改渲染逻辑。这是 Unfold 的典型手法：
能通过 context 解决就不覆盖模板。

### 3.5 `DatasetModelAdminMixin` 的 monkeypatch

```python
def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
    self.request = request
    extra_context = extra_context or {}
    datasets = self.get_changeform_datasets(request)

    # Monkeypatch IGNORED_PARAMS
    ignored_params = []
    for dataset in datasets:
        ignored_params.append(f"{dataset.model._meta.model_name}-q")
        ignored_params.append(f"{dataset.model._meta.model_name}-p")
        ignored_params.append("_changelist_filters")

    main.IGNORED_PARAMS = (*IGNORED_PARAMS, *ignored_params)     # ← 改全局

    rendered_datasets = [
        dataset(request=request, extra_context={"object": object_id})
        for dataset in datasets
    ]
    extra_context["datasets"] = rendered_datasets
    ...
```

这是**进程级副作用**，但机制与直觉不同（第 18 讲 6.2 有完整实测）：

```python
from django.contrib.admin.views.main import IGNORED_PARAMS      # ← 模块级快照（6 元组）
...
main.IGNORED_PARAMS = (*IGNORED_PARAMS, *ignored_params)        # ← 右侧是快照，不是 main.xxx
```

**左右两边不是同一个名字**：右侧是 `import` 时绑定的 6 元组快照，左侧写的是
`main.IGNORED_PARAMS`。所以每个 changeform 请求都是"6 元组 + 本次参数"，
**恒为 9 元组，不累积**；无 dataset 的模型会写回 6 元组。

真正的隐患是**跨模型覆盖**：两个模型都挂 dataset 时，后请求的会挤掉前一个的
`xxx-q` / `xxx-p`。

本工程测试：

```python
def test_dataset_ignored_params_patched(self):
    from django.contrib.admin.views import main
    self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
    self.assertIn("task-q", main.IGNORED_PARAMS)
```

第 18 讲会详细说这个设计的影响。

### 3.6 `NestedInlinesModelAdminMixin` 的另一处 monkeypatch

```python
def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
    # Monkey patch all_valid to do nested formsets validation.
    options.all_valid = nested_all_valid
    return super().changeform_view(request, object_id, form_url, extra_context)
```

同样改的是模块级名字（`django.contrib.admin.options.all_valid`）。
影响范围更大：**一旦某个请求走了这个路径，整个进程的所有 ModelAdmin 都用新的校验函数**。

本工程没有使用嵌套 inline（`nested_inlines` 属性），但 mixin 在 MRO 里，
所以每次 changeform 请求都会执行这行 monkeypatch。这是"不得不为"的妥协，
在讲义里值得知道。

## 4. 哪些属性"类上真的有"

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.admin import ModelAdmin
for a in ['conditional_fields','list_sections','list_sections_classes',
          'actions_detail','ordering_field','warn_unsaved_form',
          'list_filter_sheet','per_page','tab']:
    print(f'{a:24}', hasattr(ModelAdmin, a))
"
```

实际输出：

```text
conditional_fields       False
list_sections            False
list_sections_classes    False
actions_detail           True      ← 来自 ActionModelAdminMixin
ordering_field           True
warn_unsaved_form        True
list_filter_sheet        True
per_page                 False
tab                      False
```

### 4.1 鸭子类型属性

这三个**不在类上**，但模板会读：

| 属性 | 谁读它 | 位置 |
|---|---|---|
| `conditional_fields` | `admin/change_form.html`、`unfold/helpers/fieldset_row.html` | `{% if adminform.model_admin.conditional_fields %}` |
| `list_sections` | `admin/change_list_results.html`、`unfold/helpers/change_list_headers.html` | `{% if cl.model_admin.list_sections\|length > 0 %}` |
| `list_sections_classes` | `admin/change_list_results.html` | `{{ cl.model_admin.list_sections_classes }}` |

`per_page` / `tab` / `collapsible` 等是 **inline** 的属性，定义在
`unfold/admin.py::BaseInlineMixin` 上（不在 `ModelAdmin` 上）。

**为什么用鸭子类型**：Unfold 想让这些属性"你有就用，没有就算了"，不想
污染 `ModelAdmin` 的命名空间（可能与用户的属性冲突）。代价是 IDE 会提示
"属性不存在"。

本工程测试把这件事固定下来：

```python
def test_template_ducktyped_attributes_are_not_class_attributes(self):
    for attr in ("list_sections", "list_sections_classes", "conditional_fields"):
        self.assertFalse(hasattr(ModelAdmin, attr))
```

### 4.2 `list_sections` 为什么用 `@property`

本工程的写法：

```python
@property
def list_sections(self):
    from .sections import ProjectSummarySection, ProjectTemplateSection
    return (ProjectSummarySection, ProjectTemplateSection)
```

用类属性也行：

```python
list_sections = (ProjectSummarySection, ProjectTemplateSection)
```

但 `sections.py` 导入了 `models`，直接在 `admin_layout.py` 顶部 `import` 会形成
循环（`admin_layout` → `sections` → `models` → 没问题，问题在 `admin` 的自动发现顺序）。
用 `@property` + 延迟导入最稳。

## 5. `ModelAdmin` 的自定义钩子

除了 Django 原生的那些，Unfold 加了：

| 钩子 | 签名 | 用途 |
|---|---|---|
| `get_custom_urls()` | `() -> tuple[tuple[str, str, View], ...]` | 加自定义 URL |
| `get_action_choices(request, default_choices)` | | 改默认的 action 下拉 |
| `get_changelist(request, **kwargs)` | | 返回 `ChangeList` 类（Unfold 版） |
| `get_formset_kwargs(request, obj, inline, prefix)` | | 给 inline 传 `per_page` / `count` |
| `get_list_display(request)` | | 把 `ordering_field` 自动加进去 |
| `_path_from_custom_url(custom_url)` | | 内部 |

### 5.1 `custom_urls`

```python
def get_urls(self):
    urls = super().get_urls()

    def wrap(view):
        def wrapper(*args, **kwargs):
            return self.admin_site.admin_view(view)(*args, **kwargs)
        wrapper.model_admin = self
        return update_wrapper(wrapper, view)

    custom_urls = [
        self._path_from_custom_url(custom_url)
        for custom_url in self.get_custom_urls()
    ]
    ...
    return custom_urls + action_row_urls + actions_list_urls + action_detail_urls + urls
```

格式：`("path_to_view", "name_of_view", view_itself)`。

类属性里不能写 `self.export_view`（类体求值时没有 `self`）。两种正确写法：

```python
# 写法一：覆盖 get_custom_urls()，用绑定方法
def get_custom_urls(self):
    return (("export/", "export_tasks", self.export_view),)


# 写法二：类属性放模块级函数（不是实例方法）
custom_urls = (
    ("export/", "export_tasks", export_view),
)
```

注意 `view_itself` 是**视图对象**（可以是普通的 `View` 实例，也可以是函数）。
`_path_from_custom_url` 会包 `admin_view` 并塞 `{"model_admin": self}`。

### 5.2 `get_formset_kwargs`

```python
def get_formset_kwargs(self, request, obj, inline, prefix):
    formset_kwargs = super().get_formset_kwargs(request, obj, inline, prefix)

    if hasattr(inline, "per_page") and inline.per_page:
        formset_kwargs["request"] = request
        formset_kwargs["per_page"] = inline.per_page

    if hasattr(inline, "show_count") and inline.show_count:
        formset_kwargs["count"] = inline.get_count(request, obj)          # 可选
        formset_kwargs["count_variant"] = inline.get_count_variant(request, obj)  # 可选

    return formset_kwargs
```

它把 request/per_page 传给 `PaginatedInlineFormSet`（第 15 讲）。

### 5.3 `get_changelist`

```python
def get_changelist(self, request, **kwargs):
    return ChangeList        # unfold.views.ChangeList
```

`unfold.views.ChangeList` 只是对 Django 版的无操作子类：

```python
class ChangeList(BaseChangeList):
    def __init__(self, request, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
```

实际用途是给 `DatasetChangeList` 提供基类。这行代码的存在价值是
**"让差异可见"**：Unfold 想改 ChangeList 时有个统一的入口。

## 6. `checks_class`：`admin.E129`

```python
class UnfoldModelAdminChecks(ModelAdminChecks):
    def check(self, admin_obj, **kwargs):
        return [
            *super().check(admin_obj, **kwargs),
            *self._check_unfold_action_permission_methods(admin_obj),
        ]

    def _check_unfold_action_permission_methods(self, obj):
        actions = [
            *obj._get_base_actions_list(),
            *obj._get_base_actions_detail(),
            *obj._get_base_actions_row(),
            *obj._get_base_actions_submit_line(),
        ]
        errors = []
        for action in actions:
            if not hasattr(action.method, "allowed_permissions"):
                continue

            for permission in action.method.allowed_permissions:
                if "." in permission:
                    app_label, codename = permission.split(".")
                    exists = Permission.objects.filter(
                        content_type__app_label=app_label, codename=codename
                    ).exists()
                    if not exists:
                        errors.append(checks.Error(..., id="admin.E129"))
                else:
                    method_name = f"has_{permission}_permission"
                    if not hasattr(obj, method_name):
                        errors.append(checks.Error(..., id="admin.E129"))
        return errors
```

它检查两件事：

1. **权限字符串形如 `"app_label.codename"`** → 查数据库确认权限存在
2. **权限字符串是裸名字**（如 `"change"`）→ 确认 `ModelAdmin` 上有
   `has_change_permission` 方法

这正是 `manage.py check` 会跑的东西。本工程的 `TaskAdmin`：

```python
@action(..., permissions=["change"])     # → 找 has_change_permission
@action(..., permissions=["delete"])     # → 找 has_delete_permission
```

两个方法 Django 的 `ModelAdmin` 都有，所以检查通过。

## 7. 继承 Unfold 后，你**失去**了哪些 Django 检查

这是本讲最容易被忽略、但实战中最容易踩的一节。

Django 的 `ModelAdminChecks` 里有若干检查带一个「**门**」：只有当子类**没有**
重写某个方法时才执行。`unfold.admin.ModelAdmin` 重写了 `get_list_display`，
于是这些检查在你的 ModelAdmin 上**静默失效** —— `manage.py check` 依然报
`System check identified no issues`，但配置其实是错的。

### 7.1 被掩盖的检查：`admin.E111`

`django/contrib/admin/checks.py`：

```python
def _check_list_display_links(self, obj):
    ...
    # Check only if ModelAdmin.get_list_display() isn't overridden.
    elif obj.get_list_display.__func__ is ModelAdmin.get_list_display:   # ← 门
        return list(chain.from_iterable(...))
    return []
```

`unfold/admin.py`：

```python
def get_list_display(self, request):
    list_display = super().get_list_display(request)

    if self.ordering_field and self.ordering_field not in list_display:
        ...                                    # 为了自动插入 ordering_field
    return list_display
```

它重写 `get_list_display` 的**唯一目的**是自动把 `ordering_field` 插进列表，
但代价就是 `admin.E111`（`list_display_links` 必须是 `list_display` 的子集）
**不再检查**。

### 7.2 一个真实的反例

本工程 `ProjectAdmin` 曾经写错成：

```python
list_display = ("code", project_card, status_badge, "budget",
                "start_date", progress_bar, task_count_column, "is_archived")
list_display_links = ("code", "name")      # ← "name" 不在 list_display 里
```

`manage.py check` 报 **0 issue**，但这是错的。下面用**一个临时的错误配置**
把这条检查的门拆掉，看 Django 本来会说什么：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin import ModelAdmin
from django.contrib.admin.checks import ModelAdminChecks
from django.contrib.admin.sites import site
from workshop.admin_layout import ProjectAdmin
from workshop.models import Project

ma = ProjectAdmin(Project, site)

# 故意造一个 E111：把不在 list_display 里的 'name' 塞进 list_display_links
ma.list_display_links = ('code', 'name')

print('带门（Unfold 实际跑到的）:', ModelAdminChecks()._check_list_display_links(ma))

saved = ProjectAdmin.get_list_display
ProjectAdmin.get_list_display = ModelAdmin.get_list_display   # 拆门
try:
    print('拆门（Django 本来会说的）:', ModelAdminChecks()._check_list_display_links(ma))
finally:
    ProjectAdmin.get_list_display = saved
"
```

实际输出：

```text
带门（Unfold 实际跑到的）: []
拆门（Django 本来会说的）: [<Error: msg="The value of 'list_display_links[1]'
                          refers to 'name', which is not defined in
                          'list_display'.", id='admin.E111'>]
```

**这就是「静默失效」的含义**：带门时 Django 一个字都不说，拆门时立刻报错。

**运行时后果**：`name` 列根本不存在，所以 `list_display_links` 静默退化成
`("code",)` —— 页面不报错，但你以为「项目名也可点」的效果从未生效。

本工程现在的写法只列 `("code",)`，两条检查路径都干净。

### 7.3 自查：哪些 `get_*` 被 Unfold 重写了

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin import ModelAdmin
from unfold.admin import ModelAdmin as U

for name in ('get_list_display', 'get_list_filter', 'get_ordering',
             'get_search_fields', 'get_urls', 'get_queryset'):
    base = getattr(ModelAdmin, name, None)
    mine = getattr(U, name, None)
    flag = 'REWRITTEN -> 对应检查被跳过' if (base and mine and mine is not base) else 'inherited'
    print(f'{name:22} {flag}')
"
```

本机输出：

```text
get_list_display       REWRITTEN -> 对应检查被跳过
get_list_filter        inherited
get_ordering           inherited
get_search_fields      inherited
get_urls               REWRITTEN -> 对应检查被跳过
get_queryset           inherited
```

> **规律**：Django 的检查函数里凡是出现 `xxx.__func__ is ModelAdmin.xxx` 这种
> 「门」，重写对应方法就会让那条检查失效。升级 Django / Unfold 后，
> 用上面这段脚本复查一遍最稳妥。
>
> 这也是 `docs/verify.py` 里加了一条 `list_display_links ⊆ list_display`
> 断言的原因 —— **不能依赖 `manage.py check` 帮你发现这类错误**。

## 8. 可重复实验

### 7.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_modeladmin --noinput
# Ran 24 tests ... OK
```

其中 MRO 与属性相关的 6 条：

```text
test_bases_order
test_issubclass_of_django_modeladmin
test_mro_contains_all_mixins
test_unfold_specific_attributes_exist
test_template_ducktyped_attributes_are_not_class_attributes
test_checks_class_is_unfold_specific
```

### 7.2 学习者在隔离环境验证

**实验 A：打印 MRO**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from workshop.admin_task import TaskAdmin
for i, c in enumerate(TaskAdmin.__mro__):
    print(i, c.__module__ + '.' + c.__name__)
"
```

**实验 B：验证 `formfield_overrides` 的合并**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from workshop.models import Project
from django.db import models
ma = site._registry[Project]
print('CharField 的 widget:', ma.formfield_overrides[models.CharField])
# {'widget': <class 'unfold.widgets.UnfoldAdminTextInputWidget'>}
"
```

**实验 C：验证 `_show_ui_warnings` 的三个条件**

分别改 `SHOW_UI_WARNINGS`、`DEBUG`、请求方法，观察 `_show_ui_warnings` 的返回值。

**实验 D：故意写错权限**

给一个 action 加 `permissions=["nonexistent"]`，然后跑 `manage.py check`，
应该看到 `admin.E129`：

```text
<class '...TaskAdmin'>: (admin.E129) TaskAdmin must define a has_nonexistent_permission() method
```

### 7.3 不要做的事

- 不要直接改 `site-packages/unfold/mixins/*`。
- 不要在 `formfield_overrides` 里写不存在的字段类型。
- 不要依赖 `main.IGNORED_PARAMS` 的初始值（每个 changeform 请求都会重写它）。
- 不要以为 `conditional_fields` / `list_sections` 在类上——IDE 报错是正常的。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "Mixin 顺序随便写" | `BaseModelAdmin` 必须最后，否则 `super()` 链断 |
| "`formfield_overrides` 会替换 Unfold 的表" | 是**合并**，你的优先，Unfold 的兜底 |
| "外键控件变样是因为换了 widget" | 是换了 `related_widget_wrapper.html` 模板 |
| "`conditional_fields` / `list_sections` 是类属性" | 是模板读取的鸭子类型属性 |
| "`IGNORED_PARAMS` 只追加" | 每次 changeform 重算：无 dataset 时写回 6 元组；有则 \*\*覆盖\*\*而非追加（第 18 讲 6.2） |
| "`checks_class` 只检查 Django 原有内容" | 还检查 `@action` 的权限配置 |

## 10. 熟练使用清单

- [ ] 能画出 `ModelAdmin` 的 MRO（五个类）
- [ ] 能说出四个 mixin 各自覆盖了哪些方法
- [ ] 能区分"类属性"与"模板鸭子类型属性"
- [ ] 知道 `custom_urls` 的三元组格式
- [ ] 知道 `admin.E129` 检查的两类问题
- [ ] 能说出两处 monkeypatch 的位置与影响范围

## 11. 自测与独立任务

**自测**

1. 如果 `ModelAdmin` 的基类顺序改成 `BaseModelAdmin` 在最前面，会发生什么？
2. `FormFieldModelAdminMixin.__init__` 为什么用 `setdefault(k, {}).update(v)`
   而不是直接 `overrides[k] = v`？
3. `NestedInlinesModelAdminMixin` 就算你没用嵌套 inline，它的 monkeypatch 也会执行。
   这算设计缺陷吗？有什么替代方案？

**独立任务**

给 `CommentAdmin` 加一个 `custom_urls`：

- 路径 `export/`，名字 `comment_export`
- 视图返回一个 JSON（`{"count": N}`）
- 要求用 `admin_view` 保护（只有 staff 能访问）

然后写测试验证：

1. `reverse("admin:workshop_comment_export")` 能解析；
2. 匿名访问被重定向；
3. 登录后返回 200 且 JSON 正确。

**待验证 / 已补测**

- [x] `formfield_overrides` 的 `setdefault` 在多次实例化后是否污染 —— **已验证：不污染**
- [x] `main.IGNORED_PARAMS` 随请求次数增长的实际表现 —— **已验证：不增长**（见第 18 讲 6.2）
- [x] `checks_class` 在数据库未就绪时的行为 —— **已验证：产生 `admin.W129` 警告**

### ① `deepcopy` 确实隔离了实例

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from django.db import models
from workshop.models import Project, Task, Comment

a, b, c = site._registry[Project], site._registry[Task], site._registry[Comment]
print('三个实例的 dict 是同一对象:', a.formfield_overrides is b.formfield_overrides is c.formfield_overrides)

a.formfield_overrides[models.CharField]['widget'] = 'PROBE'
print('a 改后 b 也变:', b.formfield_overrides[models.CharField]['widget'] == 'PROBE')
"
```

```text
三个实例的 dict 是同一对象: False
a 改后 b 也变: False
```

**结论**：`FormFieldModelAdminMixin.__init__` 里的 `copy.deepcopy(FORMFIELD_OVERRIDES)`
是必要的且有效的。改一个 ModelAdmin 的 widget 不会污染其它 ModelAdmin，
也不会污染全局常量 `FORMFIELD_OVERRIDES`。

**代价**：每个 `ModelAdmin` 实例化时都深拷贝一份 20 条的表。
本工程注册了 7 个 ModelAdmin，其中 `TagAdmin` 继承的是 Django 原生
`admin.ModelAdmin`，只有 6 个走 Unfold 的 `FormFieldModelAdminMixin` → 6 次拷贝，
可以忽略；但如果动态批量创建 ModelAdmin（如 Dataset 每次渲染都 new 一个），
会有可测量的开销（第 18 讲 4.1 提过）。

### ② 数据库未就绪时的 `admin.W129`

`_check_unfold_action_permission_methods` 对**点分路径**的权限会查数据库：

```python
try:
    existing = Permission.objects.filter(...).exists()
    if not existing:
        errors.append(checks.Error(..., id="admin.E129"))
except OperationalError:
    errors.append(checks.Warning(..., id="admin.W129"))
```

本工程的权限都是裸名字（`["change"]`），不查数据库，所以默认情况下走不到这个分支。
用 `unittest.mock` 强制触发：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.db import OperationalError
from unittest.mock import patch
from django.contrib.admin.sites import site
from workshop.models import Task
from workshop import admin_task

ma = site._registry[Task]
fn = admin_task.TaskAdmin.mark_done
fn.allowed_permissions = ['workshop.change_task']      # 点分路径才会查库
try:
    with patch('unfold.checks.Permission') as P:
        P.objects.filter.side_effect = OperationalError('db not ready')
        errs = ma.checks_class()._check_unfold_action_permission_methods(ma)
    for e in errs:
        print(e.id, type(e).__name__, str(e.msg)[:60])
finally:
    fn.allowed_permissions = ['change']
"
```

实际输出：

```text
admin.W129 Warning Could not check for @action decorator permission workshop.change_task
```

**结论**：

- 数据库未就绪 → **`Warning`（`admin.W129`）**，不是 `Error`
- 所以 `manage.py check` **不会**因此失败（warning 不算 issue 计数里的 error）
- 这允许"在 migrate 之前跑 check"这种场景继续工作

**但要注意反面**：真正的权限不存在时生成的是 **`Error`（`admin.E129`）**，
那条会让 `check` 失败。两者的区别只看数据库是否可查询。

## 下一讲

[第 09 讲：列表页与 `@display` 装饰器](09-display-decorator.md)。
从 `display_for_header` 那行 `raise UnfoldException` 出发，把这 10 个参数一个个拆开。