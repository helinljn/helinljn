# 第 07 讲：TABS 与字段集页签——两种完全不同的"页签"

> 前置知识：Django `fieldsets`、Alpine.js 的 `x-show`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`get_tabs_list` / `_get_tabs_list` / `tab_list` 标签 / `fieldsets_tabs.html`；【机制精读】`tabs()` 过滤器的分组逻辑。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. Unfold 里的"页签"有几种？它们是什么关系？
2. `UNFOLD["TABS"]` 的 `models` 与 `page` 两种形态分别怎么匹配？
3. 字段集页签只需要一个 `"classes": ["tab"]`，为什么？
4. 页签上的错误计数（红点）是怎么算的？
5. 两种页签可以同时存在于一个页面吗？

**不在本讲**：`SIDEBAR`（第 06 讲）、conditional_fields（第 16 讲）。

## 2. 两类页签，别混为一谈

| | 模型级页签（`UNFOLD["TABS"]`） | 字段集页签（`fieldsets` 的 `tab` class） |
|---|---|---|
| 位置 | changelist / 自定义页的**顶部** | changeform 的**表单区域**内 |
| 内容 | 指向别的 URL 的链接 | 同一表单里的字段分组 |
| 是否跳转 | **会跳转**（普通 `<a href>`） | **不跳转**（`x-show` 切换） |
| 配置位置 | `settings.py` 的 `UNFOLD` | `ModelAdmin.fieldsets` |
| 模板 | `unfold/helpers/tab_list.html` | `unfold/helpers/fieldsets_tabs.html` |
| 状态保存 | 无（靠 URL） | 有（`getCurrentTab()` + location hash） |

本工程两种都用了：

- `Task` 的 changelist 有四组模型级页签（全部 / 已完成 / 未完成 / 项目）
- `Project` 的 changeform 有三组字段集页签（基本信息 / 预算与进度 / 内部备注）

## 3. 模型级页签：`UNFOLD["TABS"]` 的两种形态

```python
"TABS": [
    {
        "models": ["workshop.task"],          # 形态一：按模型匹配
        "items": [...],
    },
    {
        "page": "report",                     # 形态二：按自定义页匹配
        "items": [...],
    },
]
```

### 3.1 匹配函数 `_get_tabs_list`

```python
# unfold/templatetags/unfold.py
def _get_tabs_list(context, page, opts=None):
    tabs_list = []
    page_id = None

    if page not in ["changeform", "changelist"]:
        page_id = page                       # ← 自定义页：page 本身就是标识

    for tab in context.get("tab_list") or []:
        if page_id:
            if tab.get("page") == page_id:
                tabs_list = tab["items"]
                break
            continue

        if "models" not in tab:
            continue

        for tab_model in tab["models"]:
            if isinstance(tab_model, str):
                if str(opts) == tab_model and page == "changelist":
                    tabs_list = tab["items"]
                    break
            elif isinstance(tab_model, dict) and str(opts) == tab_model["name"]:
                is_detail = tab_model.get("detail", False)

                if (page == "changeform" and is_detail) or (
                    page == "changelist" and not is_detail
                ):
                    tabs_list = tab["items"]
                    break
    return tabs_list
```

四种匹配方式（按复杂程度）：

| 写法 | 匹配对象 | 适用页面 |
|---|---|---|
| `"models": ["workshop.task"]` | `str(opts)` 即 `"workshop.task"` | **只有 changelist** |
| `"models": [{"name": "workshop.task"}]` | 同上，`detail` 默认 `False` | 只有 changelist |
| `"models": [{"name": "workshop.task", "detail": True}]` | 同上 | **只有 changeform** |
| `"page": "report"` | 调用 `{% tab_list "report" %}` 时传入的字符串 | 自定义页 |

**注意第一条的 `and page == "changelist"`**：`str` 形态**永远不会**在 changeform 上出现。
要在 changeform 上挂页签，必须用 dict 形态并设 `detail: True`。

`"page"` 形态还要求页面模板**真的调用** `{% tab_list "report" %}`。
本工程的 `templates/workshop/report.html` 目前没有这个标签，所以
`UNFOLD["TABS"]` 里的 `page: "report"` 组虽然配置了，页面上不会出现；
要启用，在报表模板顶部加：

```django
{% tab_list "report" %}
```

### 3.2 渲染标签 `{% tab_list %}`

```python
@register.simple_tag(name="tab_list", takes_context=True)
def tab_list(context, page, opts=None):
    tabs_list = _get_tabs_list(context, page, opts)
    ...
    data = {
        "is_popup": context.get("is_popup"),
        "tabs_list": tabs_list,
        "inlines_list": ...,
        "datasets_list": ...,
        "error_count": ...,
    }
    return render_to_string("unfold/helpers/tab_list.html", request=context["request"], context=data)
```

模板：

```django
{# unfold/helpers/tab_list.html #}
{% if tabs_list or inlines_list or datasets_list %}
    <div id="tabs-wrapper" class="flex items-start flex-col mb-4 md:flex-row md:items-center">
        {% include "unfold/helpers/tab_items.html" %}
    </div>
{% endif %}
```

**关键**：`tab_list.html` 里除了 `tabs_list`（模型级页签），还有 `inlines_list` 和
`datasets_list`。但 `tab_list` 标签只在以下条件同时满足时才收集 inline/dataset：

- 当前是 `changeform`；
- 该模型**没有**匹配到 detail 级 `UNFOLD["TABS"]`（`tabs_list` 为空）；
- inline/dataset 自己 `tab = True`。

所以“`tab=True` 的 inline 一定进页签条”是错的：一旦给该模型配了 detail TABS，
inline 页签就不会出现。第 15、18 讲会展开。

### 3.3 页签项的结构

```python
"items": [
    {
        "title": _("全部任务"),
        "link": lambda request: reverse_lazy("admin:workshop_task_changelist"),
    },
    {
        "title": _("已完成"),
        "link": lambda request: reverse_lazy("admin:workshop_task_changelist")
                + "?is_done__exact=1",
    },
    ...
]
```

`link` 用 lambda 而不是 `reverse_lazy(...) + "?..."` 的原因见第 03 讲：
`reverse_lazy` 是惰性代理，`+` 会立刻触发反查，而 `settings.py` 在 apps 就绪前导入。

### 3.4 `link` 是 callable 时，结果放 `link_callback`

```python
if isinstance(item["link"], Callable):
    item["link_callback"] = lazy(item["link"])(request)
```

所以 `get_tabs_list` 返回的 item 里：`link` 仍是**函数**，`link_callback` 才是求值结果。
本工程测试：

```python
def test_tab_links_are_resolved_for_changelist(self):
    items = self._tabs()[0]["items"]
    for item in items:
        self.assertTrue(callable(item["link"]))
        self.assertIn("/admin/", str(item["link_callback"]))
```

模板渲染时用的是 `item.link_callback`：

```django
{# unfold/helpers/tab_items.html 片段 #}
<a href="{% if item.link_callback %}{{ item.link_callback }}{% else %}{{ item.link }}{% endif %}">
```

### 3.5 高亮判定

```python
if "active" not in item:
    item["active"] = self._get_is_active(
        request, item.get("link_callback") or item["link"], True     # ← is_tab=True
    )
else:
    item["active"] = self._get_value(item["active"], request)
```

`is_tab=True` 时 `_get_is_active` 会**额外比较查询参数**：

```python
if is_tab and not all(request_params.get(k) == v for k, v in query_params.items()):
    return False
```

所以 `?is_done__exact=1` 与 `?is_done__exact=0` 能区分开。实测（本机）：

```text
GET /admin/workshop/task/
   全部任务  active=True
   已完成    active=False
   未完成    active=False
   项目      active=False
```

注意"全部任务"的 link 没有查询参数，所以 `all(...)` 空真，前缀匹配成功即激活。

## 4. 字段集页签：只有一个 `tab` class

`workshop/admin_layout.py`：

```python
fieldsets = (
    ("基本信息", {"classes": ["tab"], "fields": ("code", "name", ("status", "is_archived"), "description")}),
    ("预算与进度", {"classes": ["tab"], "fields": (("budget", "progress"), "start_date", "tags")}),
    ("内部备注", {"classes": ["tab"], "description": "...", "fields": ("task_count_readonly",)}),
)
```

`change_form.html` 里的渲染逻辑：

```django
{# unfold/templates/admin/change_form.html #}
{% block field_sets %}
    {% with has_conditional_display=adminform.model_admin.conditional_fields %}
        {% for fieldset in adminform %}
            {% if "tab" not in fieldset.classes %}
                {% include 'admin/includes/fieldset.html' %}
            {% endif %}
        {% endfor %}

        {% include "unfold/helpers/fieldsets_tabs.html" %}
    {% endwith %}
{% endblock %}
```

也就是说：

- **不带 `tab`** 的 fieldset 按普通顺序渲染在页签**上面**
- **带 `tab`** 的 fieldset 全部交给 `fieldsets_tabs.html`，变成页签

### 4.1 `fieldsets_tabs.html` 的结构

```django
{% with tabs=adminform|tabs %}
    {% if tabs %}
        {% with active_tab=tabs|tabs_active %}
            <div class="..." x-data="{ activeFieldsetTab: '{{ active_tab }}'}" x-show="activeTab == 'general'">
                <div class="border-b ...">
                    <nav class="...">
                        {% for fieldset in tabs %}
                            <a x-on:click="activeFieldsetTab = '{{ fieldset.name|unicoded_slugify }}'"
                               x-bind:class="activeFieldsetTab == '{{ fieldset.name|unicoded_slugify }}' && 'active'">
                                {{ fieldset.name }}
                                {% with error_count=fieldset|tabs_errors_count %}
                                    {% if error_count > 0 %}
                                        <span class="bg-red-500 ... rounded-full w-4 h-4">{{ error_count }}</span>
                                    {% endif %}
                                {% endwith %}
                            </a>
                        {% endfor %}
                    </nav>
                </div>

                {% for fieldset in tabs %}
                    <div class="tab-wrapper ..."
                         x-show="activeFieldsetTab == '{{ fieldset.name|unicoded_slugify }}'">
                        {% include 'admin/includes/fieldset.html' with fieldset_tab=1 %}
                    </div>
                {% endfor %}
            </div>
        {% endwith %}
    {% endif %}
{% endwith %}
```

四个要点：

1. **`x-show` 而不是 `x-if`**：所有字段集都渲染在 DOM 里，只是隐藏。
   好处是提交时所有字段都在；坏处是页面体积大。
2. **`unicoded_slugify` 生成标识**：`"预算与进度"` → `"预算与进度"`（**中文原样保留**），
   `"Overview"` → `"overview"`，`"混合 Mixed 测试"` → `"混合-mixed-测试"`。
   它只对 ASCII 部分做 slug 化（小写 + 空格转连字符），不是拼音转换。
   （实测记录见本节末尾的「待验证 / 已补测」。）
3. **错误计数在标签上**：`{% with error_count=fieldset|tabs_errors_count %}`。
4. **`x-show="activeTab == 'general'"`**：字段集页签整体只在 `activeTab === 'general'`
   时显示——因为 changeform 的页签条里还有 inline 页签和 dataset 页签，
   "general"是字段集页签的固定标识。

### 4.2 `tabs` 过滤器

```python
@register.filter
def tabs(adminform: AdminForm) -> list[Fieldset]:
    # 返回 adminform 里 classes 含 "tab" 的 fieldset
```

本工程测试：

```python
def test_project_changeform_has_fieldset_tabs(self):
    html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
    self.assertIn("activeFieldsetTab", html)
    self.assertIn("基本信息", html)
    self.assertIn("预算与进度", html)
```

### 4.3 页签与折叠能共存吗

能：

```python
("全部字段", {"classes": ["tab", "collapse"], "fields": (...)})
```

`fieldsets_tabs.html` 在渲染每个 tab 字段集时仍然
`{% include "admin/includes/fieldset.html" with fieldset_tab=1 %}`，而该模板用
`{% if fieldset.is_collapsible %}<details><summary>` 渲染折叠。所以 `collapse`
在 tab 字段集上**可以生效**。注意 Django 的 `Fieldset.is_collapsible` 在该字段集
有错误时会返回 `False`，此时不会折叠。

## 5. 错误计数与"跳转到出错页签"

`tabs_errors_count(fieldset)` 只统计**该字段集内**字段的 `errors`（`templatetags/unfold.py`）；
`_count_errors_in_general(admin_form, inlines)` 是另一套，用于 General/inline 页签的
徽章计数，不要把两者混为一谈。

页签上的红点由 `tabs_errors_count` 渲染；点击红点所在的 `<a>` 会执行
`activeFieldsetTab = '...'`，所以**会切换到该页签**。此外服务端还有
`tabs_active`：有错误时它会把**出错字段集设为默认激活页签**，
`fieldsets_tabs.html` 用 `tabs_active` 初始化 `activeFieldsetTab`。

## 6. 两种页签能同时出现吗

能，而且是常见的：

```text
Task 的 changeform：
  ┌─ 页签条 ─────────────────────────────┐
  │ 一般信息 | 评论 | 周报（数据集合）    │   ← general + inlines(tab=True) + datasets(tab=True)
  └──────────────────────────────────────┘
  ┌─ 一般信息页签内容 ───────────────────┐
  │ （fieldsets 里没有 tab class，直接显示）│
  └──────────────────────────────────────┘
```

而 `Project` 的 changeform：

```text
Project 的 changeform：
  ┌─ 页签条 ─────────────────────────────┐
  │ 基本信息 | 预算与进度 | 内部备注      │   ← fieldsets 里的 tab class
  └──────────────────────────────────────┘
  ┌─ 下方 ───────────────────────────────┐
  │ TaskInline（tab=False，直接显示）      │
  │ ProjectTaskDataset（tab=False，直接显示）│
  └──────────────────────────────────────┘
```

如果 `Project` 同时有 `fieldsets` 的 tab 和 `tab=True` 的 inline，页签条里会
**混在一起**（`tabs_list` + `inlines_list` 一起渲染）。这在设计上是有意的，
但在实现上要注意标识不冲突。

## 7. 可重复实验

### 7.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_navigation --noinput
# Ran 21 tests ... OK
```

页签相关的 9 条：

```text
test_tabs_built_from_settings
test_tab_links_are_resolved_for_changelist
test_tab_query_string_survives
test_get_tabs_list_matches_changelist
test_get_tabs_list_returns_empty_for_other_model
test_tab_active_matching
test_tabs_rendered_in_changelist_html
test_project_changeform_has_fieldset_tabs
test_tab_rendering_requires_tab_class
```

### 7.2 学习者在隔离环境验证

**实验 A：打印解析结果**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.test import RequestFactory
from django.contrib.auth import get_user_model
u = get_user_model().objects.get(username='admin')
for path in ('/admin/workshop/task/', '/admin/workshop/comment/'):
    r = RequestFactory().get(path); r.user = u
    tabs = admin.site.get_tabs_list(r)
    print('===', path)
    for t in tabs:
        print('  models=', t.get('models'), 'page=', t.get('page'))
        for it in t['items']:
            print('     -', it['title'], 'active=', it['active'], 'cb=', str(it.get('link_callback')))
"
```

预期：`/admin/workshop/comment/` 下第一组的 items 的 `active` 全为 `False`，
但 `tab_list` 仍会有内容（因为解析在 `each_context` 里做，不按模型过滤）。

**实验 B：验证 `_get_tabs_list` 的模型匹配**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.test import RequestFactory
from django.contrib.auth import get_user_model
from unfold.templatetags.unfold import _get_tabs_list
from workshop.models import Task, Project
u = get_user_model().objects.get(username='admin')
r = RequestFactory().get('/admin/workshop/task/'); r.user = u
ctx = {'tab_list': admin.site.get_tabs_list(r)}
print('changelist + Task :', len(_get_tabs_list(ctx, 'changelist', Task._meta)))
print('changelist + Project:', len(_get_tabs_list(ctx, 'changelist', Project._meta)))
print('changeform + Task  :', len(_get_tabs_list(ctx, 'changeform', Task._meta)))
print('自定义页 report    :', len(_get_tabs_list(ctx, 'report')))
"
```

**实验 C：加一个 `detail: True` 的页签**

在 `TABS` 里加：

```python
{"models": [{"name": "workshop.task", "detail": True}], "items": [...]}
```

然后访问 changeform，确认页签出现；而 changelist 上不出现。

**实验 D：验证 `x-show` 不丢字段**

字段集页签用 `x-show` 而不是 `x-if`，所以**未激活页签的字段仍渲染在 DOM 里**，
浏览器提交表单时会一并带上。

本工程用一条 DOM 断言代替"手工构造 POST"那种脆弱写法
（`workshop/tests/test_navigation.py::test_hidden_tab_field_present_in_dom`）：

```python
def test_hidden_tab_field_present_in_dom(self):
    html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
    # code 在第一个页签（基本信息），tags 在第二个页签（预算与进度）
    for field_name in ("code", "budget", "progress", "start_date", "tags"):
        self.assertIn(f'name="{field_name}"', html)
```

实测五个字段全部在 DOM 里。**注意**：这只能证明"字段存在"，
证明不了"提交后数据正确"——后者要靠一条真实 POST 的测试，
本工程没有写（第 07 讲不是讲表单提交的）。

**学习者练习**：写一条 POST 测试，验证"在第二个页签填了 `tags`、提交后关联关系被保存"。
提示：需要构造 inline formset 的 management form，比较繁琐；
更简单的路径是在 `TestCase` 里直接用 `ProjectAdminForm` 验证 `cleaned_data`。

### 7.3 不要做的事

- 不要在 settings 里写 `reverse_lazy(...) + "?x=1"`（第 03 讲）。
- 不要在 `models` 里用 str 形态然后期待它出现在 changeform（只对 changelist 生效）。
- 不要指望 `collapse` 在 `tab` 字段集上生效。
- 不要让两个页签指向完全相同的 URL（高亮会分不开）。

## 8. 常见误区

| 误区 | 事实 |
|---|---|
| "`UNFOLD["TABS"]` 就是字段集页签" | 完全是两套东西，配置位置都不同 |
| "`models: ["app.model"]` 在 changeform 也生效" | str 形态只匹配 changelist |
| "`link` 会被就地替换成字符串" | 放进 `link_callback`，`link` 仍是函数 |
| "页签切换用 `x-if`，隐藏的字段不提交" | 用 `x-show`，所有字段都在 DOM 里 |
| "`collapse` 和 `tab` 能叠加" | 能；tab 字段集仍走 `admin/includes/fieldset.html` 的 `<details>`，但字段集有错误时 Django 会把 `is_collapsible` 置 False |
| "点错误红点会跳到出错页签" | 不会，只是显示数字 |

## 9. 熟练使用清单

- [ ] 能说出两类页签的四个差异（位置、内容、跳转、配置）
- [ ] 能写出 `models` 的三种形态并说明各自适用的页面
- [ ] 能解释 `link_callback` 的存在理由
- [ ] 知道页签条里除了 `tabs_list` 还有 `inlines_list` 和 `datasets_list`
- [ ] 知道 `is_tab=True` 时高亮会额外比较查询参数
- [ ] 知道 `collapse` 与 `tab` 可以叠加，但字段集有错误时不会折叠

## 10. 自测与独立任务

**自测**

1. `_get_tabs_list` 里 `page_id = page` 的条件是 `page not in ["changeform", "changelist"]`，
   这个设计有什么限制？
2. 为什么 `fieldsets_tabs.html` 用 `x-show` 而不是 `x-if`？从提交行为角度回答。
3. `tabs_errors_count` 统计了哪三处错误？

**独立任务**

给 `Comment` 模型加一组模型级页签：

- "全部评论"
- "今天的评论"（`?created_at__date=today`）
- "按任务筛选"（跳到一个带 `task__id__exact` 的地址）

要求：

1. 用 lambda 而不是 `reverse_lazy + "?"`；
2. 写一条测试断言三个页签都渲染出来；
3. 验证只有"全部评论"在访问 changelist 时高亮。

**待验证 / 已补测**

- [x] `unicoded_slugify` 对纯英文、纯中文、混合字符串的输出 —— **已验证**
- [x] `detail: True` 的页签在 changeform 上的实际渲染 —— **已验证**
- [ ] inline 的 `tab=True` 与字段集 tab 同时存在时页签条的顺序

补测记录：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.templatetags.unfold import unicoded_slugify
for s in ('预算与进度', 'Overview', '混合 Mixed 测试'):
    print(f'{s!r:22} -> {unicoded_slugify(s)}')
"
```

实际输出：

```text
'预算与进度'        -> 预算与进度          ← 纯中文：原样保留（不转拼音）
'Overview'         -> overview            ← 纯英文：转小写
'混合 Mixed 测试'   -> 混合-mixed-测试      ← 混合：英文小写、空格转连字符
```

**注意**：我在正文里曾写"中文也被转成了拼音"，**这是错的**。
`unicoded_slugify` 保留中文原样，只对 ASCII 部分做 slug 化。
（正文那处已订正。）

`detail: True` 的实测：

```text
detail 页签出现在 changeform 的 tab_list: True
但 changelist 仍只匹配到原来的 4 项:    4
```

结论与正文一致：**dict 形态 + `detail: True` 只作用于 changeform；
str 形态只作用于 changelist**。

## 下一讲

[第 08 讲：ModelAdmin 基类与四个 mixin](08-modeladmin-base.md)。
从 282 行的 `admin.py` 与四份 mixin 出发，拆解 Unfold 的 `ModelAdmin` 到底覆盖了哪些钩子。