# 第 09 讲：列表页与 `@display` 装饰器

> 前置知识：Django `list_display`、`admin_order_field`、`short_description`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`decorators.display` + `unfold_list.items_for_result` + `utils.display_for_*`；【机制精读】`change_list_results.html` 的表格骨架。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `@display` 的 10 个参数分别做什么？它们最终落在函数对象的哪个属性上？
2. Django 原生的 `@admin.display` 与 Unfold 的 `@display` 有什么区别？
3. 列表页的一个单元格，从"函数返回值"到"HTML"经过哪几步？
4. 为什么 `header=True` 的返回值必须是 list/tuple？它渲染成什么？
5. `label` / `dropdown` / `boolean` / `image` / `formatting` 分别对应什么 HTML？

**不在本讲**：`list_filter`（第 10、11 讲）、`actions_row`（第 12 讲）、
`list_sections`（第 17 讲）。

## 2. `@display` 的 10 个参数

```python
# unfold/decorators.py
def display(
    function=None,
    *,
    boolean=None,
    image=None,
    ordering=None,
    description=None,
    empty_value=None,
    label=None,
    header=None,
    dropdown=None,
    wrapper_class=None,
    formatting=None,
):
    def decorator(func):
        if boolean is not None and empty_value is not None:
            raise ValueError(
                "The boolean and empty_value arguments to the @display "
                "decorator are mutually exclusive."
            )
        if boolean is not None:    func.boolean = boolean
        if image is not None:      func.image = image
        if ordering is not None:   func.admin_order_field = ordering     # ← Django 的名字
        if description is not None: func.short_description = description # ← Django 的名字
        if empty_value is not None: func.empty_value_display = empty_value
        if label is not None:      func.label = label
        if header is not None:     func.header = header
        if dropdown is not None:   func.dropdown = dropdown
        if wrapper_class is not None: func.wrapper_class = wrapper_class
        if formatting is not None: func.formatting = formatting

        return func

    if function is None:
        return decorator
    else:
        return decorator(function)
```

### 2.1 参数 → 属性映射表

| 参数 | 落在函数上的属性 | 谁读它 |
|---|---|---|
| `boolean` | `func.boolean` | `unfold_list.items_for_result` |
| `image` | `func.image` | **0.110.1 中没有读取点**（保留参数，当前无效果） |
| `ordering` | `func.admin_order_field` | **Django 的 `result_headers`**（表头排序） |
| `description` | `func.short_description` | **Django 的 `result_headers`**（列标题） |
| `empty_value` | `func.empty_value_display` | `unfold_list.items_for_result` |
| `label` | `func.label` | 同 |
| `header` | `func.header` | 同 |
| `dropdown` | `func.dropdown` | 同 |
| `wrapper_class` | `func.wrapper_class` | `unfold_list.result_headers`（表头 class） |
| `formatting` | `func.formatting` | 同（`"price"` 会加 `!text-end tabular-nums`） |

**重要**：`ordering` 和 `description` 用的是 **Django 的**属性名，
所以它们与原生 `@admin.display` 兼容。其余八个是 Unfold 扩展。

### 2.2 `boolean` 与 `empty_value` 互斥

```python
if boolean is not None and empty_value is not None:
    raise ValueError(...)
```

原因：`boolean=True` 时值只可能是"真/假"，渲染成勾/叉，没有"空"的概念。

本工程测试：

```python
def test_display_boolean_and_empty_value_are_mutually_exclusive(self):
    with self.assertRaises(ValueError):
        display(boolean=True, empty_value="—")(lambda obj: None)
```

### 2.3 装饰器返回原函数

```python
return func          # 不包 wrapper
```

这意味着 `@display` 是**纯标记**，不改变调用方式。本工程测试：

```python
def test_decorator_returns_same_function(self):
    def sample(obj): return "x"
    self.assertIs(display(description="d")(sample), sample)
```

## 3. 从返回值到 HTML：`items_for_result`

`unfold/templatetags/unfold_list.py` 的 `items_for_result`（约 196-362 行）是
列表单元格的渲染核心：

```python
def items_for_result(cl, result, form):
    ...
    for field_name in cl.list_display:
        empty_value_display = cl.model_admin.get_empty_value_display()
        row_classes = [f"field-{field_name}", ...]
        f, attr, value = lookup_field(field_name, result, cl.model_admin)
        ...
        if f is None or f.auto_created:
            boolean   = getattr(attr, "boolean", False)
            formatting = getattr(attr, "formatting", None)
            label     = getattr(attr, "label", False)
            header    = getattr(attr, "header", False)
            dropdown  = getattr(attr, "dropdown", False)

            if formatting == "price":
                row_classes.append("!text-end")
                row_classes.append("tabular-nums")

            if label:
                result_repr = display_for_label(value, empty_value_display, label)
            elif dropdown:
                result_repr = display_for_dropdown(result, field_name, value, empty_value_display)
            elif header:
                result_repr = display_for_header(value, empty_value_display)
            else:
                result_repr = display_for_value(value, empty_value_display, boolean)
            ...
        else:
            # 普通字段
            ...
            result_repr = display_for_field(value, f, empty_value_display)
        ...
```

> 这是**节选**：省略了 `ObjectDoesNotExist`、`f.auto_created` 之外的判断、
> `attr` 为空等情况。逐字源码见 `unfold/templatetags/unfold_list.py` 的
> `items_for_result()`；不要把它当成完整可运行实现。

**关键**：四个分支的**优先级**是 `label` > `dropdown` > `header` > `value`。
同时设多个只有第一个生效（不会报错）。

### 3.1 `display_for_value` 的兜底逻辑

```python
def display_for_value(value, empty_value_display, boolean=False):
    if boolean:
        return _boolean_icon(value)          # 勾/叉图标
    elif value is None:
        return empty_value_display
    elif isinstance(value, bool):
        return str(value)
    elif isinstance(value, datetime.datetime):
        return formats.localize(timezone.template_localtime(value))
    elif isinstance(value, datetime.date | datetime.time):
        return formats.localize(value)
    elif isinstance(value, int | decimal.Decimal | float):
        return formats.number_format(value)
    elif isinstance(value, list | tuple):
        return ", ".join(str(v) for v in value)
    else:
        return str(value)
```

注意 `boolean=True` 时**不检查 `None`**，`_boolean_icon(None)` 渲染的是
“未知/不确定”（灰色 `check_indeterminate_small`），不是红叉。
`boolean` 与 `empty_value` 互斥的实际原因是：`boolean` 分支会直接返回图标，
`empty_value` 会被静默忽略，所以装饰器在参数层面直接禁止两者同时出现。

## 4. 五个渲染形态逐一拆解

### 4.1 `boolean=True`：勾/叉图标

```python
def _boolean_icon(field_val):
    return render_to_string("unfold/helpers/boolean.html", {"value": field_val})
```

```django
{# unfold/helpers/boolean.html 的三态结构 #}
<div class="... bg-base-200 text-base-600 ..." title="未知">
    <span class="material-symbols-outlined">check_indeterminate_small</span>
</div>
{# True: 绿色 check_small；False: 红色 close_small #}
```

`None` / `''` 是灰色“未知”，`True` 是绿色勾，`False` 是红色叉。

本工程的用法：

```python
@display(description="已完成", boolean=True)
def done_icon(obj: Task) -> bool:
    return obj.is_done
```

### 4.2 `label`：彩色徽章

```python
def display_for_label(value, empty_value_display, label):
    label_type = None
    multiple = False

    if isinstance(label, dict):
        if isinstance(value, tuple):
            try:
                label_type = label[value[0]]
                value = value[1]
            except KeyError:
                value = value[0]
        elif value in label:
            label_type = label[value]

    if isinstance(value, tuple) or isinstance(value, list):
        multiple = True

    return mark_safe(render_to_string("unfold/helpers/display_label.html", {
        "label": value, "label_type": label_type, "multiple": multiple,
    }))
```

三种写法：

| `label=` | 值 | 效果 |
|---|---|---|
| `True` | 任意 | 默认样式徽章 |
| `"success"` | 任意 | 默认样式（字符串只做“开关”，不指定颜色） |
| `{"low": "default", "high": "warning"}` | 在 dict 里 | 按值查色 |
| `{"low": "default"}` | 不在 dict 里 | `label_type=None`，默认样式 |

可用变体名（来自 `label.html` 的 `type`/`variant` 分支）：`primary` / `success` /
`info` / `warning` / `danger`；其他值（包括 `default`）走默认灰色分支。
要固定成功色，必须写成 dict 并让值命中，例如 `{"任何值": "success"}`，
或直接返回带样式的 HTML。

本工程：

```python
PRIORITY_LABEL_MAP = {
    "low": "default", "normal": "info", "high": "warning", "urgent": "danger",
}

@display(description="优先级", label=PRIORITY_LABEL_MAP)
def priority_label(obj: Task) -> str:
    return obj.priority            # ← 返回的是 "high"，dict 用它查 "warning"
```

### 4.3 `dropdown=True`：下拉菜单

```python
def display_for_dropdown(result, field_name, value, empty_value_display):
    return render_to_string("unfold/helpers/display_dropdown.html", {
        "instance": result, "field_name": field_name, "value": value,
    })
```

要求返回值是 **dict**：`{"title": "入口", "items": [{"title": ..., "link": ...}, ...]}`。
模板读的是 `value.title` / `value.items`；直接返回 list 会渲染出一个空单元格。
还可以用 `content`（原始 HTML）、`width` / `height` / `max_height` / `striped` 控制浮层。

本工程：

```python
@display(description="快捷入口", dropdown=True)
def quick_actions(obj: Task) -> dict:
    return {
        "title": "快捷入口",
        "items": [
            {"title": "查看项目", "link": f"/admin/workshop/project/{obj.project_id}/change/"},
            {"title": "查看评论", "link": f"/admin/workshop/comment/?task__id__exact={obj.pk}"},
        ],
    }
```

### 4.4 `header=True`：头像 + 主副标题

**这是最容易被误用的一个**。名字叫 `header`，但**不是"分组表头"**。

```python
def display_for_header(value, empty_value_display):
    if not isinstance(value, list) and not isinstance(value, tuple):
        raise UnfoldException("Display header requires list or tuple")

    return mark_safe(render_to_string("unfold/helpers/display_header.html", {"value": value}))
```

模板读取四个下标：

```django
<span class="flex gap-4 items-center">
    {% if value.3 and value.3.path %}
        {# 图片：value.3 是 dict {path, as_background, width, height, squared, borderless} #}
        <img src="{{ value.3.path }}" ... />
    {% elif value.2 %}
        {# 首字母圆块 #}
        <span class="bg-white border ... rounded-full ... w-8">{{ value.2 }}</span>
    {% endif %}

    <span class="flex flex-col text-start">
        {% if value.0 %}<strong class="block font-normal">{{ value.0 }}</strong>{% endif %}
        {% if value.1 %}<p class="text-base-500">{{ value.1 }}</p>{% endif %}
    </span>
</span>
```

所以：

| 下标 | 含义 |
|---|---|
| `value.0` | 主标题（粗体） |
| `value.1` | 副标题（灰色小字） |
| `value.2` | 首字母圆块文本 |
| `value.3` | 图片 dict（优先于 `value.2`） |

本工程的正确用法：

```python
@display(description="项目卡片", header=True)
def project_card(obj: Project) -> tuple:
    return (
        obj.name,                                          # value.0 主标题
        f"{obj.get_status_display()} · 预算 {obj.budget} 万",  # value.1 副标题
        obj.code[:2].upper(),                              # value.2 首字母
        None,                                              # value.3 无图片
    )
```

渲染结果（实测）：

```html
<td class="field-project_card ...">
<span class="flex gap-4 items-center">
    <span class="bg-white border border-base-200 flex font-medium h-8 justify-center
                 items-center rounded-full text-xs uppercase w-8 ...">PR</span>
    <span class="flex flex-col text-start">
        <strong class="block font-normal">数据报表中台</strong>
        <p class="text-base-500">规划中 · 预算 142.11 万</p>
    </span>
</div>
</td>
```

**作者踩过的坑**：最开始写成 `header="任务统计"`（字符串），运行时抛
`UnfoldException: Display header requires list or tuple`。
`header` 只接受 `True`，不接受字符串。

### 4.5 `formatting="price"`：右对齐 + 等宽数字

```python
if formatting == "price":
    row_classes.append("!text-end")
    row_classes.append("tabular-nums")
```

只是加两个 CSS 类，不改变值本身。本工程未使用。

### 4.6 `wrapper_class`：作用在**表头**，不是单元格

⚠ 我最初写的是"给 `<td>` 加自定义类"，**这是错的**。

`grep -n wrapper_class templatetags/unfold_list.py` 只有两处，都在 `result_headers`
（生成 `<th>`）里：

```python
# unfold/templatetags/unfold_list.py :: result_headers
th_classes = ["column-" + field_name]

if hasattr(attr, "wrapper_class"):
    th_classes.append(attr.wrapper_class)      # ← 加到 <th> 的 class
```

而 `items_for_result`（生成 `<td>`）**完全不读这个属性**——实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
import inspect
from unfold.templatetags import unfold_list
src = inspect.getsource(unfold_list.items_for_result)
for a in ('wrapper_class','formatting','image'):
    print(f'{a:16}', a in src)
"
```

```text
wrapper_class    False
formatting       True
image            False
```

**结论**：`wrapper_class` 用来给**列标题**加宽度/对齐之类的类，
不影响单元格内容。想控制单元格样式，目前没有 `@display` 层面的钩子，
只能让函数自己返回带 class 的 HTML（如 `format_html`）。

### 4.7 `image=True`：**这个参数是无效的**

⚠ 我最初写的是"`func.image` 会被读取"，**这是错的**。

全包搜索（`.py` + `.html`）结果：`image` 作为**函数属性**只出现一次，
在 `decorators.py` 里被**写入**：

```python
# unfold/decorators.py 第 160 行
if image is not None:
    func.image = image
```

而 `hasattr(..., "image")` 的读取点：**零个**。`items_for_result` 里没有，
`unfold_list.py` 里没有，任何模板里也没有读 `attr.image`。

**结论**：`@display(image=True)` 是 **0.110.1 里的死参数**——设置它不会
产生任何效果，也不会报错。想要缩略图，有两条路：

1. **用 `header=True` 的四元组**，第 4 项传图片 dict：

   ```python
   return (obj.name, obj.desc, None, {"path": obj.avatar.url, "width": 40, "height": 40})
   ```

   这是真正被 `display_header.html` 消费的路径（第 4.4 节讲过）。

2. **自己返回 `<img>`**：

   ```python
   @display(description="头像")
   def avatar(self, obj):
       return format_html('<img src="{}" class="h-8 w-8 rounded-full">', obj.image.url)
   ```

**这个发现值得单独记一笔**：`@display` 的 10 个参数里，
`image` 是唯一一个"文档/类型提示里存在、实现里没用"的。其余 9 个都有对应读取点。

## 5. 与 Django 原生 `@admin.display` 的关系

Django 的：

```python
@admin.display(description="...", boolean=True, ordering="...", empty_value="...")
def col(obj): ...
```

设置的是 `short_description` / `boolean` / `admin_order_field` / `empty_value_display`。

Unfold 的 `@display` 是**超集**：兼容上面四个，再加 `image` / `label` /
`header` / `dropdown` / `wrapper_class` / `formatting`。

所以理论上可以混用：用 `@admin.display` 只能得到原生效果（没有徽章/下拉），
用 `@display` 才能拿到 Unfold 的渲染。

## 6. 表头：`result_headers`

列标题由 `unfold/templatetags/unfold_list.py::result_headers(cl)` 生成，
逻辑与 Django 类似：

- 读 `short_description` 作为标题
- 读 `admin_order_field` 决定是否可点排序

本工程测试：

```python
def test_ordering_sets_admin_order_field(self):
    self.assertEqual(due_column.admin_order_field, "due_date")
```

## 7. 一个完整的 `list_display`

本工程的 `TaskAdmin`：

```python
list_display = (
    "title",             # 普通字段
    "project",           # 外键（走 display_for_field）
    "owner",             # 外键
    priority_label,      # @display(label=dict)
    done_icon,           # @display(boolean=True)
    due_column,          # @display(empty_value=..., ordering=...)
    "estimate_hours",    # 整数（number_format）
    quick_actions,       # @display(dropdown=True)
    "is_done",           # 布尔字段（list_editable 要求）
)
list_editable = ("is_done",)     # ← 要求 is_done 在 list_display 里（admin.E122）
```

`is_done` 出现两次的语义不同：`done_icon` 是只读的图标列，`is_done` 是可编辑的
勾选框列。两者并存是合法的（Django 只检查字段本身是否在 `list_display`）。

## 8. 可重复实验

### 8.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_modeladmin --noinput
# Ran 24 tests ... OK
```

`@display` 相关的 16 条：

```text
test_description_sets_short_description
test_boolean_flag
test_ordering_sets_admin_order_field
test_empty_value_display
test_label_dict_passthrough
test_dropdown_flag
test_header_flag
test_display_boolean_and_empty_value_are_mutually_exclusive
test_decorator_returns_same_function
test_boolean_column_renders_icon_markup
test_label_column_renders_badge
test_header_column_renders_avatar_block
test_dropdown_column_rendered
test_ordering_column_present
test_priority_value_appears
test_tag_admin_uses_plain_django_modeladmin
```

### 8.2 学习者在隔离环境验证

**实验 A：验证四个分支的优先级**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.utils import display_for_label, display_for_header, display_for_dropdown

# label > dropdown > header > value
print('label :', display_for_label('high', '-', {'high': 'warning'})[:60])
print('header:', display_for_header(('主','副','首',None), '-')[:60])
try:
    display_for_header('not a tuple', '-')
except Exception as e:
    print('header 传字符串:', type(e).__name__, e)
"
```

**实验 B：`header` 的图片分支**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.utils import display_for_header
html = display_for_header(('名字','副标题',None,{'path':'/static/x.png','width':40,'height':40}), '-')
print('含 img:', '<img' in html)
print('含 background-image:', 'background-image' in html)
html2 = display_for_header(('名字','副标题',None,{'path':'/static/x.png','as_background':True}), '-')
print('background 分支:', 'background-image' in html2)
"
```

**实验 C：验证 `label` 的多值**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.utils import display_for_label
# 传 tuple 且 label 是 dict：用 value[0] 查色，用 value[1] 显示
print(display_for_label(('warning','警告文本'), '-', {'warning':'warning'})[:120])
# 传 list：multiple=True
print('multiple:', 'multiple' in display_for_label(['a','b'], '-', True).lower() or 'ok')
"
```

### 8.3 不要做的事

- 不要把 `header` 写成字符串。
- 不要同时设 `boolean` 和 `empty_value`。
- 不要指望 `header` 是"表头分组"（Unfold 0.110.1 没有这个功能）。
- 不要在外键字段上同时用 `autocomplete_fields` 和自定义 widget 覆盖而不管
  `RelatedFieldWidgetWrapper`（会丢失"添加/编辑"按钮）。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "`header=True` 是表头分组" | 是"头像 + 主副标题"三元组，返回值必须是 list/tuple |
| "`header` 可以传字符串" | 抛 `UnfoldException` |
| "`label` 的 dict 值决定显示文本" | 决定**颜色变体**，显示文本仍是值本身 |
| "四个渲染标记可以叠加" | 优先级 `label > dropdown > header > value`，只取第一个 |
| "`boolean=True` 时 None 会显示空值" | 会显示叉（所以与 `empty_value` 互斥） |
| "`ordering` 是 Unfold 的属性" | 就是 Django 的 `admin_order_field` |

## 10. 熟练使用清单

- [ ] 能默写 `@display` 的 10 个参数与对应属性
- [ ] 能说出四个渲染分支的优先级
- [ ] 能正确使用 `header` 的四元组
- [ ] 能解释 `boolean` 与 `empty_value` 为什么互斥
- [ ] 知道 `description` / `ordering` 与 Django 原生兼容
- [ ] 能写一个自定义 HTML 列（不走 `@display`，直接返回 `format_html`）

## 11. 自测与独立任务

**自测**

1. `display_for_label` 收到 `value=("urgent", "紧急")` 和
   `label={"urgent": "danger"}` 时，会用什么查色、显示什么？
2. 如果 `@display(header=True)` 的函数返回 `[]`（空 list），会怎样？
3. 为什么 `@display` 装饰器不包 `functools.wraps`？

**独立任务**

给 `WeeklyReport` 加四列，全部用 `@display`：

- 项目名（`header=True`，带首字母）
- 周起始日期（`ordering`）
- 摘要（超过 20 字截断，`empty_value="—"`）
- 状态徽章（`label=dict`，'提前'/'正常'/'延期' 三种色）

要求：写测试断言 `short_description` / `admin_order_field` / `label` 三个属性，
并且断言渲染出的 HTML 里有 `field-` 前缀的类名。

**待验证 / 已补测**

- [x] `image=True` 的实际渲染 —— **已验证：这个参数无效（包内无人读取）**
- [x] `wrapper_class` 的作用位置 —— **已验证：`<th>` 而非 `<td>`（原文写反了）**
- [ ] `formatting="price"` 的右对齐视觉效果 —— **需要真实浏览器截图，无法在此验证**

前两条的实测见 4.6 / 4.7 两节，结论与原文相反，已在正文订正。

### 关于 `formatting="price"`

源码层面可以确认它做了什么（`unfold_list.py::items_for_result`）：

```python
if formatting == "price":
    row_classes.append("!text-end")        # 右对齐
    row_classes.append("tabular-nums")     # 等宽数字
```

这些 class 会加在 `<td>` 的 `class` 上。**能否真的看到右对齐取决于
`unfold/css/styles.css` 里有对应的工具类**（`!text-end`、`tabular-nums`），
本机无法用无头方式验证视觉效果，所以保留为待验证。

可以验证的部分（class 是否出现）可以这样查：

```bash
PYTHONUTF8=1 "$PY" -c "
import os, re
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from workshop.models import Project
from workshop.admin_layout import task_count_column
task_count_column.formatting = 'price'
try:
    c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
    h = c.get('/admin/workshop/project/').content.decode()
    m = re.search(r'<td[^>]*tabular-nums[^>]*>', h)
    print('td 带 tabular-nums:', bool(m))
    if m: print(' '.join(m.group(0).split())[:120])
finally:
    del task_count_column.formatting
"
```

## 下一讲

[第 10 讲：高级过滤器（一）——选择类](10-filters-choice.md)。
从 `DropdownFilter` 与 `FieldListFilter` 的形态差异出发，讲清"什么时候写类名、什么时候写元组"。