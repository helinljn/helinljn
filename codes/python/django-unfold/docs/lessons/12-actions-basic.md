# 第 12 讲：动作系统 `@action`（一）——四类动作与 URL

> 前置知识：Django `ModelAdmin.get_urls()`、`URLPattern`、`update_wrapper`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`decorators.action` + `mixins/action_model_admin.py` + `admin.py::get_urls`；【机制精读】`actions_list` 的下拉结构。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. Unfold 的动作有哪四类？为什么是四类而不是一类？
2. `@action` 装饰器把它变成了什么样的方法？
3. URL 是怎么生成的？`action_name` 的三段式是什么？
4. `actions_list` 支持 dict（下拉），数据结构是什么？
5. Django 原生 `actions` 与 Unfold 的动作能共存吗？

**不在本讲**：权限、dialog 表单（第 13 讲）、`@display`（第 09 讲）。

## 2. 四类动作

| 类型 | 属性 | 出现位置 | 有 URL 吗 |
|---|---|---|---|
| 列表动作 | `actions_list` | changelist 顶部 | ✅ |
| 行动作 | `actions_row` | changelist 每行右侧 | ✅ |
| 详情动作 | `actions_detail` | changeform 顶部 | ✅ |
| 提交行动作 | `actions_submit_line` | changeform 底部按钮栏 | ❌ |

第四类没有 URL，因为它是**表单按钮**：点击后和"保存"走同一个 POST，
由 `save_model()` 检查 `request.POST` 里有没有对应的 name 来决定是否执行。

## 3. `@action` 装饰器

```python
# unfold/decorators.py
def action(
    function=None,
    *,
    permissions=None,
    description=None,
    url_path=None,
    attrs=None,
    icon=None,
    variant=ActionVariant.DEFAULT,
    dialog=None,
    extra_options=None,
):
    def decorator(func):
        @wraps(func)
        def inner(model_admin, request, *args, **kwargs):
            # ① 权限检查（第 13 讲）
            if permissions:
                ...

            # ② dialog（第 13 讲）
            if dialog:
                form_class = dialog.get("form_class") or BaseDialogForm
                form = form_class(data=request.POST or None, request=request,
                                  object_id=kwargs.get("object_id"))
                if form.is_valid():
                    return func(model_admin, request, form, *args, **kwargs)
                return render(request, "unfold/helpers/dialog.html", {...})

            # ③ 直接调用
            return func(model_admin, request, *args, **kwargs)

        # ④ 把元数据挂在 inner 上
        if permissions is not None:  inner.allowed_permissions = permissions
        if description is not None:  inner.short_description = description
        if url_path is not None:     inner.url_path = url_path
        if icon is not None:         inner.icon = icon
        if dialog is not None:       inner.dialog = dialog
        inner.variant = variant if variant is not None else ActionVariant.DEFAULT
        inner.extra_options = extra_options or {}
        inner.attrs = attrs or {}
        inner.original_function_name = func.__name__
        return inner

    if function is None:
        return decorator
    return decorator(function)
```

### 3.1 参数 → 属性

| 参数 | 属性 | 用途 |
|---|---|---|
| `permissions` | `inner.allowed_permissions` | 权限过滤 + 运行时检查 |
| `description` | `inner.short_description` | 按钮文字 |
| `url_path` | `inner.url_path` | URL 段（默认是方法名） |
| `icon` | `inner.icon` | Material Symbols 符号名 |
| `variant` | `inner.variant` | 颜色：default/primary/success/info/warning/danger |
| `dialog` | `inner.dialog` | dict，见第 13 讲 |
| `attrs` | `inner.attrs` | 追加到按钮上的 HTML 属性 |
| `extra_options` | `inner.extra_options` | 目前只支持 `display_in_dropdown` |

### 3.2 必须是 **方法**

```python
def inner(model_admin, request, *args, **kwargs):
```

第一个参数是 `model_admin`。也就是说 `@action` 装饰后的东西是**方法**，
不是普通函数。

如果写在模块顶层：

```python
# ❌ 错误
@action(description="导出")
def export(model_admin, request):
    ...
```

然后放进 `actions_list = ("export",)`：

```text
unfold.exceptions.UnfoldException: Method export specified does not exist on current object
```

因为 `_get_instance_method("export")` 做的是 `getattr(self, "export")`，
而模块级函数不在类上。

**正确做法**：写在 `ModelAdmin` 类里。

```python
# workshop/admin_task.py
@admin.register(Task)
class TaskAdmin(ModelAdmin):
    actions_row = ("mark_done",)

    @action(description="标记完成", url_path="mark-done", icon="task_alt",
            variant=ActionVariant.SUCCESS, permissions=["change"])
    def mark_done(self, request: HttpRequest, object_id: str) -> HttpResponseRedirect:
        mark_task_done(request, object_id)
        return HttpResponseRedirect(reverse("admin:workshop_task_changelist"))
```

注意 `self`：`@action` 的 `inner(model_admin, request, ...)` 里的 `model_admin`
就是 `self`，因为它是被当作方法调用的。

## 4. `action_name` 与 URL

```python
# unfold/mixins/action_model_admin.py
def get_unfold_action(self, action: str) -> UnfoldAction:
    method = self._get_instance_method(action)

    return UnfoldAction(
        action_name=f"{self.model._meta.app_label}_{self.model._meta.model_name}_{action}",
        method=method,
        description=self._get_action_description(method, action),
        path=getattr(method, "url_path", action),
        attrs=method.attrs if hasattr(method, "attrs") else None,
        icon=method.icon if hasattr(method, "icon") else None,
        variant=method.variant if hasattr(method, "variant") else None,
        dialog=method.dialog if hasattr(method, "dialog") else None,
        extra_options=method.extra_options if hasattr(method, "extra_options") else {},
    )
```

三段式：

```text
{app_label}_{model_name}_{方法名}

workshop_task_mark_done
workshop_task_send_reminder
workshop_task_export_selected_unfold
```

**注意是方法名，不是 `url_path`**。`url_path` 只影响 URL 路径：

```python
@action(description="标记完成", url_path="mark-done")
def mark_done(self, request, object_id): ...
```

- `action_name` = `workshop_task_mark_done`
- URL 路径 = `.../task/<pk>/mark-done/`（用了 `url_path`）

本工程测试：

```python
def test_action_name_scheme(self):
    action = model_admin.get_unfold_action("mark_done")
    self.assertEqual(action.action_name, "workshop_task_mark_done")

def test_url_path_override_takes_effect(self):
    url = reverse("admin:workshop_task_mark_done", args=[1])
    self.assertIn("mark-done", url)
    self.assertNotIn("mark_done", url)
```

### 4.1 URL 生成：`ModelAdmin.get_urls`

```python
# unfold/admin.py
def get_urls(self):
    urls = super().get_urls()

    def wrap(view):
        def wrapper(*args, **kwargs):
            return self.admin_site.admin_view(view)(*args, **kwargs)
        wrapper.model_admin = self
        return update_wrapper(wrapper, view)

    custom_urls = [self._path_from_custom_url(u) for u in self.get_custom_urls()]

    actions_list_urls = [
        path(f"{action.path.removesuffix('/')}/", wrap(action.method),
             name=action.action_name)
        for action in self._get_base_actions_list()
    ]

    action_detail_urls = [
        path(f"<path:object_id>/{action.path.removesuffix('/')}/", wrap(action.method),
             name=action.action_name)
        for action in self._get_base_actions_detail()
    ]

    action_row_urls = [
        path(f"<path:object_id>/{action.path.removesuffix('/')}/", wrap(action.method),
             name=action.action_name)
        for action in self._get_base_actions_row()
    ]

    return (
        custom_urls
        + action_row_urls
        + actions_list_urls
        + action_detail_urls
        + urls
    )
```

四类 URL 的形态：

```text
actions_list    →  admin/workshop/task/export/               （无 object_id）
actions_detail  →  admin/workshop/task/<object_id>/send-reminder/
actions_row     →  admin/workshop/task/<object_id>/mark-done/
actions_submit_line →  没有 URL
```

**注意**：`actions_detail` 与 `actions_row` 的 URL 结构**完全一样**。
`reverse` 是按 name 查找的，只要两个动作的方法名不同，就不会因为相同
`url_path` 抛 `NoReverseMatch`；真正的风险是 **`resolve` 或浏览器访问**时，
`get_urls()` 里 `action_row_urls` 排在 `action_detail_urls` 之前，
同路径会先命中 row action。如果两个方法签名不同，运行时可能 `TypeError`。
更稳妥的做法仍是让 `url_path` 唯一：本工程用 `mark-done` / `send-reminder` 区分。

### 4.2 包裹与权限

```python
def wrapper(*args, **kwargs):
    return self.admin_site.admin_view(view)(*args, **kwargs)
```

`admin_view` 做三件事：

1. 检查 `request.user.is_active and request.user.is_staff`，否则重定向到登录页
2. 包 CSRF
3. 设置 `never_cache`

所以**任何**动作 URL 都自动受 staff 保护。但这只是"能登录"，不是"有权限"——
权限在装饰器的 `inner()` 里检查（第 13 讲）。

## 5. `actions_list` 的下拉结构

```python
actions_list = (
    "export_selected_unfold",           # ← 字符串：单项按钮
    {                                   # ← dict：下拉菜单
        "title": "批量工具",
        "icon": "playlist_add_check",
        "variant": "primary",
        "items": ("bulk_mark_done_unfold", "export_selected_unfold"),
    },
)
```

`_extract_action_names` 会把 dict 展平成名字列表：

```python
def _extract_action_names(self, actions):
    results = []
    for action in actions or []:
        if isinstance(action, dict) and "items" in action:
            results.extend(action["items"])
        else:
            results.append(action)
    return results
```

注意：**同一个名字可以出现在多处**（本工程的 `export_selected_unfold`
既是单项也是下拉项，共 4 个 URL：2 个列表级 + 2 个详情级？不是，
`export_selected_unfold` 只在 `actions_list` 里出现两次，所以 `get_urls` 会生成
**两个同名的 path**）。

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.urls import reverse
from django.contrib.admin.sites import site
from workshop.models import Task
ma = site._registry[Task]
urls = [u for u in ma.get_urls() if 'export' in str(u)]
for u in urls: print(u)
"
```

输出显示两个 `admin/workshop/task/export/`。`reverse` 会取第一个。
这是**配置冗余**，本工程保留它是为了演示"同一动作可在多处展示"，
但真实项目里不该这么写。

### 5.1 `_get_actions_navigation`

```python
def _get_actions_navigation(self, provided_actions, allowed_actions, object_id=None):
    navigation = []

    def get_action_by_name(name):
        for action in allowed_actions:
            full_action_name = f"{self.model._meta.app_label}_{self.model._meta.model_name}_{name}"
            if action.action_name == full_action_name:
                return action

    def get_action_path(action):
        path_name = f"{self.admin_site.name}:{action.action_name}"
        return reverse(path_name, args=(object_id,)) if object_id else reverse(path_name)

    def get_action_attrs(action):
        return {
            "title": action.description,
            "icon": action.icon,
            "variant": action.variant,
            "attrs": action.method.attrs,
            "dialog": action.dialog,
            "path": get_action_path(action),
        }

    for nav_item in provided_actions:
        if isinstance(nav_item, str):
            if action := get_action_by_name(nav_item):
                navigation.append(get_action_attrs(action))
        elif isinstance(nav_item, dict):
            if dropdown := build_dropdown(nav_item):
                navigation.append(dropdown)

    return navigation
```

两个要点：

1. **`allowed_actions` 已经被权限过滤过**（`get_actions_list(request)` 的返回值），
   所以不在里面的动作不会出现在导航里。
2. **空下拉会被丢弃**（`build_dropdown` 返回 `None` 时 `if dropdown:` 为假）。

## 6. `actions_submit_line` 的特殊性

```python
# mixins/action_model_admin.py
def save_model(self, request, obj, form, change):
    super().save_model(request, obj, form, change)

    # 保存后检查哪个提交按钮被按下
    for action in self.get_actions_submit_line(request, obj.pk):
        if action.action_name not in request.POST:
            continue

        action.method(request, obj)
```

关键差异：

| | 其他三类 | `actions_submit_line` |
|---|---|---|
| 触发的 HTTP 方法 | GET/POST（自定义） | 必须是 **POST** 表单提交 |
| 参数 | `object_id` | **`obj`（模型实例）** |
| 返回值 | 决定响应 | **被忽略** |
| 何时执行 | URL 被访问时 | `save_model()` 之后 |

所以 `actions_submit_line` 的方法签名是：

```python
@action(description="保存并通知", url_path="save-and-notify")
def save_and_notify(self, request, obj=None):
    notify_after_save(request, obj)
```

**注意**：它没有 `object_id` 参数。装饰器的 `inner(model_admin, request, *args, **kwargs)`
会收到 `action.method(request, obj)` 的 `args=(obj,)`，所以只要签名匹配即可。

本工程测试：

```python
def test_actions_submit_line_has_no_url(self):
    with self.assertRaises(NoReverseMatch):
        reverse("admin:workshop_task_save_and_notify", args=[self.task.pk])
```

## 7. 与 Django 原生 `actions` 共存

```python
class TaskAdmin(ModelAdmin):
    actions = (bulk_mark_done, export_selected)          # Django 原生
    actions_list = (                                     # Unfold
        "export_selected_unfold",
        {"title": "批量工具", "items": ("bulk_mark_done_unfold", "export_selected_unfold")},
    )
```

两者互不干扰：

| | Django `actions` | Unfold 四类 |
|---|---|---|
| 触发方式 | changelist 顶部下拉 + 勾选记录 | 独立按钮 |
| 参数 | `(modeladmin, request, queryset)` | `(model_admin, request, ...)` |
| 是否需要勾选 | 是（除非 `actions_selection_counter`） | 否（`actions_list`） |
| URL | POST 到 changelist | 独立 URL |
| 权限 | Django 的 `has_*_permission` | 装饰器的 `permissions` |

本工程测试：

```python
def test_native_actions_available(self):
    names = [a.short_description for a in TaskAdmin.actions]
    self.assertIn("批量标记完成", names)
    self.assertIn("导出所选任务", names)
```

## 8. 可重复实验

### 8.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_actions --noinput
# Ran 32 tests ... OK
```

URL 与元数据相关的 14 条：

```text
test_action_name_scheme
test_actions_row_url_reverses_with_object_id
test_actions_detail_url_reverses
test_actions_list_url_has_no_object_id
test_actions_list_url_has_no_object_id_segment
test_actions_submit_line_has_no_url
test_url_path_override_takes_effect
test_all_action_urls_resolve
test_icon_passthrough
test_variant_passthrough
test_description_from_decorator
test_dialog_metadata
test_allowed_permissions_recorded
test_no_permissions_when_omitted
```

### 8.2 学习者在隔离环境验证

**实验 A：打印全部动作 URL**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from workshop.models import Task
ma = site._registry[Task]
for name in ma._extract_action_names(ma.actions_list + ma.actions_row + ma.actions_detail + ma.actions_submit_line):
    a = ma.get_unfold_action(name)
    print(f'{a.action_name:42} path={a.path:18} icon={a.icon}')
"
```

**实验 B：验证"动作必须是方法"**

在模块顶层定义：

```python
# workshop/tmp_probe.py（实验后删除）
from unfold.decorators import action

@action(description="探测")
def probe(model_admin, request):
    return None
```

然后在 `TaskAdmin` 里加 `actions_row = ("probe",)` 并访问 changelist，
观察 `UnfoldException`。

**实验 C：验证 URL 前缀**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.urls import reverse
print(reverse('admin:workshop_task_export_selected_unfold'))
print(reverse('admin:workshop_task_mark_done', args=[1]))
print(reverse('admin:workshop_task_send_reminder', args=[1]))
"
```

预期：

```text
/admin/workshop/task/export/
/admin/workshop/task/1/mark-done/
/admin/workshop/task/1/send-reminder/
```

**实验 D：验证 `_extract_action_names`**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from workshop.models import Task
ma = site._registry[Task]
print(ma._extract_action_names(ma.actions_list))
"
```

预期：`['export_selected_unfold', 'bulk_mark_done_unfold', 'export_selected_unfold']`
（同名单出现两次）。

### 8.3 不要做的事

- 不要在模块顶层定义 `@action` 再放进 `actions_*`。
- 不要让 `actions_detail` 与 `actions_row` 用同一个 `url_path`。
- 不要在 `actions_list` 里重复同一个动作（本工程是反例）。
- 不要指望 `actions_submit_line` 的方法能 `redirect`（返回值被忽略）。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "`@action` 装饰普通函数就行" | 必须是 `ModelAdmin` 的方法 |
| "`action_name` 用 `url_path`" | 用**方法名**，`url_path` 只影响路径 |
| "`actions_submit_line` 也有 URL" | 没有，是表单按钮 |
| "`actions_detail` 和 `actions_row` URL 不同" | 结构完全一样，只靠名字区分 |
| "Django 原生 `actions` 和 Unfold 冲突" | 互不干扰，可以共存 |
| "`url_path` 可有可无" | 没有时用方法名，有下划线的话 URL 里会出现 `_` |

## 10. 熟练使用清单

- [ ] 能说出四类动作的展示位置与是否有 URL
- [ ] 能写出 `action_name` 的三段式
- [ ] 能解释为什么 `@action` 修饰的函数必须是方法
- [ ] 能设计一个带下拉的 `actions_list`
- [ ] 知道 `actions_submit_line` 的签名差异
- [ ] 知道 `admin_view` 提供了什么保护

## 11. 自测与独立任务

**自测**

1. 如果一个动作既在 `actions_row` 又在 `actions_detail`，会生成几个 URL？
   它们会冲突吗？
2. `_get_base_actions_list()` 与 `get_actions_list(request)` 的区别是什么？
3. 为什么 `actions_submit_line` 的方法签名里没有 `object_id`？

**独立任务**

给 `Comment` 加三个动作：

- `actions_row`：删除评论（`url_path="delete-comment"`，`variant=DANGER`）
- `actions_detail`：标记为"已读"（`url_path="mark-read"`）
- `actions_list`：导出全部（无 object_id）

要求：

1. 三个动作都写正确的方法签名；
2. 写测试验证三个 URL 都能 `reverse`；
3. 验证 `actions_submit_line` 的 `NoReverseMatch`。

**待验证 / 已补测**

- [x] `attrs` 参数在按钮上的渲染 —— **已验证**
- [x] `extra_options={"display_in_dropdown": False}` 的效果 —— **已验证**
- [x] 两个同名 path 时 `reverse` 的实际选择 —— **已验证：取第一个**

### ① `attrs` 的渲染位置

给 `mark_done` 挂 `attrs = {"hx-confirm": "确定吗？"}`：

```text
hx-confirm 出现: True
片段: ... rounded-default hover:bg-base-100 dark:hover:bg-base-700 ... hx-confirm="确定吗？"
```

属性被渲染到 **`<a>` 标签**上（行动作在下拉里时是 `<a>`，不是 `<button>`）。
所以 HTMX 的 `hx-confirm`、`hx-get`、`data-*` 都能直接用。

### ② `display_in_dropdown` 的两种位置

```python
meth.extra_options = {"display_in_dropdown": False}
```

实测：

```text
mark-done 直接渲染为按钮(非下拉): True
actions_row 区块存在: True
```

| 取值 | 渲染为 |
|---|---|
| `True`（默认） | 收进行尾的 `more_horiz` 下拉菜单 |
| `False` | 直接显示成独立按钮（`unfold/components/button.html`） |

对应模板 `unfold/helpers/actions_row.html` 里的两个分支，判断函数是
`has_row_action_in_dropdown`。

### ③ 同名 path 时 `reverse` 取哪个

本工程的 `actions_list` 里 `export_selected_unfold` 出现了两次（单项 + 下拉项），
所以 `get_urls()` 里生成了两个同名 path：

```text
export 相关 path: ['export/', 'export/']
reverse 结果: /admin/workshop/task/export/
```

`reverse` **取列表中第一个匹配**。由于两个 path 的 pattern 完全相同，
运行时无法区分——这也说明"同一个动作既做单项又做下拉项"是**冗余配置**
（本工程故意保留作为反例）。

**真正要注意的是**：`actions_detail` 与 `actions_row` 的 URL 结构相同
（`<pk>/<path>/`），如果两类用了同一个 `url_path`，`reverse` 会指向先注册的那个
（`actions_row` 先追加），可能调用到签名不匹配的方法。

## 下一讲

[第 13 讲：动作系统 `@action`（二）——权限、dialog 与 variant](13-actions-advanced.md)。
从 `permissions=["change"]` 这一行出发，讲清"找的是哪个方法"。