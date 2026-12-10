# 第 17 讲：Sections——列表行内展开

> 前置知识：`render_to_string`、Django 模板上下文。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`sections.py` 全文 94 行 + `render_section` 标签 + `change_list_results.html`；【机制精读】`TableSection` 的字段解析。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `list_sections` 是什么？为什么必须是元组？
2. 三种 Section 基类各适合什么场景？
3. 点击行首的展开按钮，实际发生了什么？
4. `TableSection.fields` 里写字段名和写方法名有什么区别？
5. `list_sections_classes` 控制什么？

**不在本讲**：datasets（第 18 讲）、inline（第 15 讲）。

## 2. 效果：changelist 每一行都能"展开"

```text
┌──────┬──────────┬────────┬────────┐
│  ▸   │ PROJ-001 │ ...    │ ...    │   ← 行首有个展开箭头
├──────┴──────────┴────────┴────────┤
│ （点击后展开这一行）                │
│ ┌────────────────────────────┐    │
│ │ 此项目下的任务（TableSection）│    │
│ └────────────────────────────┘    │
│ ┌────────────────────────────┐    │
│ │ 项目任务统计（TemplateSection）│    │
│ └────────────────────────────┘    │
└────────────────────────────────────┘
```

## 3. 最小可用配置

```python
class ProjectAdmin(ModelAdmin):
    list_sections = (ProjectSummarySection, ProjectTemplateSection)
    list_sections_classes = "grid-cols-1 lg:grid-cols-2"
```

**三个要点**：

1. `list_sections` 是**元组**（或列表），元素是 Section **类**（不是实例）。
2. `list_sections` **不是** `ModelAdmin` 的类属性（第 08 讲讲过的鸭子类型）。
3. `list_sections_classes` 是给外层容器的 Tailwind 网格类。

本工程用 `@property` 延迟导入：

```python
@property
def list_sections(self):
    from .sections import ProjectSummarySection, ProjectTemplateSection
    return (ProjectSummarySection, ProjectTemplateSection)
```

## 4. 三种 Section 基类

```python
# unfold/sections.py
class BaseSection:
    def __init__(self, request, instance):
        self.request = request
        self.instance = instance

    def render(self) -> str:
        raise NotImplementedError("Section subclasses must implement the render method.")
```

### 4.1 `TableSection`：最省事

```python
class TableSection(BaseSection):
    fields = []
    related_name = None
    verbose_name = None
    height = None

    def render(self):
        if self.related_name is None:
            raise ValueError("TableSection must have a related_name")

        results = getattr(self.instance, self.related_name)
        headers = []
        rows = []

        for field_name in self.fields:
            if hasattr(self, field_name):
                if hasattr(getattr(self, field_name), "short_description"):
                    headers.append(getattr(self, field_name).short_description)
                else:
                    headers.append(field_name)
            else:
                headers.append(label_for_field(field_name, results.model))

        for result in results.all():
            row = []
            for field_name in self.fields:
                if hasattr(self, field_name):
                    row.append(getattr(self, field_name)(result))
                else:
                    field, attr, value = lookup_field(field_name, result)
                    row.append(display_for_field(value, field, "-"))
            rows.append(row)

        context = {
            "request": self.request,
            "table": {"headers": headers, "rows": rows},
        }

        if hasattr(self, "verbose_name") and self.verbose_name:
            context["title"] = self.verbose_name
        if hasattr(self, "height") and self.height:
            context["height"] = self.height

        return render_to_string("unfold/components/table.html", context=context)
```

**`fields` 的两种元素**：

| 写法 | 行为 |
|---|---|
| 模型字段名（如 `"title"`） | `lookup_field` + `display_for_field`，自动处理 choices / 日期 |
| **Section 上的方法名**（如 `"is_done"`） | `getattr(self, field_name)(result)`，你自己决定返回值 |

本工程：

```python
class ProjectSummarySection(TableSection):
    related_name = "tasks"
    verbose_name = "此项目下的任务"
    height = None
    fields = ["title", "priority", "is_done", "due_date"]

    def is_done(self, obj: Task) -> str:
        """同名方法优先于同名字段：TableSection 用 hasattr 判断。"""
        return "✅" if obj.is_done else "—"
```

注意 `is_done` 既是 Task 的字段名，又是这个 Section 的方法名。
`hasattr(self, "is_done")` 为真 → 走方法分支 → 渲染成 ✅/— 而不是 "True/False"。

**这是个很有用的技巧**：想换个渲染方式，就加个同名方法。

### 4.2 `TemplateSection`：完全自定义

```python
class TemplateSection(BaseSection):
    template_name = None

    def get_context_data(self, request, instance):
        return {}

    def render(self):
        if self.template_name is None:
            raise ValueError("TemplateSection must have a template_name")

        return render_to_string(
            self.template_name,
            context={
                **self.get_context_data(self.request, self.instance),
                "request": self.request,
                "instance": self.instance,
            },
        )
```

本工程：

```python
class ProjectTemplateSection(TemplateSection):
    template_name = "workshop/sections/project_stats.html"

    def get_context_data(self, request, instance):
        return {
            "total": instance.tasks.count(),
            "done": instance.tasks.filter(is_done=True).count(),
            "pending": instance.tasks.filter(is_done=False).count(),
        }
```

**注意上下文里自动带了 `request` 和 `instance`**，即使你的 `get_context_data`
返回到 `{}`。

### 4.3 `BaseSection`：自己拼 HTML

```python
class TaskCommentSection(BaseSection):
    def render(self):
        comments = (
            Comment.objects.filter(task=self.instance)
            .select_related("author")
            .order_by("-id")[:5]
        )
        return mark_safe(
            render_to_string(
                "workshop/sections/task_comments.html",
                {
                    "task": self.instance,
                    "comments": comments,
                    "total": Comment.objects.filter(task=self.instance).count(),
                },
                request=self.request,
            )
        )
```

**必须 `mark_safe`**：`render()` 的返回值会被直接输出，不 package 成 SafeString
的话会被转义（显示成 HTML 源码）。

实际上 `TemplateSection.render` 也没 `mark_safe`，但 `render_to_string` 返回的
是 `SafeString`（因为模板引擎默认 `autoescape=True` 但输出的是安全字符串）。
**`TableSection` 也是**。只有你自己手动拼字符串时才需要 `mark_safe`。

## 5. 渲染链路

### 5.1 模板里的位置

```django
{# unfold/templates/admin/change_list_results.html #}
<tbody class="relative" x-data="{rowOpen: false}">
    <tr class="data-row relative">
        ...
        {% if cl.model_admin.list_sections|length > 0 %}
            <td ... x-on:click="rowOpen = !rowOpen">
                <span ... x-bind:class="{'rotate-0': rowOpen}">expand_more</span>
            </td>
        {% endif %}

        {% for item in result %}{{ item }}{% endfor %}

        {% include 'unfold/helpers/actions_row.html' with ... %}
    </tr>

    {% if cl.model_admin.list_sections|length > 0 %}
        <tr class="mb-3 relative z-30" x-show="rowOpen">
            <td colspan="100" ...>
                <div class="grid gap-3 {{ cl.model_admin.list_sections_classes }}">
                    {% for section in cl.model_admin.list_sections %}
                        {% render_section cl.model_admin.list_sections|index:forloop.counter0 result.instance %}
                    {% endfor %}
                </div>
            </td>
        </tr>
    {% endif %}
</tbody>
```

关键点：

1. **展开按钮是 `<td>`**，占一列。所以表头（`change_list_headers.html`）也要多一列：

   ```django
   {% if cl.model_admin.list_sections|length > 0 %}
       <th></th>
   {% endif %}
   ```

2. **展开的内容是第二个 `<tr>`**，用 `x-show="rowOpen"` 控制。`colspan="100"` 跨所有列。
3. **`x-data="{rowOpen: false}"` 在 `<tbody>` 上**，所以每一行的状态独立
   （因为每个 `<tbody>` 是一行？不——实际上 Unfold 是**每个对象一个 `<tbody>`**，
   这很关键，它让 `rowOpen` 天然按行隔离）。

### 5.2 `render_section` 标签

```python
@register.simple_tag(name="render_section", takes_context=True)
def render_section(context, section_class, instance):
    if isinstance(section_class, str):
        section_class = import_string(section_class)

    return section_class(context.request, instance).render()
```

两个要点：

1. **支持点分路径字符串**：`list_sections = ("workshop.sections.ProjectSummarySection",)`
   也行。
2. **每次渲染都新建实例**：`section_class(context.request, instance)`，
   所以 Section 上不要放有状态的东西（每次都是新的）。

### 5.3 `index` 过滤器

```django
{% render_section cl.model_admin.list_sections|index:forloop.counter0 result.instance %}
```

Django 模板的 `for` 循环变量不能直接下标访问元组，所以要用 Unfold 提供的
`index` 过滤器：

```python
@register.filter
def index(indexable, i):
    return indexable[i]
```

**为什么不用 `{% for section in cl.model_admin.list_sections %}` 直接遍历**：
因为外层还有个 `{% for result in cl.result_list %}`，需要把"当前对象的 instance"
传给 section。用 `index` 过滤器能把位置对应上。

（其实 `{% for section in ... %}` 也能写，只是模板作者选了 `index` 的写法。）

## 6. `list_sections_classes`

```python
list_sections_classes = "grid-cols-1 lg:grid-cols-2"
```

渲染成：

```html
<div class="grid gap-3 grid-cols-1 lg:grid-cols-2">
```

**`grid gap-3` 是写死的**，你只能追加列定义。想改成 `flex` 做不到——
只能覆盖模板。

## 7. 性能考虑

每个 Section 都会对**每一行**执行一次 `render()`。10 行 × 2 个 Section = 20 次渲染。

`TableSection` 的 `results.all()` 是**在 render 里**执行的（惰性求值），
所以：

```python
class ProjectSummarySection(TableSection):
    related_name = "tasks"
    fields = ["title", "priority", "is_done", "due_date"]
```

每行 `TableSection` 会执行 `project.tasks.all()` 一次（1 条查询）；
`ProjectTemplateSection` 还会执行 3 次 `COUNT`（总数/已完成/未完成）。
**这会造成 N+1，而且每行不止 1 条。**

本工程的 `ProjectAdmin.get_queryset()` 只 `annotate(task_count=...)`，
没有 `prefetch_related("tasks")`。所以 6 个项目时实测约 **37 条总查询**，
其中 `workshop_task` 相关 26 条；粗算为 **4N + 2**（N 为项目数）。

**优化建议**（讲义里给，工程里没做，因为要保留 N+1 让学生自己发现）：

```python
def get_queryset(self, request):
    return (
        super().get_queryset(request)
        .annotate(task_count=Count("tasks"))
        .prefetch_related("tasks")
    )
```

但注意：`prefetch_related` 只会让 `TableSection` 的 `results.all()` 走缓存，
不再发查询；`TemplateSection` 里的 `.filter(...).count()` 仍会各发一条查询。
所以它不能把 4N 降到 0。

## 8. 可重复实验

### 8.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_sections_datasets --noinput
# Ran 25 tests ... OK
```

Section 相关的 12 条：

```text
test_base_render_is_abstract
test_table_section_requires_related_name
test_template_section_requires_template_name
test_template_section_injects_request_and_instance
test_section_classes_are_used_by_modeladmin
test_table_section_renders_headers_and_rows
test_template_section_renders
test_base_section_custom_render
test_changelist_has_expand_button
test_changelist_has_section_content
test_task_changelist_section
test_render_section_tag_accepts_dotted_path
```

### 8.2 学习者在隔离环境验证

**实验 A：直接调用 render**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import RequestFactory
from django.contrib.auth import get_user_model
from workshop.models import Project
from workshop.sections import ProjectSummarySection, ProjectTemplateSection

u = get_user_model().objects.get(username='admin')
r = RequestFactory().get('/admin/workshop/project/'); r.user = u
p = Project.objects.first()

print('--- TableSection ---')
print(ProjectSummarySection(r, p).render()[:300])
print('--- TemplateSection ---')
print(ProjectTemplateSection(r, p).render()[:300])
"
```

**实验 B：统计 N+1**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.contrib.auth import get_user_model
c = Client()
u = get_user_model().objects.filter(is_superuser=True).first()
c.force_login(u)
with CaptureQueriesContext(connection) as ctx:
    c.get('/admin/workshop/project/')
sqls = [q['sql'] for q in ctx.captured_queries]
task_queries = [s for s in sqls if 'workshop_task' in s and 'WHERE' in s]
print('总查询:', len(sqls), ' 任务相关:', len(task_queries))
"
```

预期：总查询约 **4N + 2**；6 个项目时任务相关约 26 条，而不是 6 条。

**实验 C：验证 `index` 过滤器**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.templatetags.unfold import index
print(index(('a','b','c'), 1), index(['x'], 0))
"
```

**实验 D：验证 `TableSection` 的方法优先**

把 `ProjectSummarySection.is_done` 删掉，观察 `is_done` 列变成 `True`/`False`。

### 8.3 不要做的事

- 不要把 Section 类**实例**放进 `list_sections`（必须放类）。
- 不要在 Section 上保存状态（每次 `render_section` 都新建实例）。
- 不要在 `TableSection.fields` 里写关联字段路径（`"project__name"` 走 `lookup_field`
  可能退化为普通字符串显示，要用 Section 方法）。
- 不要指望 `list_sections_classes` 能改变 `grid gap-3`。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "`list_sections` 放实例" | 必须放类（或点分路径字符串） |
| "`TableSection` 会自动优化查询" | `results.all()` 每行执行一次，N+1 |
| "`fields` 只能写字段名" | 也能写 Section 上的方法名，方法优先 |
| "Section 可以保存状态" | 每次渲染新建实例 |
| "`list_sections_classes` 能改布局" | 只能追加，`grid gap-3` 写死 |
| "`render()` 返回值要手写 `mark_safe`" | `render_to_string` 返回的就是 `SafeString` |

## 10. 熟练使用清单

- [ ] 能写出三种 Section 的最小实现
- [ ] 能解释为什么 `list_sections` 不在 `ModelAdmin` 类上
- [ ] 能说出 `TableSection.fields` 的两种元素
- [ ] 能识别 Section 造成的 N+1
- [ ] 知道 `render_section` 接受两种形式（类 / 点分路径）
- [ ] 知道展开内容是"第二个 `<tr>` + `x-show`"

## 11. 自测与独立任务

**自测**

1. 为什么 `<tbody>` 是"每个对象一个"？如果所有对象共用一个 `<tbody>` 会怎样？
2. `TableSection` 里 `hasattr(self, field_name)` 判断的是**什么对象**？
   为什么能识别出用户定义的方法？
3. 如果 Section 的 `render()` 抛异常，整个 changelist 会怎样？

**独立任务**

给 `Task` 的 changelist 加第二个 Section：

- 用 `TableSection` 展示"该任务最近 3 条评论"（`related_name="comments"`，`fields=["author", "body"]`）
- 用 `TemplateSection` 展示"预估工时 vs 已完成评论数"的对比

要求：

1. 写测试验证两个 Section 都渲染进 HTML；
2. 用 `CaptureQueriesContext` 统计查询数，并说明 N+1 在哪；
3. 给 `TaskAdmin.get_queryset` 加 `prefetch_related("comments")` 后重新统计，对比数字。

**待验证 / 已补测**

- [ ] `height` 参数的可滚动效果 —— **需要浏览器**
- [x] `list_sections` 传点分路径字符串 —— **已验证**
- [x] Section 异常时的行为 —— **已验证：整个 changelist 500，不降级**

### ① 点分路径字符串

`render_section` 第一行就有 `import_string` 分支：

```python
if isinstance(section_class, str):
    section_class: type[BaseSection] = import_string(section_class)
```

实测（用模板标签渲染）：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template import Template, RequestContext
from django.test import RequestFactory
from workshop.models import Project

r = RequestFactory().get('/admin/workshop/project/')
tpl = Template('{% load unfold %}{% render_section sec instance %}')
html = tpl.render(RequestContext(r, {
    'sec': 'workshop.sections.ProjectSummarySection',
    'instance': Project.objects.first(),
}))
print('点分路径渲染成功:', '此项目下的任务' in html)
"
# 点分路径渲染成功: True
```

所以 `list_sections` 里写 `("workshop.sections.ProjectSummarySection",)` 也可以，
不必 import 类本身。这对"想避免循环导入"的场景有用。

**注意**：`render_section` 的 context 必须是 `RequestContext`（它有 `.request` 属性），
传普通 `dict` 会抛 `AttributeError: 'dict' object has no attribute 'request'`。

### ② Section 抛异常时

`render_section` 里**没有 try/except**：

```python
return section_class(context.request, instance).render()
```

所以任何 Section 里的异常都会冒到 `TemplateResponse` 渲染阶段，
**整个 changelist 变成 500**，不会"跳过这个 Section 继续渲染"。

这意味着：Section 里做的查询要特别小心（空值、缺失关联、权限）。
**建议**：Section 的 `render()` 内部自己 try/except 并返回提示文案，
不要依赖框架兜底。

## 下一讲

[第 18 讲：Datasets——changeform 内嵌的可筛选列表](18-datasets.md)。
从 `BaseDataset` 的 `cl` 属性出发，解释它为什么要自己造一个 `ChangeList`。