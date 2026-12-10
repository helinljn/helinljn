# 第 16 讲：条件字段与模板注入点

> 前置知识：Alpine.js 的 `x-data` / `x-show`、Django 模板的 `{% include %}`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`change_form.html` 的 6 个注入点 + `fieldset_row.html` 的条件渲染；【机制精读】`changeform_data` / `changeform_condition` 两个模板过滤器。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `conditional_fields` 怎么写？它的值是什么语法？
2. 为什么 `conditional_fields` 不在 `ModelAdmin` 类上，模板却能用？
3. `changeform_data` 和 `changeform_condition` 两个过滤器各做什么？
4. 六个 `*_template` 注入点分别在哪一行？`<form>` 内还是外？
5. 注入点的上下文里有什么？
6. 为什么本工程的 `list_before_template` 在 popup 模式下不渲染？

**不在本讲**：字段集页签（第 07 讲）、inline（第 15 讲）。

## 2. `conditional_fields` 的语法

```python
class TaskAdmin(ModelAdmin):
    conditional_fields = {
        "notes": "priority == 'urgent'",
        "estimate_hours": "priority != 'low'",
    }
```

- **key**：字段名
- **value**：一个 **Alpine.js 表达式**（字符串）

模板渲染时会变成：

```html
<form x-data='{"title": null, "priority": null, "notes": null}'>
    ...
    <div x-show="priority == 'urgent'">
        <input name="notes" ...>
    </div>
```

`changeform_data` 生成的是**占位值**，不是模型初始值：普通字段是 `null`，
`CheckboxSelectMultiple` 是 `[]`；真正的值由 `x-model.fill` 在客户端填入。

### 2.1 为什么值必须是 Alpine 表达式

因为最终落在 `x-show` 上：

```django
{# unfold/helpers/fieldset_row.html #}
{% with adminform.model_admin.conditional_fields|index:field.field.name as conditional_display %}
    <div class="..." {% if has_conditional_display and conditional_display %}x-show="{{ conditional_display }}"{% endif %}>
```

所以你可以写任意 Alpine 表达式：

```python
"budget": "status == 'active' && progress < 100"
"start_date": "!is_archived"
"description": "status == 'done' || status == 'paused'"
```

## 3. `x-data` 从哪来：`changeform_data`

```django
{# unfold/templates/admin/change_form.html 第 35 行 #}
<form {% if adminform.model_admin.conditional_fields %}x-data='{{ adminform|changeform_data }}'{% endif %} ...>
```

```python
# unfold/templatetags/unfold.py
@register.filter
def changeform_data(adminform: AdminForm) -> str:
    fields = {}

    for fieldset in adminform:
        for line in fieldset:
            for field in line:
                if isinstance(field, AdminReadonlyField):
                    continue
                if isinstance(field.field, dict):
                    continue

                if (isinstance(field.field.field.widget, UnfoldAdminSplitDateTimeWidget)
                        or isinstance(field.field.field.widget, UnfoldAdminMoneyWidget)
                        or isinstance(field.field.field.widget, MultiWidget)):
                    for index, _widget in enumerate(field.field.field.widget.widgets):
                        fields[f"{field.field.name}{field.field.field.widget.widgets_names[index]}"] = None
                elif isinstance(field.field.field.widget, CheckboxSelectMultiple):
                    fields[field.field.name] = []
                else:
                    fields[field.field.name] = None

    return mark_safe(json.dumps(fields))
```

它遍历**所有字段集**，生成一个“字段名 → `null`/`[]` 占位”的 JSON（Project changeform 实测）：

```json
{"code": null, "name": null, "status": null, "is_archived": null,
 "description": null, "budget": null, "progress": null,
 "start_date": null, "tags": null}
```

只读字段（如 `task_count_readonly`）会被跳过；`_form_submitted` 属于 dialog 表单，
不出现在 changeform 里。

三个特例：

1. **只读字段跳过**（`AdminReadonlyField`）
2. **多值控件**（`MultiWidget`）拆成多个键（`start_date_0` / `start_date_1`）
3. **`CheckboxSelectMultiple`** 初始化为 `[]`

**为什么要这个 x-data**：Alpine 需要先声明响应式变量，`x-model` 才能绑定。
没有它，`x-show="priority == 'urgent'"` 里的 `priority` 是 undefined。

## 4. `x-model` 从哪来：`changeform_condition`

```django
{# fieldset_row.html #}
{% if has_conditional_display %}
    {% with field|changeform_condition as field %}
        {% include "unfold/helpers/fieldset_row_field.html" %}
    {% endwith %}
{% endif %}
```

```python
@register.filter
def changeform_condition(field: AdminField) -> AdminField:
    if isinstance(field.field, dict):
        return field

    if isinstance(field.field.field.widget, RelatedFieldWidgetWrapper):
        field.field.field.widget.widget.attrs["x-model.fill"] = field.field.name
        field.field.field.widget.widget.attrs["x-init"] = mark_safe(
            f"const $ = django.jQuery; $(function () {{ "
            f"const select = $('#{field.field.auto_id}'); "
            f"select.on('change', (ev) => {{ {field.field.name} = select.val(); }}); }});"
        )
    elif isinstance(field.field.field.widget, UnfoldAdminSelect2Widget):
        # 同上
        ...
    elif (isinstance(field.field.field.widget, UnfoldAdminSplitDateTimeWidget)
          or isinstance(field.field.field.widget, UnfoldAdminMoneyWidget)
          or isinstance(field.field.field.widget, MultiWidget)):
        for index, widget in enumerate(field.field.field.widget.widgets):
            field_name = f"{field.field.name}{field.field.field.widget.widgets_names[index]}"
            widget.attrs["x-model.fill"] = field_name
    else:
        field.field.field.widget.attrs["x-model.fill"] = field.field.name

    return field
```

四个分支：

| widget 类型 | 绑定方式 |
|---|---|
| `RelatedFieldWidgetWrapper`（外键） | `x-model.fill` + `x-init` 里用 jQuery 监听 `<select>` 的 change |
| `UnfoldAdminSelect2Widget` | 同上（select2 不触发原生事件） |
| `MultiWidget`（日期时间、金额） | 每个子 widget 各绑一个 `x-model.fill` |
| 其他 | 直接 `x-model.fill = 字段名` |

**为什么外键要额外用 jQuery**：`RelatedFieldWidgetWrapper` 把 `<select>` 包在
wrapper 里，`x-model` 挂在 wrapper 上无法正确绑定内部的 select；Unfold 用
`x-init` 在 wrapper 上手动挂 jQuery 的 `change` 监听。不是“select 不触发 change”：
Alpine 对 `select`/`checkbox`/`radio` 用的就是 `change` 事件。

## 5. 六个模板注入点

`unfold/templates/admin/change_form.html` 与 `change_list.html` 里共有 6 个
`*_template` 属性，位置各不相同：

```text
admin/change_list.html
  ├── [列表页] list_before_template      第 52 行   changelist 顶部（搜索框之前）
  └── [列表页] list_after_template       第 84 行   changelist 底部（footer 分页之前）

admin/change_form.html
  ├── [表单页] change_form_outer_before_template   第 31 行   <form> 之前
  ├── [表单页] change_form_before_template         第 38 行   <form> 内最前面
  ├── [表单页] change_form_after_template          第 89 行   <form> 内最后面
  └── [表单页] change_form_outer_after_template    第 102 行  <form> 之后
```

### 5.1 源码位置

```django
{# change_list.html #}
{% block content %}
    <div id="content-main">
        ...
        <div class="flex -mx-4 module..." id="changelist">
            <div class="result-list-wrapper ...">
                <div class="grow min-w-0" x-resize="changeListWidth = $width">
                    {% block date_hierarchy %}...{% endblock %}

                    {% if cl.model_admin.list_before_template and not is_popup %}
                        {% include cl.model_admin.list_before_template %}
                    {% endif %}
                    ...
```

```django
{# change_form.html #}
{% block content %}
    <div id="content-main">
        {% block form_before %}{% endblock %}

        {% if adminform.model_admin.change_form_outer_before_template %}
            {% include adminform.model_admin.change_form_outer_before_template %}
        {% endif %}

        <form ...>
            {% csrf_token %}

            {% if adminform.model_admin.change_form_before_template %}
                {% include adminform.model_admin.change_form_before_template %}
            {% endif %}
            ...
            {% if adminform.model_admin.change_form_after_template %}
                {% include adminform.model_admin.change_form_after_template %}
            {% endif %}
        </form>

        {% if datasets and datasets|length > 0 %}...{% endif %}

        {% if adminform.model_admin.change_form_outer_after_template %}
            {% include adminform.model_admin.change_form_outer_after_template %}
        {% endif %}

        {% block form_after %}{% endblock %}
    </div>
{% endblock %}
```

### 5.2 位置对照表

| 属性 | 相对 `<form>` | 能否放 hidden input | 典型用途 |
|---|---|---|---|
| `list_before_template` | — （列表页） | 否（不在表单里） | 统计卡片、筛选提示 |
| `list_after_template` | — （列表页） | 否 | 页脚说明、导出链接 |
| `change_form_outer_before_template` | **之前** | 否 | 面包屑、只读统计 |
| `change_form_before_template` | **之内，最前** | ✅ | 表单级提示、`{% if form.errors %}` |
| `change_form_after_template` | **之内，最后** | ✅ | 隐藏字段、补充说明 |
| `change_form_outer_after_template` | **之后** | 否 | 相关的只读列表 |

本工程测试用 `rindex("<form", ...)` 精确定位边界：

```python
def test_outer_injection_is_outside_form(self):
    html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
    marker = 'id="project_form"'
    form_start = html.rindex("<form", 0, html.index(marker))
    form_end = html.index("</form>", form_start)

    before_pos = html.index("change_form_outer_before_template 注入点")
    after_pos = html.index("change_form_outer_after_template 注入点")

    self.assertLess(before_pos, form_start)
    self.assertGreater(after_pos, form_end)
```

### 5.3 `list_before_template` 的 `not is_popup`

源码里有个额外条件：

```django
{% if cl.model_admin.list_before_template and not is_popup %}
```

**popup 模式**（`?_popup=1`）下不渲染。因为 popup 是一个精简窗口
（用于外键的"添加"弹窗），多出来的内容会挤爆布局。

本工程测试：

```python
def test_injection_not_in_popup(self):
    response = self.client.get("/admin/workshop/project/?_popup=1")
    self.assertNotIn("list_before_template", response.content.decode())
```

## 6. 注入点的上下文

`{% include %}` 默认**继承当前上下文**，所以注入点模板能拿到：

- changelist：`cl`、`opts`、`request`、`is_popup`、`site_title` 等
- changeform：`adminform`、`original`、`opts`、`request`、`errors` 等
- 以及 `GLOBAL_CALLBACK` 注入的一切

本工程的 `list_before.html` 就用了 `cl`：

```django
{% comment %}
Project/Task 列表页顶部注入点：ModelAdmin.list_before_template
{% endcomment %}
<div class="unfold-tutorial-banner mb-4">
    这是通过 <code>list_before_template</code> 注入的内容。当前模型：
    <strong>{{ cl.opts.verbose_name }}</strong>，共 {{ cl.result_count }} 条。
</div>
```

**实测**：注入点渲染出的 `{{ cl.result_count }}` 是**当前页**的条数还是**总数**？
`ChangeList.result_count` 是**总数**（不受分页影响）。

## 7. 写注入点模板的四个坑

### 7.1 `{# ... #}` 不能跨行

作者踩过这个：

```django
{# 第一行
   第二行，里面有 {% if xxx %}
   第三行 #}
<div>...</div>
```

Django 的 `{# #}` 是**单行**注释。跨行时，第二行里出现的 `{% if %}` 会被**真正解析**，
导致：

```text
TemplateSyntaxError: Unclosed tag on line 2: 'if'. Looking for one of: elif, else, endif.
```

正确写法：

```django
{% comment %}
第一行
第二行，里面有 {% if xxx %}
{% endcomment %}
```

本工程的 `workshop/templates/workshop/injections/*.html` 全部用 `{% comment %}`。

### 7.2 不能嵌套 `<form>`

`change_form_*_template` 在 `<form>` 内，再嵌套一个 `<form>` 会让浏览器行为
不可预测（HTML 不允许嵌套 form）。

### 7.3 `change_form_after_template` 的 hidden input 会被提交

本工程故意放了一个：

```django
<input type="hidden" name="injected_by" value="form_after">
```

它会被 POST 提交，但本工程的 admin 不处理它（所以无害）。

**注意**：如果你放了一个和模型字段同名的 input，会覆盖模型表单的值。

### 7.4 `list_*` 注入点不在表单里

`list_before_template` / `list_after_template` 渲染在 `<form id="changelist-form">` 之外，
所以**不能**放 `<input>` 参与操作。要加操作按钮，用 `actions_list`。

## 8. 本工程的注入点文件

```text
workshop/templates/workshop/injections/
├── list_before.html               list_before_template
├── list_after.html                list_after_template
├── form_before.html               change_form_before_template
├── form_after.html                change_form_after_template
├── form_outer_before.html         change_form_outer_before_template
└── form_outer_after.html          change_form_outer_after_template
```

全部挂上：

```python
# workshop/admin_layout.py
class ProjectAdmin(ModelAdmin):
    list_before_template = "workshop/injections/list_before.html"
    list_after_template = "workshop/injections/list_after.html"
    change_form_before_template = "workshop/injections/form_before.html"
    change_form_after_template = "workshop/injections/form_after.html"
    change_form_outer_before_template = "workshop/injections/form_outer_before.html"
    change_form_outer_after_template = "workshop/injections/form_outer_after.html"
```

## 9. `warn_unsaved_form`

```python
class ProjectAdmin(ModelAdmin):
    warn_unsaved_form = True
```

渲染成：

```html
<form ... class="warn-unsaved-form" novalidate>
```

`unfold/js/app.js` 里监听 `beforeunload`，如果表单被修改过就弹"离开此页？"。

本工程测试：

```python
def test_flag_renders_class(self):
    self.assertIn("warn-unsaved-form", self.get_html(...))

def test_task_admin_does_not_set_flag(self):
    self.assertNotIn("warn-unsaved-form", self.get_html(...))
```

## 10. 可重复实验

### 10.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_inlines_layout --noinput
# Ran 24 tests ... OK
```

条件字段与注入点相关的 12 条：

```text
test_conditional_fields_declared
test_changeform_has_alpine_markers
test_changeform_data_filter_outputs_json
test_condition_expression_reaches_html
test_list_before_template_rendered
test_list_after_template_rendered
test_change_form_before_template_inside_form
test_change_form_after_template_inside_form
test_change_form_outer_templates
test_outer_injection_is_outside_form
test_template_attributes_are_class_attributes
test_injection_not_in_popup
test_flag_renders_class
```

### 10.2 学习者在隔离环境验证

**实验 A：打印 `changeform_data` 的输出**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.test.utils import setup_test_environment
from django.contrib.auth import get_user_model
from workshop.models import Task
from unfold.templatetags.unfold import changeform_data

# ⚠ 必须先 setup_test_environment()，否则 r.context 恒为 None
#   （Django 只在测试环境里把模板 context 挂到 response 上）。
#   这是第 10 讲 5.3 节提醒过的同一个坑。
setup_test_environment()

c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
t = Task.objects.first()
r = c.get(f'/admin/workshop/task/{t.pk}/change/')
print(changeform_data(r.context['adminform']))
"
```

**实验 B：验证条件表达式到达 HTML**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Task
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
html = c.get(f'/admin/workshop/task/{Task.objects.first().pk}/change/').content.decode()
i = html.find('x-show=\"priority')
print(html[i:i+120])
"
```

**实验 C：复现跨行注释的错误**

新建一个注入点模板，用跨行 `{# #}` 包一段含 `{% if %}` 的注释，
访问页面观察 `TemplateSyntaxError: Unclosed tag`。

**实验 D：验证 popup 模式**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
a = c.get('/admin/workshop/project/').content.decode()
b = c.get('/admin/workshop/project/?_popup=1').content.decode()
print('正常模式有注入:', 'list_before_template' in a)
print('popup 模式有注入:', 'list_before_template' in b)
"
```

### 10.3 不要做的事

- 不要用跨行 `{# #}`（会炸）。
- 不要在注入点里嵌套 `<form>`。
- 不要在 `list_*` 注入点里放 `<input>`（不在表单内）。
- 不要指望 `conditional_fields` 在**非 changeform** 页面生效（它只在表单页）。
- 不要让条件表达式引用**只读字段**（不会出现在 `x-data` 里）。

## 11. 常见误区

| 误区 | 事实 |
|---|---|
| "`conditional_fields` 是类属性" | 模板读取的鸭子类型属性，类上没有 |
| "条件表达式是 Python" | 是 Alpine.js 表达式 |
| "`x-data` 需要手写" | 由 `changeform_data` 过滤器自动生成 |
| "外键的 `x-model` 能直接工作" | 需要 `x-init` + jQuery 监听 change |
| "`{# #}` 可以跨行" | 只能单行，跨行用 `{% comment %}` |
| "`list_before_template` 永远渲染" | `is_popup` 时跳过 |

## 12. 熟练使用清单

- [ ] 能写出三个不同复杂度的条件表达式
- [ ] 能画出 `x-data` 与 `x-model` 的来源链路
- [ ] 能说出六个注入点相对 `<form>` 的位置
- [ ] 知道 `list_*` 注入点不渲染在 popup 模式
- [ ] 知道 `{# #}` 与 `{% comment %}` 的区别
- [ ] 能解释为什么外键要用 jQuery 监听

## 13. 自测与独立任务

**自测**

1. `changeform_data` 为什么要把 `MultiWidget` 拆成多个键？
2. 如果 `conditional_fields` 的值写成 `"priority == 'urgent'"`，
   而 `priority` 不在 `x-data` 里，会发生什么？
3. `change_form_outer_after_template` 能拿到 `adminform` 吗？

**独立任务**

给 `WeeklyReport` 的 changeform 加一套条件字段：

- `summary` 只在 `week_start` 早于今天时显示
- 加一个 `change_form_before_template`，在表单顶部显示"当前是新增还是编辑"
  （用 `{% if change %}...{% else %}...{% endif %}`）

要求：

1. 写测试断言 `x-show` 表达式正确；
2. 写测试断言注入点内容在 `<form>` 内；
3. 验证新增页与编辑页的提示文字不同。

**待验证 / 已补测**

- [ ] `warn_unsaved_form` 的浏览器行为 —— **需要浏览器（只能验证类名）**
- [ ] `changeform_condition` 在 `Select2Widget` 上的效果 —— 需要浏览器
- [x] 多个条件字段同时生效时的 Alpine 表达式组合 —— **已验证**

### ① 多个条件字段共存

`TaskAdmin.conditional_fields` 里配了两个：

```python
conditional_fields = {
    "notes": "priority == 'urgent'",
    "estimate_hours": "priority != 'low'",
}
```

实测渲染出的 HTML：

```text
条件字段表达式: ['priority != &#x27;low&#x27;', 'priority == &#x27;urgent&#x27;']
x-data 含 notes: True | 含 estimate_hours: True
```

**结论**：两个条件互不干扰，各自生成一个 `x-show`，并且两个字段名都进了
`x-data`（由 `changeform_data` 生成）。修改 `priority` 时两个 `x-show`
会基于同一个响应式变量 **同时**重新求值——这正是 Alpine 的语义，
不需要额外处理优先级。

（`&#x27;` 是 `'` 的 HTML 转义，浏览器解析后是正常单引号。）

### ② `warn_unsaved_form`

服务端只能确认类名：

```text
warn-unsaved-form 类: True
```

真正的"离开页面时弹确认框"是 `unfold/js/app.js` 里监听 `beforeunload`，
属于浏览器行为，**本机无法验证**。可以确认的是：

- `ProjectAdmin.warn_unsaved_form = True` → `<form class="warn-unsaved-form">`
- `TaskAdmin` 没设 → 没有这个类（第 15 讲测试覆盖了正反两面）

### ③ `Select2Widget` 上的 `changeform_condition`

`changeform_condition` 的第二个分支是专门给 `UnfoldAdminSelect2Widget` 的：

```python
elif isinstance(field.field.field.widget, UnfoldAdminSelect2Widget):
    field.field.field.widget.attrs["x-model.fill"] = field.field.name
    field.field.field.widget.attrs["x-init"] = mark_safe(
        f"const $ = django.jQuery; $(function () {{ ... }});"
    )
```

原因：select2 会替换原生 `<select>` 并吞掉 `change` 事件，`x-model` 收不到。
但"初始化后是否真的能触发"依赖 select2 的运行时行为，**需要浏览器验证**。
本工程没有字段用 `Select2Widget`，所以连服务端部分都没覆盖。

## 下一讲

[第 17 讲：Sections——列表行内展开](17-sections.md)。
从 `list_sections` 这一行配置出发，讲清"为什么它必须是一个元组"。