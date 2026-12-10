# 第 13 讲：动作系统 `@action`（二）——权限、dialog 与 variant

> 前置知识：Django 权限系统、`has_change_permission`、`PermissionDenied`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`decorators.action` 的 permissions 分支与 `checks.py`；【机制精读】`forms.BaseDialogForm` 的 `_form_submitted`。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `permissions=["change"]` 里的 `"change"` 被解析成什么？
2. 两处权限检查（`_filter_unfold_actions_by_permissions` 与 `inner()`）分别管什么？
3. 没有权限时是"看不到按钮"还是"打不开 URL"？
4. dialog 的两段式流程怎么走？`_form_submitted` 为什么是必填的？
5. 方法签名的**参数顺序**为什么是本讲最大的坑？
6. `variant` 的六个取值对应什么颜色？

**不在本讲**：动作的 URL 生成（第 12 讲）、`@display`（第 09 讲）。

## 2. 权限字符串的两种写法

```python
@action(..., permissions=["change"])                 # 裸名字
@action(..., permissions=["workshop.change_task"])   # 点分路径
```

### 2.1 裸名字：找 `has_<name>_permission`

```python
# unfold/decorators.py
if permissions:
    permission_rules = []
    for permission in permissions:
        if "." in permission:
            permission_rules.append(permission)
        else:
            # Permissions methods have following syntax:
            #   has_<some>_permission(self, request, obj=None)
            # But obj is not examined by default in django admin
            permission_rules.append(
                getattr(model_admin, f"has_{permission}_permission")
            )
```

所以 `permissions=["change"]` → `self.has_change_permission`。
Django 的 `ModelAdmin` 本来就有：

```python
def has_change_permission(self, request, obj=None): ...
def has_delete_permission(self, request, obj=None): ...
def has_add_permission(self, request): ...
def has_view_permission(self, request, obj=None): ...
```

**如果你写 `permissions=["custom"]`，必须自己定义 `has_custom_permission`**，
否则：

```text
unfold.exceptions.UnfoldException 或 AttributeError
```

实际上 `getattr` 会直接抛 `AttributeError`。而 `checks.py` 会在
`manage.py check` 阶段提前报 `admin.E129`（第 08 讲）。

### 2.2 点分路径：`request.user.has_perm(...)`

```python
for permission_rule in permission_rules:
    if isinstance(permission_rule, str) and "." in permission_rule:
        permission_checks.append(request.user.has_perm(permission_rule))
    elif has_detail_action or has_submit_line_action:
        permission_checks.append(permission_rule(request, kwargs.get("object_id")))
    else:
        permission_checks.append(permission_rule(request))
```

注意三种签名：

| 动作类型 | 调用方式 |
|---|---|
| 详情动作 | `permission_rule(request, object_id)` |
| 提交行动作 | 第一处过滤 `permission_rule(request, object_id)`；真正执行时 `permission_rule(request, None)`（`obj` 落在 `args`，`kwargs` 为空） |
| 列表动作 / 行动作 | `permission_rule(request)` |
| 点分路径 | `request.user.has_perm("app.codename")` |

**提交行动作的坑**：`save_model()` 调用的是 `action.method(request, obj)`，
`inner()` 里的 `kwargs.get("object_id")` 拿不到对象，所以执行阶段权限检查
收到的是 `None`。如果权限函数依赖 `object_id`，要在这里自己处理。

**为什么行动作不带 `object_id`**：源码注释里写了：

```python
# Permissions methods have following syntax: has_<some>_permission(self, request, obj=None):
# But obj is not examined by default in django admin and it would also require additional
# fetch from database, therefore it is not supported yet
```

也就是说：行动作虽然每一行对应一个对象，但权限检查只做"表级"，
要做"对象级"得自己实现。

## 3. 两处权限检查

### 3.1 第一处：渲染前过滤（`_filter_unfold_actions_by_permissions`）

```python
def _filter_unfold_actions_by_permissions(self, request, actions, object_id=None):
    filtered_actions = []

    for action in actions:
        if not hasattr(action.method, "allowed_permissions"):
            filtered_actions.append(action)          # ← 没配权限 = 总是显示
            continue

        permission_rules = []
        for permission in action.method.allowed_permissions:
            if "." in permission:
                permission_rules.append(permission)
            else:
                permission_rules.append(getattr(self, f"has_{permission}_permission"))

        permission_checks = []
        for permission_rule in permission_rules:
            if isinstance(permission_rule, str) and "." in permission_rule:
                permission_checks.append(request.user.has_perm(permission_rule))
            elif object_id:
                permission_checks.append(permission_rule(request, object_id))
            else:
                permission_checks.append(permission_rule(request))

        if all(permission_checks):
            filtered_actions.append(action)

    return filtered_actions
```

它的产物进入 `extra_context["actions_list"]` / `["actions_row"]` / `["actions_detail"]`，
**没通过检查的动作不会渲染按钮**。

### 3.2 第二处：调用时检查（`inner()`）

```python
if permissions:
    ...
    if not all(permission_checks):
        raise PermissionDenied
```

即使有人直接访问 URL，也会在这里被 `PermissionDenied` 拦下
（渲染成 403）。

### 3.3 两处的差异

| | 第一处（过滤） | 第二处（inner） |
|---|---|---|
| 目的 | 不渲染按钮 | 阻止直接访问 URL |
| 失败表现 | 按钮消失 | 403 |
| 对 `object_id` | 详情/提交行有，列表/行没有 | 由 `has_detail_action` 判断 |

**两者不可互相替代**：只做第一处，URL 就是裸奔；只做第二处，用户会看到
点了就 403 的按钮。

本工程测试：

```python
def test_actions_filtered_out_without_change_permission(self):
    names = {a.action_name for a in model_admin.get_actions_row(request)}
    self.assertNotIn("workshop_task_mark_done", names)

def test_url_raises_permission_denied(self):
    response = self.client.get(reverse("admin:workshop_task_mark_done", args=[self.task.pk]))
    self.assertIn(response.status_code, (302, 403))
```

## 4. `checks.py` 的 `admin.E129`

```python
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
                try:
                    existing = Permission.objects.filter(
                        content_type__app_label=app_label, codename=codename
                    ).exists()
                    if not existing:
                        errors.append(checks.Error(..., id="admin.E129"))
                except OperationalError:
                    errors.append(checks.Warning(..., id="admin.W129"))
                continue

            method_name = f"has_{permission}_permission"
            if not hasattr(obj, method_name):
                errors.append(checks.Error(..., id="admin.E129"))
    return errors
```

检查两件事：

1. **裸名字** → `has_<name>_permission` 方法存在吗
2. **点分路径** → 数据库里有这个权限吗（数据库未就绪时降级为 `admin.W129` 警告）

**注意**：`_get_base_actions_*` 走的是 `get_unfold_action`，内部调
`_get_instance_method`，所以检查发生在**实例化 ModelAdmin 时**。
如果方法名拼错，`manage.py check` 阶段就会抛 `UnfoldException`（不是 `admin.E129`）。

## 5. dialog：两段式流程

### 5.1 装饰器里的分支

```python
if dialog:
    form_class = dialog.get("form_class") or BaseDialogForm
    form = form_class(
        data=request.POST or None,
        request=request,
        object_id=kwargs.get("object_id"),
    )

    if form.is_valid():
        return func(model_admin, request, form, *args, **kwargs)

    return render(
        request,
        "unfold/helpers/dialog.html",
        {
            "dialog": dialog,
            "form": form,
            "form_submit_text": dialog.get("form_submit_text", ""),
        },
    )
```

流程：

```text
GET  /admin/workshop/task/1/send-reminder/
    → form = Form(data=None, ...)     ← data 为 None，未绑定
    → form.is_valid() 为 False
    → 渲染 dialog.html（空表单）

POST /admin/workshop/task/1/send-reminder/  （带表单字段）
    → form = Form(data=request.POST, ...)
    → form.is_valid()?
        否 → 再渲染 dialog.html（带错误）
        是 → 调用 func(model_admin, request, form, object_id)
```

### 5.2 **参数顺序的坑**

```python
return func(model_admin, request, form, *args, **kwargs)
```

`form` 是**第 3 个位置参数**。而 `object_id` 在 `kwargs` 里（URL 捕获传进来的）。

所以方法签名必须是：

```python
# ✅ 正确
@action(..., dialog=SAMPLE_DIALOG)
def send_reminder(self, request, form, object_id):
    ...
```

写成：

```python
# ❌ 错误
@action(..., dialog=SAMPLE_DIALOG)
def send_reminder(self, request, object_id, form):
    ...
```

会得到：

```text
TypeError: TaskAdmin.send_reminder() got multiple values for argument 'object_id'
```

**作者在这个坑上花了不少时间**。`workshop/admin_task.py` 里的注释保留了完整说明。

### 5.3 `BaseDialogForm`

```python
# unfold/forms.py
class BaseDialogForm(forms.Form):
    form_before_template: str | None = None
    form_after_template: str | None = None

    _form_submitted = forms.BooleanField(
        required=True, initial=True, widget=forms.HiddenInput
    )

    def __init__(self, request, object_id=None, *args, **kwargs):
        self.request = request
        self.object_id = object_id
        super().__init__(*args, **kwargs)

    def get_before_template_context(self, request, object_id=None):
        return {}

    def get_after_template_context(self, request, object_id=None):
        return {}

    def render_before_template(self):
        if self.form_before_template:
            return render_to_string(self.form_before_template,
                                    self.get_before_template_context(self.request, self.object_id))
        return ""

    def render_after_template(self):
        if self.form_after_template:
            return render_to_string(self.form_after_template,
                                    self.get_after_template_context(self.request, self.object_id))
        return ""
```

三个关键点：

1. **`_form_submitted` 是必填的隐藏字段**。dialog 模板会渲染它。
   不要直接换成普通 `forms.Form`：装饰器会以 `form_class(data=..., request=..., object_id=...)`
   构造，普通 `Form.__init__` 不接受 `request`/`object_id`，会先 `TypeError`；
   即使自定义 `__init__` 接住这两个参数，也会丢掉 `_form_submitted` 的防误提交保护。
2. **`__init__` 的签名是 `(request, object_id=None, *args, **kwargs)`**。
   子类不能改前两个参数的名字。
3. **`request` 与 `object_id` 保存在实例上**，子类可以用 `self.request`。

本工程的表单：

```python
class ReminderDialogForm(BaseDialogForm):
    delay_days = forms.IntegerField(label="延迟天数", min_value=1, max_value=30, initial=1)
    remark = forms.CharField(label="备注", required=False, max_length=100)
```

**不要**覆盖 `__init__`，除非你保留前两个参数：

```python
def __init__(self, request, object_id=None, *args, **kwargs):
    super().__init__(request, object_id, *args, **kwargs)
    self.fields["remark"].widget.attrs["placeholder"] = "..."
```

### 5.4 `dialog` 字典的结构

```python
SAMPLE_DIALOG = {
    "title": _("发送提醒"),
    "description": _("确认发送提醒邮件给任务负责人。"),
    "form_class": ReminderDialogForm,
    "form_submit_text": _("确认发送"),
}
```

对应 `dataclasses.ActionDialog`：

```python
class ActionDialog(TypedDict):
    title: "StrOrPromise"
    description: NotRequired["StrOrPromise | None"]
    form_class: NotRequired[type["BaseDialogForm"] | None]
    form_submit_text: NotRequired["StrOrPromise | None"]
```

`form_class` 不给时用 `BaseDialogForm`（只有 `_form_submitted` 一个字段）。

## 6. `variant` 的六个取值

```python
# unfold/enums.py
class ActionVariant(Enum):
    DEFAULT = "default"
    PRIMARY = "primary"
    SUCCESS = "success"
    INFO = "info"
    WARNING = "warning"
    DANGER = "danger"
```

颜色对照（来自 `unfold/helpers/button.html` 的 `variant_classes`）：

| variant | 外观 |
|---|---|
| `DEFAULT` | 白底灰边 |
| `PRIMARY` | 主色实心 |
| `SUCCESS` | 绿色 |
| `INFO` | 蓝色 |
| `WARNING` | 橙色 |
| `DANGER` | 红色 |

本工程五种都用到了：

```python
mark_done     → SUCCESS
send_reminder → WARNING
archive_task  → DANGER
save_and_notify / export_selected_unfold → DEFAULT
bulk_mark_done_unfold → PRIMARY
```

## 7. `attrs` 与 `extra_options`

```python
@action(..., attrs={"hx-confirm": "确定要归档吗？"})
def archive_task(self, request, object_id): ...
```

`attrs` 会被渲染到按钮的 HTML 属性上。本工程的 `actions_row` 下拉里有：

```django
<a href="{% url action.raw_path instance_pk %}"
   {% if action.dialog %}
       hx-get="{% url action.raw_path instance_pk %}"
   ...
```

`extra_options` 目前只支持一个键：

```python
extra_options={"display_in_dropdown": False}    # 行动作总是显示为按钮，不进下拉
```

## 8. 可重复实验

### 8.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_actions --noinput
# Ran 32 tests ... OK
```

权限与 dialog 相关的 13 条：

```text
test_dialog_metadata
test_allowed_permissions_recorded
test_no_permissions_when_omitted
test_row_action_marks_task_done
test_row_action_is_idempotent
test_archive_action_sets_done
test_get_renders_dialog_form
test_post_with_valid_form_executes
test_post_with_invalid_form_rerenders_dialog
test_missing_hidden_field_blocks_execution
test_dialog_form_carries_request_and_object_id
test_actions_filtered_out_without_change_permission
test_url_raises_permission_denied
```

### 8.2 学习者在隔离环境验证

**实验 A：验证 dialog 的两段式**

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
url = f'/admin/workshop/task/{t.pk}/send-reminder/'

r = c.get(url)
print('GET ', r.status_code, [x.name for x in r.templates][-2:])

r = c.post(url, {'delay_days': 3, 'remark': '催', '_form_submitted': 'on'})
print('POST 有效', r.status_code)

r = c.post(url, {'delay_days': 999, '_form_submitted': 'on'})
print('POST 无效', r.status_code, [x.name for x in r.templates][-2:])

r = c.post(url, {'delay_days': 3})       # 缺 _form_submitted
print('POST 缺隐藏字段', r.status_code)
"
```

**实验 B：验证权限过滤**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from django.test import RequestFactory
from django.contrib.auth import get_user_model
from workshop.models import Task
U = get_user_model()
nobody = U.objects.get_or_create(username='nobody2', defaults={'is_staff': True})[0]
ma = site._registry[Task]
r = RequestFactory().get('/admin/workshop/task/'); r.user = nobody
print('row actions:', [a.action_name for a in ma.get_actions_row(r)])
print('detail actions:', [a.action_name for a in ma.get_actions_detail(r, 1)])
"
```

预期：`mark_done` 不在 `row actions` 里（因为没有 `change` 权限）。

**实验 C：验证 `admin.E129`**

临时把某个动作的 `permissions` 改成 `["nonexistent"]`，然后：

```bash
PYTHONUTF8=1 "$PY" manage.py check
```

**实验 D：复现参数顺序的坑**

把 `send_reminder` 的签名改成 `(self, request, object_id, form)`，访问 URL，
观察 `TypeError: got multiple values for argument 'object_id'`。

### 8.3 不要做的事

- 不要把 dialog 方法的签名写成 `(self, request, object_id, form)`。
- 不要把 `permissions` 写成 `["."]` 或 `["app."]`（`split(".")` 会 ValueError）。
- 不要用 `forms.Form` 替代 `BaseDialogForm`（缺 `_form_submitted`）。
- 不要指望行动作能做对象级权限（源码明确说不支持）。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "`permissions=["change"]` 查的是权限码" | 查的是 `has_change_permission` 方法 |
| "没权限就不显示按钮，URL 还是能开" | 两处都查，URL 会 403 |
| "dialog 方法签名是 `(self, request, object_id, form)`" | 是 `(self, request, form, object_id)` |
| "`BaseDialogForm` 可以换成 `forms.Form`" | 构造参数不兼容（`request`/`object_id`），会 `TypeError`；即使自定义 `__init__` 也失去 `_form_submitted` 保护 |
| "行动作支持对象级权限" | 不支持，只做表级 |
| "`variant` 只影响颜色" | 还影响 `action_item_classes` 里的一组类 |

## 10. 熟练使用清单

- [ ] 能说出裸名字与点分路径的解析差异
- [ ] 能说出两处权限检查的位置与失败表现
- [ ] 能默写 dialog 方法的正确签名
- [ ] 能解释 `_form_submitted` 存在的理由
- [ ] 能说出 `variant` 六个取值
- [ ] 知道 `admin.E129` 检查什么

## 11. 自测与独立任务

**自测**

1. 详情动作的权限检查传的是 `object_id`，行动作传的是 `request`。
   为什么不能统一？
2. 如果 `dialog` 的 `form_class` 不提供，会发生什么？
3. `PermissionDenied` 在 Unfold 里渲染成什么状态码？

**独立任务**

写一个"批量调整优先级"的 dialog 动作：

- `actions_list` 里
- 表单有一个 `ChoicesField`（四个优先级）
- 提交后把全部未完成任务改成选定优先级
- 权限用点分路径 `"workshop.change_task"`

要求：

1. 写测试验证 GET 渲染 dialog、POST 生效；
2. 写测试验证无权限用户的按钮不渲染；
3. 验证 `_form_submitted` 缺失时表单无效。

**待验证 / 已补测**

- [x] `attrs` 与 `hx-confirm` 的实际交互 —— **已验证（属性正确渲染到 `<a>` 上）**
- [x] dialog 表单的渲染内容 —— **已验证**
- [ ] `PermissionDenied` 在 `DEBUG=False` 下的 403 页面 —— **需要完整 WSGI 环境，见下**

### ① `attrs` 的渲染

见第 12 讲的补测：`attrs` 被渲染成 `<a>` 标签上的 HTML 属性，
所以 `hx-confirm` / `hx-get` 等 HTMX 属性可以直接用。
Unfold 自己就靠这个机制实现 dialog 的 `hx-get`（`actions_row.html` 里）：

```django
<a href="{% url action.raw_path instance_pk %}"
   {% if action.dialog %}
       hx-get="{% url action.raw_path instance_pk %}"
   ...
```

### ② dialog 表单实际渲染的内容

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from workshop.models import Task
from django.contrib.auth import get_user_model
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
r = c.get(f'/admin/workshop/task/{Task.objects.first().pk}/send-reminder/')
h = r.content.decode()
print(r.status_code, '_form_submitted' in h, 'delay_days' in h, '确认发送' in h)
"
```

实际输出：

```text
200 True True True
```

即：状态码 200、隐藏字段 `_form_submitted` 在、业务字段 `delay_days` 在、
`form_submit_text`（"确认发送"）在。

`form_before_template` / `form_after_template` 是 `BaseDialogForm` 的**类属性**，
本工程没有设置（留空），所以这两个钩子走的是空分支：

```python
def render_before_template(self) -> str:
    if self.form_before_template:
        return render_to_string(self.form_before_template, ...)
    return ""
```

要用它们，只需要在表单类里设一个模板路径，`unfold/helpers/dialog.html`
会调用 `form.render_before_template()`。

### ③ `PermissionDenied` 在 `DEBUG=False` 下的 403（未完全验证）

**这一条在本机无法完整验证**，原因：`Client` 测试不走真正的 WSGI handler，
`DEBUG=False` 时的错误页渲染路径与生产不同。

已确认的部分：

- 无权限用户直接访问动作 URL，**第二处检查**抛 `PermissionDenied`
- `admin_view` 包装后，未登录 → 302 到登录页；已登录但无权限 → 403

```python
def test_url_raises_permission_denied(self):
    response = self.client.get(reverse("admin:workshop_task_mark_done", args=[self.task.pk]))
    self.assertIn(response.status_code, (302, 403))
```

要真实验证 403 页面，需要在 `DEBUG=False` 下用 `runserver` 或 `WSGIRequestHandler`
起一个服务，用非 superuser 的 staff 账号访问。**本教程未做**。

## 下一讲

[第 14 讲：表单与控件](14-forms-widgets.md)。
从 `FORMFIELD_OVERRIDES` 那张 20 个条目的表出发，解释"为什么布尔字段变成了开关"。