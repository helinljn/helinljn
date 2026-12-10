# 第 19 讲：仪表盘、组件与自定义页面

> 前置知识：`TemplateView`、`PermissionRequiredMixin`、Django 模板组件化。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`sites.index()` / `search()` / `_get_extra_urls()` + `templatetags.do_component`；【机制精读】`UnfoldSiteViewMixin`。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `DASHBOARD_CALLBACK` 注入的变量为什么不会自动显示？
2. `{% component %}` 标签的语法与实现？
3. 17 个内置组件分别干什么？
4. **怎么写自己的组件**（`register_component` / `BaseComponent` / `component_class=`）？
5. `SITE_VIEWS` 怎么注册自定义页面？URL 在哪个前缀下？
6. `UnfoldSiteViewMixin` 与 `UnfoldModelAdminViewMixin` 有什么区别？
7. 命令面板（`/admin/search/`）怎么工作？

**不在本讲**：可选依赖缺口清单（第 9 节给摘要，完整版见
[实验手册 01](../labs/01-optional-dependencies.md)）。

## 2. 仪表盘：`DASHBOARD_CALLBACK` 只负责"注入"

### 2.1 源码

```python
# unfold/sites.py
def index(self, request, extra_context=None):
    app_list = self.get_app_list(request)

    context = {
        **self.each_context(request),
        "title": self.index_title,
        "subtitle": None,
        "app_list": app_list,
        "index": True,
        **(extra_context or {}),
    }

    dashboard_callback = get_config(self.settings_name)["DASHBOARD_CALLBACK"]

    if isinstance(dashboard_callback, str):
        context = import_string(dashboard_callback)(request, context)     # ← 替换

    request.current_app = self.name

    return TemplateResponse(request, self.index_template or "admin/index.html", context)
```

本工程的回调：

```python
# workshop/dashboard.py
def dashboard_callback(request, context):
    today = timezone.localdate()
    context.update({
        "tutorial_stats": {"total": ..., "open": ..., "done": ..., "overdue": ...},
        "tutorial_kpis": [{"title": ..., "value": ..., "icon": ...}, ...],
        "tutorial_tracker": [{"color": ..., "tooltip": ...}, ...],
        "tutorial_chart": {"labels": [...], "datasets": [...]},
    })
    return context
```

### 2.2 默认模板不渲染你注入的变量

```django
{# unfold/templates/admin/index.html #}
{% extends 'admin/base.html' %}
{% block content %}
    {% include "unfold/helpers/dashboard_default.html" %}
{% endblock %}
```

```django
{# unfold/helpers/dashboard_default.html #}
<div class="flex flex-col lg:flex-row gap-6">
    <div class="flex flex-col gap-5 grow">
        {% include "unfold/helpers/app_list_default.html" with show_changelinks=True %}
    </div>
    {% include "unfold/helpers/history.html" %}
</div>
```

**只有 app_list 和最近操作历史**。你注入的 `tutorial_kpis` / `tutorial_chart`
在 context 里，但没有任何模板读它们。

### 2.3 解法：覆盖 `admin/index.html`

本工程 `templates/admin/index.html`：

```django
{% extends "admin/index.html" %}
{% load i18n unfold %}
{% comment %}...{% endcomment %}

{% block content %}
    <div class="flex flex-col gap-6">
        {% if tutorial_banner %}<div class="unfold-tutorial-banner">{{ tutorial_banner }}</div>{% endif %}

        {% if tutorial_kpis %}
            <div class="grid grid-cols-1 gap-4 md:grid-cols-3">
                {% for kpi in tutorial_kpis %}
                    {% component "unfold/components/card.html" with title=kpi.title icon=kpi.icon %}
                        <div class="text-2xl font-semibold text-important">{{ kpi.value }}</div>
                    {% endcomponent %}
                {% endfor %}
            </div>
        {% endif %}

        {% if tutorial_tracker %}
            {% component "unfold/components/card.html" with title="任务完成热力条" description="每个色块代表一个任务" %}
                {% component "unfold/components/tracker.html" with data=tutorial_tracker size="md" %}{% endcomponent %}
            {% endcomponent %}
        {% endif %}

        {{ block.super }}      {# ← 保留默认的 app_list + history #}
    </div>
{% endblock %}
```

**两个关键**：

1. `{% extends "admin/index.html" %}` 继承 Unfold 的版本（模板解析顺序决定，
   见第 02 讲）
2. `{{ block.super }}` 保留默认内容

### 2.4 作者踩过的坑：`{% extends %}` 必须是第一个标签

```django
{# 错误：注释在 extends 前面 #}
{% comment %}说明{% endcomment %}
{% extends "admin/index.html" %}
```

```text
TemplateSyntaxError: {% extends "admin/index.html" %} must be the first tag in 'admin/index.html'.
```

正确写法：`{% extends %}` 第一行，注释放它后面。

### 2.5 三层"注入 ≠ 渲染"

本工程实测四种页面：

```text
/admin/                             banner=1   ← index.html 调了 block.super（实际上是我们覆盖的）
/admin/workshop/project/1/change/   banner=1   ← change_form.html 调 block.super
/admin/report/                      banner=1   ← 自定义页 extends base_site
/admin/workshop/task/               banner=0   ← change_list.html 没调 block.super
```

`GLOBAL_CALLBACK` 在四个请求里**都**注入了 `tutorial_banner`，
但只有三个模板渲染它。这是本教程贯穿始终的主题。

## 3. `{% component %}` 标签

### 3.1 语法

```django
{% load unfold %}

{% component "unfold/components/card.html" with title="标题" %}
    内容
{% endcomponent %}

{% component "unfold/components/card.html" with title="标题" include_context %}
    内容
{% endcomponent %}
```

两个可选参数：

| 参数 | 作用 |
|---|---|
| `with k=v ...` | 传给组件的额外上下文 |
| `include_context` | 把当前完整上下文也合并进去 |

### 3.2 实现

```python
# unfold/templatetags/unfold.py
@register.tag("component")
def do_component(parser, token):
    bits = token.split_contents()

    if len(bits) < 2:
        raise TemplateSyntaxError(
            f"{bits[0]} tag takes at least one argument: the name of the template to be included."
        )

    options = {}
    remaining_bits = bits[2:]

    while remaining_bits:
        option = remaining_bits.pop(0)

        if option in options:
            raise TemplateSyntaxError(f"The {option} option was specified more than once.")

        if option == "with":
            value = token_kwargs(remaining_bits, parser, support_legacy=False)
            if not value:
                raise TemplateSyntaxError(f'"with" in {bits[0]} tag needs at least one keyword argument.')
        elif option == "include_context":
            value = True
        else:
            raise TemplateSyntaxError(f"Unknown argument for {bits[0]} tag: {option}.")

        options[option] = value

    include_context = options.get("include_context", False)
    nodelist = parser.parse(("endcomponent",))
    template_name = bits[1][1:-1]          # ← 去掉引号
    extra_context = options.get("with", {})
    parser.next_token()

    return RenderComponentNode(template_name, nodelist, extra_context, include_context)
```

三个要点：

1. **模板名必须是带引号的字符串**：`bits[1][1:-1]` 直接切片去引号。
   `"unfold/components/card.html"` → `unfold/components/card.html`。
2. **tag 名是 `component`，闭合标签是 `endcomponent`**。不能用 `{% end %}`。
3. **两个关键字参数的位置无关**，但 `with` 的值必须是 kwargs 形式。

`RenderComponentNode`：

```python
class RenderComponentNode(template.Node):
    def render(self, context):
        values = {k: v.resolve(context) for k, v in self.extra_context.items()}
        request = context.request if isinstance(context, RequestContext) else None

        if "component_class" in values:
            values = ComponentRegistry.create_instance(
                values["component_class"], request=request
            ).get_context_data(**values)

        context_copy = context.new()
        context_copy.update(context.flatten())
        context_copy.update(values)
        children = self.nodelist.render(context_copy)

        if children:
            values.update({"children": children})
        if self.include_context:
            values.update(context.flatten())

        return render_to_string(self.template_name, request=request, context=values)
```

- **子内容放进 `children`**，组件模板用 `{{ children }}` 取。
- `include_context` 时把整个 context 塞进去（可读性和性能都差，慎用）。
- `request` 只在 `RequestContext` 中取，普通 `Context` 下为 `None`；照抄旧版缺这行会 `NameError`。

## 4. 17 个内置组件

```text
unfold/components/
├── button.html         按钮（variant / size / icon / href / submit）
├── card.html           卡片容器（title / description / icon / label / action）
├── chart/
│   ├── bar.html        柱状图（Chart.js）
│   ├── cohort.html     留存矩阵
│   └── line.html       折线图
├── container.html      居中容器
├── flex.html           flex 布局
├── icon.html           Material Symbols 图标
├── layer.html          层级容器
├── link.html           链接（带图标 / variant）
├── navigation.html     垂直导航列表
├── progress.html       进度条
├── separator.html      分隔线
├── table.html          表格（headers / rows / title / height）
├── text.html           文本（带 variant 与大小）
├── title.html          标题（h1-h6 + 副标题）
└── tracker.html        热力条（一格格色块）
```

### 4.1 `card.html` 的参数

```django
<{% if href %}a href="{{ href }}"{% else %}div{% endif %}
   class="bg-white block flex flex-col grow overflow-hidden p-6 ..."
>
    {% if title %}
        <div class="border-b ...">
            {% if title_icon %}...{% endif %}
            <h2 class="font-semibold text-[15px] text-important">{{ title }}</h2>
            {% if description %}<p class="text-subtle">{{ description }}</p>{% endif %}
            {% if action %}<div class="ml-auto">{{ action }}</div>{% endif %}
        </div>
    {% endif %}

    <div class="grow relative{% if icon %} pl-8{% endif %}">
        {{ children }}
        {% if label %}
            {% component "unfold/helpers/label.html" with variant="primary" text=label %}
        {% endif %}
    </div>

    {% if icon %}
        <span class="material-symbols-outlined absolute -left-6 ...">{{ icon }}</span>
    {% endif %}
</{% if href %}a{% else %}div{% endif %}>
```

参数：`title` / `description` / `title_icon` / `title_class` / `icon` /
`label` / `action` / `href` / `class` / `size`（`md` 或默认） / `disable_border`。

### 4.2 `tracker.html` 的数据结构

```django
<nav class="flex flex-row gap-0.5 overflow-hidden rounded-default ...">
    {% for item in data %}
        <a {% if item.href %}href="{{ item.href }}"{% endif %}
           {% if item.tooltip %}title="{{ item.tooltip }}"{% endif %}
           class="px-px size-full {% if item.color %}{{ item.color }}{% else %}bg-base-300 ...{% endif %} ...">
        </a>
    {% endfor %}
</nav>
```

所以 `data` 是 `[{"color": "bg-green-500", "tooltip": "...", "href": "..."}, ...]`。
本工程：

```python
"tutorial_tracker": [
    {"color": "bg-green-500" if task.is_done else "bg-red-500", "tooltip": task.title}
    for task in Task.objects.order_by("id")[:30]
],
```

**注意 `color` 是 Tailwind 类名**，不是色值。所以你必须用 Unfold 的
`styles.css` 里已有的类（`bg-green-500` / `bg-red-500` / `bg-base-300` 等）。

### 4.3 `chart/*.html` 的数据结构

```django
{# chart/bar.html #}
<div class="relative w-full ...">
  <canvas class="chart"
          {% if options %}data-options="{{ options }}"{% endif %}
          data-type="bar"
          data-value="{{ data }}"
          ...></canvas>
</div>
```

`data` 是**字符串化的 JSON**（`data-value` 会被 Chart.js 解析）：

```python
"tutorial_chart": {
    "labels": ["未完成", "已完成"],
    "datasets": [{"data": [10, 5]}],
}
```

**注意**：本工程把 `tutorial_chart` 放进 context 了，但 `templates/admin/index.html`
里**没有**用它渲染 `chart` 组件。如果想看效果，加一段：

```django
{% component "unfold/components/card.html" with title="任务分布" %}
    {% component "unfold/components/chart/bar.html" with data=tutorial_chart %}{% endcomponent %}
{% endcomponent %}
```

但 `data` 需要是 JSON **字符串**，用 `json.dumps(...)` 处理；不要用 `json_script`，
它输出的是 `<script type="application/json">` 元素，不能直接作为 `data-value` 的字符串。
服务端属性已确认；Chart.js 的真正绘制仍需要浏览器。

### 4.4 自定义组件：`register_component` + `BaseComponent`

前面三节都是「往内置组件里塞数据」。但 `{% component %}` 默认**没有任何计算能力** ——
它本质是 `{% include %}` 的增强版：渲染模板 + 塞变量。

想在渲染前算点什么（把 queryset 聚合成图表数据、按权限裁剪列表），
就要用 `component_class=` 指向一个自定义组件。

#### 4.4.1 源码：整个 `components.py` 只有 47 行

```python
# unfold/components.py（全文）
class ComponentRegistry:
    _registry: dict[str, type] = {}

    @classmethod
    def register_class(cls, component_cls: type) -> None:
        if not issubclass(component_cls, BaseComponent):
            raise ValueError(
                f"Class '{component_cls.__name__}' must inherit from BaseComponent."
            )
        class_name = component_cls.__name__
        if class_name in cls._registry:
            raise ValueError(f"Class '{class_name}' is already registered.")
        cls._registry[class_name] = component_cls

    @classmethod
    def create_instance(cls, class_name: str, **kwargs) -> Any:
        component_cls = cls.get_class(class_name)
        if component_cls is None:
            raise ValueError(f"Class '{class_name}' is not registered.")
        return component_cls(**kwargs)


def register_component(cls: type) -> type:
    ComponentRegistry.register_class(cls)
    return cls


class BaseComponent:
    def __init__(self, request: HttpRequest):
        self.request = request

    def get_context_data(self, **kwargs):
        return kwargs
```

**只有三件事**：注册表、装饰器、基类。基类本身只做两件事 ——
存 `request`、把 `kwargs` 原样返回。

#### 4.4.2 调用链：`component_class` 在哪里被消费

`unfold/templatetags/unfold.py::RenderComponentNode.render`：

```python
def render(self, context):
    values = {name: var.resolve(context) for name, var in self.extra_context.items()}
    request = context.request if isinstance(context, RequestContext) else None

    if "component_class" in values:                      # ← 只有传了才走这条路
        values = ComponentRegistry.create_instance(
            values["component_class"], request=request
        ).get_context_data(**values)                     # ← 注意参数怎么分的

    context_copy = context.new()
    context_copy.update(context.flatten())
    context_copy.update(values)                          # ← 组件返回值成为 context
    children = self.nodelist.render(context_copy)
    ...
```

**两个必须记住的细节**：

| 细节 | 含义 |
|---|---|
| `create_instance(name, request=request)` | 构造函数只收到 `request`，签名必须是 `(self, request)` |
| `.get_context_data(**values)` | `with` 里的**其他**变量才传给 `get_context_data` |
| 返回值替换 `values` | 不是「合并到 kwargs」，你返回什么就是什么 |

第三条最容易踩：如果 `get_context_data` 忘了把 `kwargs` 带回去，
`with` 传的 `title` / `icon` 就**全丢了**，卡片会变成无标题。

#### 4.4.3 本工程的实现

`workshop/components.py`：

```python
@register_component
class TaskKpiComponent(BaseComponent):
    def get_context_data(self, **kwargs):
        total = Task.objects.count()
        done = Task.objects.filter(is_done=True).count()

        kwargs.update({                      # ← 必须基于 kwargs 更新，不能新建 dict
            "summary": f"{done} / {total} 已完成",
            "total": total,
            "done": done,
            "open": total - done,
            "percent": round(done * 100 / total, 1) if total else 0.0,
        })
        return kwargs
```

`templates/admin/index.html` 里这样用：

```django
{% component "unfold/components/card.html"
   with component_class="TaskKpiComponent"
        title="任务总览" icon="insights" %}
    <div class="text-2xl font-semibold text-important">{{ summary }}</div>
    <div class="text-sm text-subtle">完成率 {{ percent }}%</div>
{% endcomponent %}
```

实测渲染结果（本机，40 个任务、11 个已完成）：

```text
summary = "11 / 40 已完成"    percent = 27.5
```

#### 4.4.4 注册时机：为什么必须放 `apps.py::ready()`

模板里写的是**字符串** `"TaskKpiComponent"`，模板层无法 import Python 模块。
如果没人 import 过 `workshop.components`，`@register_component` 就没跑过，
于是渲染时抛：

```text
ValueError: Class 'TaskKpiComponent' is not registered.
```

**这个错误本工程实测踩过。** 正确做法是在 `apps.py` 里 import 一次：

```python
class WorkshopConfig(AppConfig):
    name = "workshop"

    def ready(self):
        from . import components  # noqa: F401  触发 @register_component
```

为什么是 `ready()` 而不是别处：

| 位置 | 问题 |
|---|---|
| 模板里 `{% load %}` | 只能加载 templatetag 模块，不能 import 任意模块 |
| `views.py` | 只在访问该视图时执行，admin 页面拿不到 |
| `admin.py` | 只保证 admin 加载，自定义页 / 测试可能没加载 |
| **`apps.py::ready()`** | `django.setup()` 阶段执行，**早于任何请求**，且只执行一次 ✅ |

> `ready()` 里**不要**访问数据库或模型（App registry 可能未就绪）。
> 单纯 import 一个「只定义类」的模块是安全的 —— 本模块顶层没有查询。

#### 4.4.5 组件 vs `DASHBOARD_CALLBACK`：怎么选

两者都能给模板提供计算后的变量，但**作用域不同**：

| | `DASHBOARD_CALLBACK` | `component_class` |
|---|---|---|
| 执行次数 | index 页 1 次 | 每个组件 1 次 |
| 作用域 | 整个 index context | 仅该组件内部 |
| 拿得到 `request` | ✅ | ✅ |
| 能用在非 index 页 | ❌ 只在 `index()` 调用 | ✅ 任何模板 |
| 适合 | 多个卡片共享同一批数据 | 一个卡片一个查询 |

本工程两种都用了：`tutorial_kpis` 走回调（3 个卡片共享一次 `Task.objects`），
`TaskKpiComponent` / `ProjectBreakdownComponent` 走组件（各自独立查询）。

`workshop/components.py::build_dashboard_summary` 是回调版等价实现，
测试 `test_components.py::CallbackVsComponentTests` 断言两者算出的数字**完全一致** ——
如果哪天不一致，说明有一处逻辑漂移了。

#### 4.4.6 组件能读 `request`：权限裁剪

`ProjectBreakdownComponent` 演示了组件相对 `{% include %}` 的核心优势：

```python
@register_component
class ProjectBreakdownComponent(BaseComponent):
    def get_context_data(self, **kwargs):
        queryset = Project.objects.annotate(
            task_total=Count("tasks", filter=Q(tasks__is_done=False))
        ).order_by("-task_total")

        # 非超管只显示前 3 个
        limit = None if self.request.user.is_superuser else 3
        kwargs.update({
            "projects": list(queryset[:limit] if limit else queryset),
            "limited": limit is not None,
        })
        return kwargs
```

实测：超管看到全部 5 个项目（`limited=False`），普通 staff 只看到 3 个（`limited=True`）。

#### 4.4.7 不要做的事

- **不要**在 `get_context_data` 里新建 dict 返回 —— `with` 传的变量会全丢
- **不要**在构造函数里写 `(self, request, **kwargs)` —— 装饰器只传 `request`
- **不要**在 `ready()` 里做查询 —— App registry 可能还没就绪
- **不要**用 `component_class` 去替代 `DASHBOARD_CALLBACK` 共享数据 —— 会重复查询

## 5. `SITE_VIEWS`：注册自定义后台页面

### 5.1 配置

```python
"SITE_VIEWS": [
    ("report/", "workshop_report", "workshop.site_views.ReportView"),
],
```

三元组：`(URL 路径, URL 名, 视图点分路径)`。

### 5.2 源码

```python
# unfold/sites.py
def get_urls(self):
    return (
        [path("search/", self.admin_view(self.search), name="search")]
        + self._get_extra_urls()
        + super().get_urls()
    )

def _get_extra_urls(self):
    extra_urls = []

    if hasattr(self, "extra_urls") and callable(self.extra_urls):
        extra_urls = self.extra_urls()

    site_views = self._get_config("SITE_VIEWS")

    if site_views is None:
        return extra_urls

    for url_conf in site_views:
        url, name, path_to_view = url_conf

        if not isinstance(path_to_view, str):
            continue

        view = import_string(path_to_view).as_view(admin_site=self)

        extra_urls.append(path(url, self.admin_view(view), name=name))

    return extra_urls
```

### 5.3 URL 在哪个前缀下

**关键**：`get_urls()` 是 `AdminSite` 的方法，`config/urls.py` 里是
`path("admin/", admin.site.urls)`。所以：

```text
http://127.0.0.1:8010/admin/report/       ← 正确
http://127.0.0.1:8010/admin/workshop/report/   ← 错误（会被 catch_all_view 处理）
```

本工程实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.urls import reverse, resolve
print(reverse('admin:workshop_report'))          # /admin/report/
print(resolve('/admin/report/').func)
"
```

**作者踩过的坑**：最初把配置写成 `("workshop/report/", ...)`，
结果 URL 变成 `/admin/workshop/report/`，与 `workshop` app 的 changelist
命名空间混在一起，且 `catch_all_view` 优先匹配不到。

### 5.4 `_get_config("SITE_VIEWS")` 不传 request

```python
site_views = self._get_config("SITE_VIEWS")     # ← 没有 request 参数
```

所以 **`SITE_VIEWS` 不能写成 lambda**（lambda 需要 request，会 TypeError）。
必须是静态列表。

## 6. `UnfoldSiteViewMixin`

```python
# unfold/views.py
class UnfoldSiteViewMixin(PermissionRequiredMixin, ContextMixin, View):
    admin_site: AdminSite | None = None

    def __init__(self, admin_site=None, **kwargs):
        self.admin_site = admin_site
        super().__init__(**kwargs)

    def get_context_data(self, **kwargs):
        if self.admin_site is None:
            raise UnfoldException("UnfoldSiteViewMixin was not provided with 'admin_site' argument")

        if not hasattr(self, "title"):
            raise UnfoldException("UnfoldSiteViewMixin was not provided with 'title' attribute")

        self.request.current_app = self.admin_site.name

        context = super().get_context_data(**kwargs)
        context.update(
            **self.admin_site.each_context(self.request),
            **{"title": self.title},
        )
        return context
```

三个约束：

| 必须提供 | 来源 | 缺失时 |
|---|---|---|
| `admin_site` | `as_view(admin_site=self)` | `UnfoldException` |
| `title` | 类属性 | `UnfoldException` |
| `permission_required` | `PermissionRequiredMixin` | Django 默认行为 |

本工程的视图：

```python
class ReportView(UnfoldSiteViewMixin, TemplateView):
    title = "统计报表"
    permission_required = ()
    template_name = "workshop/report.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["section"] = self.request.GET.get("section", "overview")
        ...
        return context
```

**`permission_required = ()`** 表示只要求登录（`PermissionRequiredMixin` 对空元组
的处理是"总是通过"，但仍要过 `admin_view` 的 staff 检查）。

### 6.1 `UnfoldModelAdminViewMixin`

```python
class UnfoldModelAdminViewMixin(PermissionRequiredMixin, ContextMixin, View):
    model_admin: "ModelAdmin | None" = None

    def __init__(self, model_admin=None, **kwargs):
        self.model_admin = model_admin
        super().__init__(**kwargs)

    def get_context_data(self, **kwargs):
        if self.model_admin is None:
            raise UnfoldException("... was not provided with 'model_admin' argument")
        if not hasattr(self, "title"):
            raise UnfoldException("... was not provided with 'title' attribute")

        self.request.current_app = self.model_admin.admin_site.name
        context = super().get_context_data(**kwargs)
        context.update(
            **self.model_admin.admin_site.each_context(self.request),
            **{"title": self.title, "model_admin": self.model_admin},
        )
        return context
```

差异：

| | `UnfoldSiteViewMixin` | `UnfoldModelAdminViewMixin` |
|---|---|---|
| 构造参数 | `admin_site` | `model_admin` |
| 注册方式 | `SITE_VIEWS` | `ModelAdmin.custom_urls` |
| URL 前缀 | `/admin/<path>/` | `/admin/<app>/<model>/<path>/` |
| 上下文额外给 | — | `model_admin` |

`UnfoldModelAdminViewMixin` 用在本工程的 `custom_urls` 场景（未演示）。

## 7. 命令面板：`/admin/search/`

### 7.1 源码

```python
def search(self, request, extra_context=None):
    start_time = time.time()
    CACHE_TIMEOUT = 5 * 60
    PER_PAGE = 100

    search_term = request.GET.get("s")
    app_list = super().get_app_list(request)

    if search_term in EMPTY_VALUES:
        return HttpResponse()

    search_term = search_term.lower()

    search_key_base = f"{request.user.pk}_{search_term}"
    cache_key = f"unfold_search_{hashlib.sha256(force_bytes(search_key_base)).hexdigest()}"
    cache_results = cache.get(cache_key)

    if cache_results:
        results = cache_results
    else:
        results = self._search_apps(app_list, search_term)

        if search_callback := self._get_config("COMMAND", request).get("search_callback"):
            results.extend(self._get_value(search_callback, request, search_term))

        search_models = self._get_value(
            self._get_config("COMMAND", request).get("search_models"), request
        )

        if search_models is True or isinstance(search_models, list | tuple):
            allowed_models = search_models if isinstance(search_models, list | tuple) else None
            results.extend(self._search_models(request, app_list, search_term, allowed_models))

        cache.set(cache_key, results, timeout=CACHE_TIMEOUT)

    execution_time = time.time() - start_time
    paginator = Paginator(results, PER_PAGE)

    show_history = self._get_value(
        self._get_config("COMMAND", request).get("show_history"), request
    )

    return TemplateResponse(
        request,
        template="unfold/helpers/command_results.html",
        context={
            "search_term": search_term,
            "page_obj": paginator,
            "results": paginator.page(request.GET.get("page", 1)),
            "page_counter": (int(request.GET.get("page", 1)) - 1) * PER_PAGE,
            "execution_time": execution_time,
            "command_show_history": show_history,
        },
        headers={"HX-Trigger": "search"},
    )
```

### 7.2 三段结果

1. **`_search_apps`**：按应用名 / 模型名模糊匹配（**总是执行**）
2. **`search_callback`**：自定义搜索（可选）
3. **`_search_models`**：按模型记录搜索（`search_models=True` 或列表）

### 7.3 缓存

- key = `unfold_search_{sha256(user_pk + search_term)}`
- TTL 5 分钟
- **按用户隔离**（`user.pk` 参与 hash）

### 7.4 `COMMAND` 的三个配置

```python
"COMMAND": {
    "search_models": True,        # 是否搜索模型记录
    "show_history": False,        # 是否显示历史
    "search_callback": None,      # 自定义回调路径
}
```

本工程开了 `search_models`，实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
r = c.get('/admin/search/?s=task')
print(r.status_code, 'command-results' in r.content.decode(), r['HX-Trigger'])
r2 = c.get('/admin/search/')
print('空搜索:', r2.status_code, len(r2.content))
"
```

实际输出：`200 True search` / `空搜索: 200 0`。

## 8. `GLOBAL_CALLBACK` 与模板覆盖的配合

本工程 `templates/admin/base_site.html`：

```django
{% extends "admin/base_site.html" %}
{% block content %}
    {% if tutorial_banner %}
        <div class="unfold-tutorial-banner mb-4">{{ tutorial_banner }}</div>
    {% endif %}
    {{ block.super }}
{% endblock %}
```

这个覆盖**只在子模板的 `content` 块调用 `block.super`（或不覆盖 content）时生效**。
本工程的实际链路是：

| 页面 | banner 来源 |
|---|---|
| `/admin/` | 项目 `templates/admin/index.html` 自己渲染；它 extends `admin/index.html`，不经过 `base_site` |
| changeform | `change_form_before_template`（`workshop/injections/form_before.html`），不是 `base_site` |
| `/admin/report/` | `workshop/templates/workshop/report.html` 自己渲染 |
| changelist | 不显示；`change_list.html` 覆盖 `content` 且没有 `block.super` |

所以 `base_site.html` 不是“全局横幅入口”。要在列表页显示横幅，用
`ModelAdmin.list_before_template`（第 16 讲）；要覆盖某个页面，先确认它的
`content` 是否调用 `block.super`。

## 9. 可选依赖缺口清单（摘要）

本工程**没有**安装任何可选依赖。完整清单见
[实验手册 01：可选依赖缺口清单](../labs/01-optional-dependencies.md)，
这里只给结论：

| 类别 | 数量 | 影响 |
|---|---:|---|
| 已装的 `contrib/` 子包 | 3 | `filters` / `forms` / `inlines` |
| 未装的 `contrib/` 子包 | 9 | constance / guardian / hijack / import_export / location_field / reversion / reversion_compare / simple_history / waffle |
| `unfold.layout` | 1 | 缺 `crispy_forms`，4 个布局类整体不可导入 |
| `overrides.py` 的 `djmoney` 分支 | 1 | 静默跳过 |
| 两个 extra | 2 | `jsonschema` / `pygments` |

**一句话**：这些能力本教程**未验证**，也不影响主链（admin / sites / forms /
widgets / decorators / mixins 全部正常，325 项测试全绿）。
想知道每个缺口「缺什么包、怎么装、影响哪些类」，读
[实验手册 01](../labs/01-optional-dependencies.md)。

## 10. 可重复实验

### 10.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_dashboard_views --noinput
# Ran 44 tests ... OK
```

其中回调、组件、自定义页、命令面板相关的：

```text
test_callback_signature
test_callback_injects_stats
test_callback_injects_kpis_for_card_component
test_index_view_calls_callback
test_index_renders_kpi_values
test_index_template_is_overridden_by_project
test_environment_callback_shape
test_environment_title_prefix
test_environment_badge_rendered
test_title_prefix_rendered
test_global_callback_reaches_context_everywhere
test_global_callback_rendered_where_template_allows
test_global_callback_returns_dict
test_logged_in_user_redirected_from_login_page
test_badge_and_permission_callbacks
test_card_component_renders
test_button_component_renders
test_icon_component_renders
test_tracker_component_renders
test_chart_component_renders_canvas
test_component_tag_requires_template_name
test_component_unknown_option_rejected
test_report_page_uses_components
test_component_registry
test_registering_non_component_raises
test_report_page_renders
test_report_page_uses_admin_layout
test_report_section_query
test_report_requires_login
test_report_requires_staff
test_view_mixin_requires_title
test_view_mixin_requires_admin_site
test_model_admin_view_mixin_requires_model_admin
test_site_views_registered_in_urlconf
test_search_endpoint_returns_empty_for_blank
test_search_endpoint_finds_models
test_search_sets_hx_trigger_header
test_search_models_flag_enabled
test_command_palette_present_in_admin
test_infinite_paginator_count_is_huge
test_infinite_paginator_uses_infinite_page
test_infinite_page_has_next
test_infinite_page_empty_list_has_no_next
test_paginator_template_name
```

### 10.2 学习者在隔离环境验证

**实验 A：验证四种页面的 banner**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Project, Task
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
p = Project.objects.first(); t = Task.objects.first()
for u in ['/admin/', f'/admin/workshop/task/', f'/admin/workshop/project/{p.pk}/change/', '/admin/report/']:
    h = c.get(u).content.decode()
    print(f'{u:44} banner={h.count(\"unfold-tutorial-banner\")}')
"
```

**实验 B：渲染组件**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template import Context, Template
tpl = Template('''{% load unfold %}
{% component \"unfold/components/card.html\" with title=\"测试\" icon=\"school\" %}
    <p>内容</p>
{% endcomponent %}''')
print(tpl.render(Context({}))[:400])
"
```

**实验 C：验证 SITE_VIEWS 的 URL 前缀**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.urls import resolve, Resolver404, reverse
print('reverse:', reverse('admin:workshop_report'))
for p in ('/admin/report/', '/admin/workshop/report/'):
    try:
        m = resolve(p); print(f'{p:28} -> {m.func.__name__ if hasattr(m.func,\"__name__\") else m.func}')
    except Resolver404:
        print(f'{p:28} -> 404')
"
```

**实验 D：验证搜索缓存**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.core.cache import cache
from django.test import Client
from django.contrib.auth import get_user_model
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
c.get('/admin/search/?s=task')
keys = [k for k in cache._cache if 'unfold_search' in str(k)] if hasattr(cache, '_cache') else []
print('缓存键:', keys)
"
```

### 10.3 不要做的事

- 不要指望 `DASHBOARD_CALLBACK` 自动渲染。
- 不要把 `{% extends %}` 放在第一个标签之外。
- 不要在 `SITE_VIEWS` 里用 lambda。
- 不要忘记 `permission_required`。
- 不要用 `bg-green-500` 之外的类名（`tracker` 的 `color` 必须是已有 Tailwind 类）。

## 11. 常见误区

| 误区 | 事实 |
|---|---|
| "`DASHBOARD_CALLBACK` 会自动显示" | 只注入 context，要覆盖 `admin/index.html` 才渲染 |
| "`{% component %}` 的模板名不用引号" | 必须带引号，内部 `bits[1][1:-1]` 切片 |
| "`SITE_VIEWS` 的 URL 在 `/admin/<app>/` 下" | 在 `/admin/` 根下 |
| "`SITE_VIEWS` 可以是 lambda" | `_get_config` 不传 request，会 TypeError |
| "`UnfoldSiteViewMixin` 不需要 `title`" | 缺了抛 `UnfoldException` |
| "命令面板结果不缓存" | 5 分钟缓存，按用户隔离 |

## 12. 熟练使用清单

- [ ] 能解释"注入 ≠ 渲染"并在本工程找到 3 个例子
- [ ] 能默写 `{% component %}` 的语法
- [ ] 能说出 17 个组件里至少 8 个的用途
- [ ] 能写出一个 `SITE_VIEWS` 页面（配置 + 视图 + 模板）
- [ ] 能说出两个 mixin 的差异
- [ ] 知道命令面板的三段结果与缓存策略
- [ ] 能列出至少 6 个未安装的可选依赖

## 13. 自测与独立任务

**自测**

1. 为什么 `SITE_VIEWS` 的 URL 不在 `/admin/<app>/` 下？
2. `{% component %}` 的 `include_context` 什么时候该用？用了有什么代价？
3. `UnfoldSiteViewMixin.get_context_data` 里 `self.request.current_app = ...` 这行
   解决了什么问题？

**独立任务**

做两个自定义页面：

1. 用 `SITE_VIEWS` 注册 `/admin/stats/`，展示"每个优先级的任务数"，用 `progress` 组件
2. 用 `ModelAdmin.custom_urls` 注册 `/admin/workshop/task/export-json/`，
   返回 JSON（用 `UnfoldModelAdminViewMixin`）

要求：

1. 两个页面都要继承正确的 mixin；
2. 写测试验证 URL 可 `reverse` 且登录后 200；
3. 验证匿名访问 302；
4. 给第 1 个页面写一个 `TABS` 项。

**待验证 / 已补测**

- [x] `chart/bar.html` 的服务端渲染（`json.dumps` 字符串化即可）—— **已验证**
- [x] `tracker` 在大量数据下的布局 —— **已验证（服务端）**
- [x] `table` 组件的 `height` 滚动 —— **已验证（服务端）**
- [ ] 9 个未安装的 `contrib` 包 —— **本机缺依赖，无法验证**
- [ ] `unfold.layout` —— **缺 `crispy_forms`，无法验证**

### ① `chart` 组件：`data` 必须是 JSON **字符串**

`chart/bar.html` 里是 `data-value="{{ data }}"`，`{{ }}` 会把 dict 渲染成
Python repr（单引号），Chart.js 解析不了。必须传 JSON 字符串：

```bash
PYTHONUTF8=1 "$PY" -c "
import os, json
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template import Context, Template
data = json.dumps({'labels':['未完成','已完成'],'datasets':[{'data':[10,5]}]})
tpl = Template('{% load unfold %}{% component \"unfold/components/chart/bar.html\" with data=p %}{% endcomponent %}')
print(tpl.render(Context({'p': data}))[:200])
"
```

实际输出：

```html
<div class="relative w-full">
  <canvas class="chart"  data-type="bar" data-value="{&quot;labels&quot;: [&quot;未完成&quot;]...
```

**注意 `&quot;`**：模板自动转义了双引号。这是**正确**的——浏览器解析属性时
会把 `&quot;` 还原成 `"`，Chart.js 拿到的是合法 JSON。如果你手动
`mark_safe` 绕过转义，反而可能破坏 HTML 属性。

### ② `tracker` 的布局

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template import Context, Template
rows = [{'color':'bg-green-500','tooltip':f't{i}'} for i in range(200)]
tpl = Template('{% load unfold %}{% component \"unfold/components/tracker.html\" with data=rows size=\"md\" %}{% endcomponent %}')
h = tpl.render(Context({'rows': rows}))
print('色块数:', h.count('bg-green-500'), '| h-6(md):', 'h-6' in h, '| overflow-hidden:', 'overflow-hidden' in h)
"
```

```text
色块数: 200 | h-6(md): True | overflow-hidden: True
```

200 个色块全部渲染，容器是 `flex flex-row gap-0.5 overflow-hidden`，
配合 `px-px size-full`——**超量时会被压窄而不是换行**。
所以 "大量数据" 的正确用法是**先做聚合**（本工程取 30 条），
不要把上千条直接塞进去，否则每格宽度会趋近于 0。

### ③ `table` 组件的 `height`

```text
max-height 出现: True
sticky 表头: True
```

`height` 参数会同时产生：

- `<div style="max-height: 200px;" class="overflow-x-auto scrollbar-default">`
- 表头 `<thead class="... sticky top-0 z-50">`

即**固定高度 + 滚动 + 吸顶表头**。视觉滚动效果需浏览器确认，
但结构已由服务端渲染确认。

### ④ 9 个未安装的 `contrib` 包与 `unfold.layout`

保持不变，理由见第 9.12 节的自查命令。要覆盖它们需要另建一个装了
全部可选依赖的环境，超出本教程范围。

## 课程结束

19 讲到此结束。回头看第 00 讲那张地图，你现在应该能：

- 说出每个模块的职责
- 在 `site-packages/unfold/` 里快速定位一个行为
- 用本工程的 325 项测试验证你的理解
- 判断一个新需求"零配置能做"还是"必须写代码"

**继续深入的方向**：

1. **读官方文档**：https://unfoldadmin.com/docs/
   （本教程是"源码级"，文档是"参考手册"，两者互补）
2. **看 demo 项目**：https://github.com/unfoldadmin/formula
   （覆盖了全部特性，包括本教程未验证的 `contrib` 集成）
3. **自己扩展**：写一个 Section、一个 Dataset、一个自定义页面，
   然后给它们加测试

## 回到开头

[第 00 讲：架构地图](00-architecture-map.md) | [README](../../README.md)