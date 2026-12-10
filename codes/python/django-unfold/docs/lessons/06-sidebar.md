# 第 06 讲：侧边栏 SIDEBAR——分组、权限、徽章与 active 判定

> 前置知识：`reverse_lazy`、Django 的 `import_string`、Alpine.js 的 `x-show`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`get_sidebar_list` / `_get_navigation_items` / `_get_is_active` / `_call_permission_callback`；【机制精读】`app_list.html` 的渲染。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `UNFOLD["SIDEBAR"]["navigation"]` 的数据结构是什么？哪些键是必填的？
2. 导航项是怎么变成 HTML 的？两级菜单（`items` 嵌套 `items`）怎么渲染？
3. `permission` 回调、`badge` 回调分别在哪一步执行？
4. 当前页面的"高亮"是怎么判断的？`active` 的四种来源？
5. 为什么匿名用户看不到侧边栏？
6. `show_search` / `show_all_applications` 分别控制什么？

**不在本讲**：页签 `TABS`（第 07 讲）、命令面板（第 19 讲）。

## 2. 数据结构：一组一层，最多两层

```python
"SIDEBAR": {
    "show_search": True,
    "show_all_applications": True,
    "navigation": [
        {
            "title": "仪表盘",          # 分组标题（可省略）
            "separator": True,          # 顶部横线
            "collapsible": False,       # 是否可折叠
            "items": [                  # ← 必填，且每项必须有 link
                {
                    "title": "首页",
                    "icon": "dashboard",                    # Material Symbols 符号名
                    "link": reverse_lazy("admin:index"),
                },
                {
                    "title": "统计报表",
                    "icon": "monitoring",
                    "link": reverse_lazy("admin:workshop_report"),
                    "permission": "workshop.dashboard.report_permission_callback",
                },
                {
                    "title": "待办任务",
                    "icon": "task_alt",
                    "link": reverse_lazy("admin:workshop_task_changelist"),
                    "badge": "workshop.dashboard.pending_task_badge",
                    "badge_variant": "warning",
                },
            ],
        },
        ...
    ],
}
```

### 2.1 每一项可用的键

| 键 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `title` | str / lazy | 建议填 | 显示文本，`{{ item.title\|safe }}` 渲染 |
| `icon` | str | 否 | Material Symbols 符号名 |
| `icon_template` | str | 否 | 自定义图标模板路径，优先级高于 `icon` |
| `link` | str / lazy / callable | **必填**（否则该项被跳过） | 目标地址 |
| `link_callback` | callable | 否 | `link` 本身是 callable 时，求值结果放这里 |
| `link_attrs` | dict | 否 | 直接渲染到 `<a>` 上，如 `{"target": "_blank"}` |
| `badge` | callable 路径 | 否 | 徽章数字/文本 |
| `badge_variant` | str | 否 | `info / success / warning / primary / danger` |
| `badge_style` | str | 否 | `solid` 等 |
| `badge_class` | str | 否 | 额外 CSS 类 |
| `permission` | callable 路径 | 否 | 返回真值才显示 |
| `active` | bool / callable | 否 | 显式指定高亮，覆盖自动判定 |
| `items` | list | 否 | 二级菜单（嵌套一层） |

**必填只有 `link`**。源码里：

```python
for item in items:
    link = item.get("link")
    if not link:
        continue            # ← 静默跳过，不报错
```

## 3. 源码：`get_sidebar_list` 的四步

```python
def get_sidebar_list(self, request):
    navigation = self._get_value(
        self._get_config("SIDEBAR", request).get("navigation"), request
    )
    tabs = self._get_value(self._get_config("TABS", request), request) or []
    results = []

    for group in copy.deepcopy(navigation):          # ① 深拷贝，避免污染 settings
        group["items"] = self._get_navigation_items(request, group["items"], tabs)

        # ② 分组级徽章
        if "badge" in group and isinstance(group["badge"], str):
            try:
                callback = import_string(group["badge"])
                group["badge_callback"] = lazy(callback)(request)
            except (ImportError, ValueError):
                pass

        results.append(group)

    return results
```

### 3.1 第 ① 步：为什么必须深拷贝

`_get_config("SIDEBAR")` 返回的是 `get_config()` 的结果，而 `get_config` 只做了
一层 `copy()`（第 03 讲）。嵌套的 dict / list 仍然是**同一个对象**。

如果不深拷贝，`group["items"] = ...` 这行会**改写** `CONFIG_DEFAULTS` 里那份数据，
接下来的请求就会看到被污染的结构（含 `has_permission`、`active`、`badge_callback`
这些运行时字段）。`copy.deepcopy(navigation)` 就是为了隔离。

### 3.2 `_get_navigation_items`：逐项处理

```python
def _get_navigation_items(self, request, items, tabs=None):
    allowed_items = []

    for item in items:
        link = item.get("link")
        if not link:
            continue                                  # ← 没有 link 就跳过

        # ① active 判定
        if "active" in item:
            item["active"] = self._get_value(item["active"], request)
        elif tabs and self._get_is_tab_active(request, tabs, link):
            item["active"] = True                     # 由 TABS 决定
        else:
            item["active"] = self._get_is_active(
                request, item.get("link_callback") or link
            )

        # ② link 是 callable → 求值后放 link_callback
        if isinstance(link, Callable):
            item["link_callback"] = lazy(link)(request)

        # ③ 权限
        item["has_permission"] = self._call_permission_callback(
            item.get("permission"), request
        )

        # ④ 徽章
        if "badge" in item and isinstance(item["badge"], str):
            try:
                callback = import_string(item["badge"])
                item["badge_callback"] = lazy(callback)(request)
            except (ImportError, ValueError):
                pass

        # ⑤ 递归处理二级菜单
        if "items" in item:
            item["items"] = self._get_navigation_items(request, item["items"])

        allowed_items.append(item)

    return allowed_items
```

**关键**：`has_permission` 只是**标记**，不删除条目。真正的隐藏发生在模板里：

```django
{# unfold/helpers/app_list.html #}
{% for item in group.items %}
    {% if item.has_permission %}
        <li>...</li>
    {% endif %}
{% endfor %}
```

本工程测试把这个固定下来：

```python
def test_permission_callback_marks_item_hidden_for_anonymous(self):
    groups = self._sidebar(AnonymousUser())
    items = {item["title"]: item for item in groups[0]["items"]}
    self.assertFalse(items["统计报表"]["has_permission"])
    self.assertTrue(items["首页"]["has_permission"])   # 没有 permission 的项仍是 True
```

## 4. `active` 的四种来源

按优先级从高到低：

### 4.1 显式 `active`

```python
"active": True,                                    # 常量
"active": lambda request: request.path == "/x/",   # 回调
```

源码走 `self._get_value(item["active"], request)`，支持三种形态。

### 4.2 由 `TABS` 决定

当某个导航项对应的地址恰好是某组页签的"主链接"、且该组页签里有子项处于激活状态时，
这一项也会高亮（否则从页签跳到子页时侧边栏会"失联"）。

```python
elif tabs and self._get_is_tab_active(request, tabs, link):
    item["active"] = True
```

### 4.3 自动前缀匹配（默认）

```python
def _get_is_active(self, request, link, is_tab=False):
    if not isinstance(link, str):
        link = str(link)

    index_path = reverse_lazy(f"{self.name}:index")     # "/admin/"
    link_path = urlparse(link).path

    # ① 首页特判
    if link_path == request.path == index_path:
        return True

    # ② 前缀匹配（排除 index）
    if link_path != "" and link_path in request.path and link_path != index_path:
        query_params = parse_qs(urlparse(link).query)
        request_params = parse_qs(request.GET.urlencode())

        if is_tab and not all(request_params.get(k) == v for k, v in query_params.items()):
            return False

        return True

    return False
```

要点：

- **是子串匹配**，不是精确匹配。`/admin/workshop/task/` 会匹配
  `/admin/workshop/task/1/change/`（因为前者是后者的子串）。
- `index_path` 被特判排除，否则任何 `/admin/...` 都会让"首页"高亮。
- `?is_done__exact=1` 这类查询参数只在 `is_tab=True` 时参与比较。

实测（本机，管理员账号）：

```text
GET /admin/
   首页       active=True
   统计报表   active=False
   待办任务   active=False

GET /admin/workshop/task/
   首页       active=False
   待办任务   active=True     ← 与"任务"同地址，两个都亮

GET /admin/workshop/project/1/change/
   项目       active=True     ← 前缀匹配生效

GET /admin/report/?section=tasks
   统计报表   active=True
```

注意第二组：`待办任务` 与 `任务` 指向**同一个 URL**，所以会同时高亮。
这是本工程配置上的一个小瑕疵，正好用来演示前缀匹配。实际项目里应避免重复项。

### 4.4 `active=False` 兜底

上述都不满足时 `active` 为 `False`。

## 5. `permission` 与 `badge` 回调

### 5.1 `_call_permission_callback`

```python
def _call_permission_callback(self, callback, request):
    if callback is None:
        return True                                # ← 没配 = 可见

    if isinstance(callback, str):
        try:
            callback = import_string(callback)
        except (ImportError, ValueError):
            pass                                   # ← 导入失败，callback 仍是字符串

    if isinstance(callback, str) or isinstance(callback, Callable):
        if lazy(callback)(request) == True:        # ← 注意 == True
            return True

    return False
```

三个坑：

1. **`== True` 而不是 `is True`**：返回 `1` 算真；返回 `"x"`、`2`、`[1]` 都不算。
   `lazy(callback)(request) == True` 只对 `True` 和值等于 `1` 的返回值成立。
   所以**只应返回 `True` / `1`**。
2. **导入失败会被当成"可调用"继续调用**，此时 `callback` 是字符串，调用会抛
   `TypeError: 'str' object is not callable`。
3. `lazy(callback)` 包了一层 Django 的惰性代理，模板里 `{{ }}` 时才会真正求值……

等等，这里有个细节：`lazy(callback)(request)` 是**立即**调用 `lazy` 包装后的函数，
返回的是 `__proxy__` 对象，但 `== True` 比较会触发求值。所以实际上是立即求值的。

本工程的回调：

```python
def report_permission_callback(request: HttpRequest) -> bool:
    return bool(request.user.is_staff)
```

### 5.2 徽章

```python
if "badge" in item and isinstance(item["badge"], str):
    try:
        callback = import_string(item["badge"])
        item["badge_callback"] = lazy(callback)(request)    # ← 惰性代理
    except (ImportError, ValueError):
        pass
```

注意是 `lazy(callback)(request)`，返回 `__proxy__` 对象，**不是裸 int**。
本工程实测：

```text
type:  <class 'django.utils.functional.lazy.<locals>.__proxy__'>
repr:  29
bool:  True
== 1 : False        ← 代理对象与 int 不相等
str:   29
```

模板里 `{{ item.badge_callback }}` 会自动转字符串，所以没问题。
Python 侧要比较，得先 `int(str(proxy))`。

本工程测试：

```python
def test_badge_callback_is_resolved(self):
    badge = items["待办任务"]["badge_callback"]
    self.assertEqual(badge.__class__.__name__, "__proxy__")
    self.assertEqual(int(str(badge)), 1)
```

## 6. 模板渲染：`unfold/helpers/app_list.html`

```django
{% if sidebar_navigation %}
    <div id="nav-sidebar-apps" class="h-0 grow overflow-auto ...">
        {% for group in sidebar_navigation %}
            {% if group.items %}
                {% has_nav_item_active group.items as has_active %}

                <div class="hidden mb-1.5 has-[ol]:has-[li]:block"
                     {% if group.collapsible %}x-data="{navigationOpen: {% if has_active %}true{% else %}false{% endif %}}"{% endif %}>
                    {% if group.separator %}
                        <hr class="border-t border-base-200 mx-6 my-2" />
                    {% endif %}

                    {% if group.title %}
                        <h2 ... {% if group.collapsible %}x-on:click="navigationOpen = !navigationOpen"{% endif %}>
                            {{ group.title }}
                            {% include "unfold/helpers/app_list_badge.html" with item=group %}
                            {% if group.collapsible %}
                                <span ... x-bind:class="{'rotate-90': navigationOpen}">chevron_right</span>
                            {% endif %}
                        </h2>
                    {% endif %}

                    <ol class="flex flex-col px-6" {% if group.collapsible %}x-show="navigationOpen"{% endif %}>
                        {% for item in group.items %}
                            {% if item.has_permission %}
                                <li>
                                    <a href="{% if item.link_callback %}{{ item.link_callback }}{% else %}{{ item.link }}{% endif %}"
                                       class="... {% if item.active %}bg-base-100 font-semibold text-primary-600 active{% endif %}"
                                       {% if item.link_attrs %}{% include "unfold/helpers/attrs.html" with attrs=item.link_attrs %}{% endif %}>
                                        ...
                                    </a>
                                </li>
                            {% endif %}
                        {% endfor %}
                    </ol>
                </div>
            {% endif %}
        {% endfor %}
    </div>
{% endif %}
```

四个可观察的行为：

1. **可折叠分组在"当前项激活"时默认展开**：`x-data="{navigationOpen: true}"`。
   这靠 `{% has_nav_item_active group.items as has_active %}`。
2. **`separator` 在标题之前**，所以第一个分组的横线会出现在最上面。
3. **`group.items|length > 0` 才渲染整个分组**（`{% if group.items %}`）。
4. **`link` 与 `link_callback` 二选一**，`link_callback` 优先。

## 7. `show_search` 与 `show_all_applications`

```python
"SIDEBAR": {
    "show_search": True,               # 侧边栏顶部的搜索框
    "show_all_applications": True,     # 侧边栏底部的"所有应用"入口
    "navigation": [...],
}
```

| 键 | 默认 | 效果 | 对应模板 |
|---|---|---|---|
| `show_search` | `False` | 顶部命令面板入口（Ctrl+K） | `unfold/helpers/search.html` |
| `show_all_applications` | `False` | 底部"All applications"抽屉 | `unfold/helpers/app_list_all.html` 里的 `openAllApplications` |

本工程两个都开，是为了演示。

**注意**：`show_search` 控制的是命令面板入口，不是页面顶部的搜索框。
changelist 的搜索框由 `ModelAdmin.search_fields` 决定，与此无关。

## 8. 匿名用户为什么看不到侧边栏

`each_context` 里：

```python
"sidebar_navigation": self.get_sidebar_list(request)
    if self.has_permission(request)
    else [],
```

`has_permission` 是 Django 的：

```python
def has_permission(self, request):
    return request.user.is_active and request.user.is_staff
```

所以非 staff 的用户（包括未登录）拿到的是 `[]`，模板走
`navigation.html` 的 `{% else %}` 分支，回退到 Django 原生 `admin/app_list.html`。
对匿名用户 `available_apps` 也是空，所以侧边栏看起来是空的；
但这不是“整个侧边栏应用区不渲染”。

本工程测试：

```python
def test_each_context_empties_sidebar_for_anonymous(self):
    request = RequestFactory().get("/admin/")
    request.user = AnonymousUser()
    self.assertEqual(admin.site.each_context(request)["sidebar_navigation"], [])
```

## 9. 可重复实验

### 9.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_navigation --noinput
# Ran 21 tests ... OK
```

其中侧边栏相关的 11 条：

```text
test_navigation_groups_present
test_collapsible_flag_survives
test_badge_callback_is_resolved
test_permission_callback_filters_nothing_for_staff
test_permission_callback_marks_item_hidden_for_anonymous
test_each_context_empties_sidebar_for_anonymous
test_active_flag_for_index
test_active_flag_for_changelist
test_link_attrs_passthrough
test_has_nav_item_active_filter
test_sidebar_rendered_in_html
```

### 9.2 学习者在隔离环境验证

**实验 A：打印侧边栏结构**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.test import RequestFactory
from django.contrib.auth import get_user_model
u = get_user_model().objects.get(username='admin')
for path in ('/admin/', '/admin/workshop/task/', '/admin/workshop/project/1/change/'):
    r = RequestFactory().get(path); r.user = u
    print('===', path)
    for g in admin.site.get_sidebar_list(r):
        print(' ', g['title'], 'collapsible=', g.get('collapsible'))
        for it in g['items']:
            print('    -', it['title'], 'active=', it['active'])
"
```

**实验 B：验证 `permission` 只标记不删除**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.test import RequestFactory
from django.contrib.auth.models import AnonymousUser
r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
for g in admin.site.get_sidebar_list(r):
    for it in g['items']:
        print(f\"{it['title']:14} has_permission={it['has_permission']}\")
"
```

预期：`统计报表` 是 `False`，其他是 `True`。条目**都在**。

**实验 C：故意省略 `link`**

在 `SIDEBAR.navigation` 里加一个只有 `title` 没有 `link` 的项，观察它消失：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.test import RequestFactory, override_settings
from django.contrib.auth import get_user_model
u = get_user_model().objects.get(username='admin')
with override_settings(UNFOLD={'SIDEBAR': {'navigation': [
    {'title': 'G', 'items': [{'title': '无链接'}, {'title': '有链接', 'link': '/x/'}]}
]}}):
    r = RequestFactory().get('/admin/'); r.user = u
    g = admin.site.get_sidebar_list(r)
    print([i['title'] for i in g[0]['items']])   # ['有链接']
"
```

**实验 D：验证 `== True` 的坑**

把 `report_permission_callback` 改成 `return 2`，观察该项消失：

```python
# 临时实验（不要提交）
def report_permission_callback(request):
    return 2      # 2 == True → False → 隐藏
```

### 9.3 不要做的事

- 不要在同一个侧边栏里放两个指向同一 URL 的项（会同时高亮，本工程故意保留了一个）。
- 不要在 `permission` 回调里返回除 `True`/`1` 之外的真值。
- 不要直接改 `site-packages/unfold/templates/unfold/helpers/app_list.html`。
- 不要在 `get_sidebar_list` 之后修改返回值——它每次请求都重新生成。

## 10. 常见误区

| 误区 | 事实 |
|---|---|
| "`permission` 返回假值会删除条目" | 只把 `has_permission` 设为 `False`，删除发生在模板 |
| "`permission` 返回任意真值都可见" | 判断是 `== True`，返回 `2` 会被隐藏 |
| "`badge` 回调返回 int" | 返回的是 `lazy.__proxy__`，Python 侧比较要 `int(str(...))` |
| "`active` 是精确 URL 匹配" | 是子串匹配（`in`），`/a/` 会匹配 `/a/b/` |
| "没有 `link` 的项会用 `title` 兜底" | 直接 `continue` 跳过 |
| "`show_search` 是页面搜索框" | 是命令面板入口（Ctrl+K） |

## 11. 熟练使用清单

- [ ] 能写出 `SIDEBAR.navigation` 的最小结构，并说出唯一**必填**的键是 `link`
- [ ] 能说出分组级与条目级各支持哪些键（`separator` / `collapsible` / `badge` / `permission` / `link_attrs`）
- [ ] 能解释 `get_sidebar_list` 为什么必须 `copy.deepcopy(navigation)`
- [ ] 能说出 `active` 的四种来源及其优先级
- [ ] 知道 `permission` 只**标记** `has_permission`，不删除条目；删除发生在 `app_list.html`
- [ ] 知道权限回调的判断是 `== True`，返回 `2` 会被隐藏
- [ ] 知道 `badge` 拿到的是 `lazy.__proxy__`，Python 侧要 `int(str(...))`
- [ ] 知道匿名用户侧边栏为空是在 `each_context` 层整体置 `[]`，不是过滤
- [ ] 能说出 `show_search` 与 `show_all_applications` 各自控制什么

## 12. 自测与独立任务

**自测**

1. 为什么 `get_sidebar_list` 要 `copy.deepcopy(navigation)`？去掉会怎样？
2. `_get_is_active` 里为什么要特判 `link_path == request.path == index_path`？
   如果去掉，访问 `/admin/workshop/task/` 时"首页"会怎样？
3. 二级菜单（`items` 里再套 `items`）的 `has_permission` 是谁处理的？
   模板有对应渲染吗？

**独立任务**

给本工程的侧边栏加一项"周三下午才显示"的菜单：

- 用 `permission` 回调实现（`datetime.now().weekday() == 2 and datetime.now().hour >= 12`）
- 加一个 `badge` 显示当前未完成任务数
- 加 `link_attrs` 让它在新窗口打开

要求：不改 `config/settings.py`，用 `override_settings` 在测试里验证；
并且写一条断言确认非周三时该项 `has_permission=False`。

**待验证 / 已补测**

- [x] 分组级 `badge`（`group["badge"]`）的渲染效果 —— **已验证（有效）**
- [x] `icon_template` 优先于 `icon` —— **已验证（且缺模板会直接抛异常）**
- [x] 二级菜单的实际 HTML 结构 —— **已验证**

### ① 分组级 `badge`

给 `SIDEBAR.navigation[0]` 加 `"badge": "workshop.dashboard.pending_task_badge"`：

```text
分组级 badge_callback: 29
渲染出 sidebar-badge:  True
```

**有效**。分组标题右侧会出现徽章，与条目级徽章的视觉一致
（同一份 `unfold/helpers/app_list_badge.html`）。

`get_sidebar_list` 里对应这段：

```python
if "badge" in group and isinstance(group["badge"], str):
    try:
        callback = import_string(group["badge"])
        group["badge_callback"] = lazy(callback)(request)
    except (ImportError, ValueError):
        pass
```

**分组级同样支持 `badge_variant` / `badge_style` / `badge_class`**（这点容易误判，
因为 `get_sidebar_list` 只读 `badge` 这一个键，其他三个键**原样留在 group 字典里**，
由模板直接读取）。实测：分组设 `badge_variant="danger"`，条目保持 `warning`：

```text
找到 sidebar-badge 数: 2
   <span class="sidebar-badge ... bg-red-100 text-red-700 dark:bg-red-500/20 dark:text-red-400 ">
   <span class="sidebar-badge ... bg-orange-100 text-orange-700 dark:bg-orange-500/20 dark:text-orange-400 ">
```

第一行是分组（danger → 红），第二行是条目（warning → 橙）。两者都来自
`app_list_badge.html`，它读的是 `item.badge_variant` 等键，而分组也被当作
`item` 传给这个模板。

### ② `icon_template` 优先于 `icon`，但缺模板会炸

`unfold/helpers/app_list.html` 里：

```django
{% if item.icon_template %}
    {% include item.icon_template with item=item %}
{% elif item.icon %}
    <span class="material-symbols-outlined md-18 mr-3">{{ item.icon }}</span>
{% endif %}
```

两个实测结论：

1. **`icon_template` 确实优先**：同时配置 `icon="dashboard"` 和
   `icon_template` 时，`material-symbols-outlined` 那个 `<span>` 不出现，
   改为 include 你的模板。
2. **没有降级**：如果 `icon_template` 指向一个不存在的模板，
   不是"回退到 `icon`"，而是整个页面抛：

   ```text
   django.template.exceptions.TemplateDoesNotExist: unfold/helpers/icon/dashboard.svg
   ```

   **注意 Unfold 包里没有 `unfold/helpers/icon/` 目录**（实测
   `find ... -path '*icon*'` 只有 `components/icon.html` 与
   `helpers/site_icon.html`）。所以要自己写模板：

   ```django
   {# workshop/templates/workshop/icons/probe.svg（名字随意，内容是 Django 模板） #}
   <span class="material-symbols-outlined custom-probe-icon">star</span>
   ```

   实测渲染成功，且替换掉了原来的 `dashboard` 图标。

**推荐用法**：只有需要**多元素图标**（图标 + 文字、SVG 内联、自定义颜色）时才用
`icon_template`；单纯换个 Material Symbols 名字用 `icon` 就够了。

### ③ 二级菜单

给某个条目加 `items`：

```python
nav[1]["items"][0]["items"] = [
    {"title": "子项A", "link": "/admin/workshop/project/"},
    {"title": "子项B", "link": "/admin/workshop/task/"},
]
```

实测：

```text
子项渲染: True
出现 subnavigationOpen: True
```

渲染出的结构（片段）：

```html
<li x-data="{'subnavigationOpen': false }">
    <a x-on:click="subnavigationOpen = !subnavigationOpen" ...>
        项目
        <span class="material-symbols-outlined ... x-bind:class="{'rotate-90': subnavigationOpen}">
            chevron_right
        </span>
    </a>
    <ol x-show="subnavigationOpen">...</ol>
</li>
```

**要点**：有子项时父级 `<a>` **不再有 `href`**（改成了 `x-on:click` 切换），
所以点它不会跳转。想既跳转又展开，得自己覆盖模板。

## 下一讲

[第 07 讲：TABS 与字段集页签](07-tabs.md)。
两种"页签"完全不同：一个是模型级的导航条，一个是表单内的字段分组。