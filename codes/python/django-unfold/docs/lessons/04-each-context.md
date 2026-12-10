# 第 04 讲：`each_context`——一次请求注入的 39 个模板变量

> 前置知识：Django 模板上下文、`RequestContext`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`UnfoldAdminSite.each_context` 全文；【机制精读】`GLOBAL_CALLBACK` 的插入位置。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. 后台每个页面的模板变量是从哪来的？
2. `each_context` 到底注入了多少个键？每个键对应哪个配置项？
3. `DASHBOARD_CALLBACK` 与 `GLOBAL_CALLBACK` 有什么区别？
4. 为什么匿名用户访问时 `sidebar_navigation` 是空列表？
5. 自定义页面怎么复用这套上下文？

**不在本讲**：这些变量在模板里怎么用（第 05 讲起）、`SIDEBAR` 与 `TABS` 的内部结构（第 06、07 讲）。

## 2. 事实：默认 39 个键

本机实测（匿名请求 `/admin/`）：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
ctx = admin.site.each_context(r)
print('键数:', len(ctx))
for k in sorted(ctx): print(' ', k, '=', repr(ctx[k])[:60])
"
```

实际输出（键数 **39**）：

```text
account_links                 available_apps          border_radius
colors                        command_show_history    environment
environment_title_prefix      form_classes            has_permission
is_nav_sidebar_enabled        is_popup                language_flags
languages_action              languages_list          log_entries
login_image                   scripts                 show_back_button
show_history                  show_languages          show_view_on_site
sidebar_navigation            sidebar_show_all_applications
sidebar_show_search           site_dropdown           site_favicons
site_header                   site_icon               site_logo
site_subheader                site_symbol             site_title
site_url                      site_version            styles
tab_list                      theme                   tutorial_banner
tutorial_build
```

**精确的来源拆分**（用 `AdminSite.each_context` 单独跑一遍再取差集）：

```text
Django 父类提供   8 个
    available_apps  has_permission  is_nav_sidebar_enabled  is_popup
    log_entries     site_header     site_title              site_url

Unfold 新增      29 个
    account_links   border_radius   colors          command_show_history
    environment     environment_title_prefix  form_classes
    language_flags  languages_action  languages_list  login_image
    scripts         show_back_button  show_history  show_languages
    show_view_on_site  sidebar_navigation  sidebar_show_all_applications
    sidebar_show_search  site_dropdown  site_favicons  site_icon
    site_logo       site_subheader  site_symbol    site_version
    styles          tab_list        theme

GLOBAL_CALLBACK 注入  2 个
    tutorial_banner  tutorial_build

                 ──────────
                 8 + 29 + 2 = 39
```

更精确的关系是：`data` 有 **32** 个键（29 个新增 + 3 个与 Django 同名的覆盖），
`32 - 3 = 29` 个真正新增；最终 `8 + 29 + 2 = 39`。

⚠ **一个容易看错的地方**：`site_title` / `site_header` / `site_url` / `log_entries`
**是 Django 父类先放进去的**，Unfold 随后用 `context.update(data)` **覆盖**了前三个
（写进 `UNFOLD` 字典里的值），`log_entries` 则原样保留 Django 的版本（最近操作记录）。

所以不能说"Unfold 提供了 `site_title`"——准确说法是
**"Unfold 覆盖了 Django 提供的 `site_title`"**。如果你把 `UNFOLD["SITE_TITLE"]` 删掉，
context 里的 `site_title` 会变成 `None`，而**不是**退回 `admin.site.site_title`。
真正的回退发生在模板层：`unfold/templates/admin/base_site.html` 用
`{{ site_title|default:_('Django site admin') }}`，所以页面仍显示默认文案。
`_get_config` 里 `if key in config and config[key]` 也印证了这一点：
配置值为 `None`（或任何 falsy 值）时 `_get_config` 返回 `None`，
`context.update` 会把 Django 的值**覆盖成 `None`** —— 这是个真实的坑，见 3.3 节。

## 3. 源码：`each_context` 的四个阶段

```python
def each_context(self, request):
    context = super().each_context(request)              # ① Django 的 8 个键

    sidebar_config = self._get_config("SIDEBAR", request)
    data = { ... }                                       # ② Unfold 的 32 个键（29 新增 + 3 覆盖）
    context.update(data)

    global_callback = get_config(self.settings_name)["GLOBAL_CALLBACK"]
    if isinstance(global_callback, str):                 # ③ 字符串才调用
        global_context = import_string(global_callback)(request)
        if isinstance(global_context, dict):
            context.update(global_context)

    if hasattr(self, "extra_context") and callable(self.extra_context):
        return self.extra_context(context, request)      # ④ 站点级后处理

    return context
```

### 3.1 阶段 ①：Django 的 8 个键

```python
# django/contrib/admin/sites.py :: AdminSite.each_context  （本机 5.2.19 实际源码）
def each_context(self, request):
    script_name = request.META.get("SCRIPT_NAME", "")
    if self.site_url == "/" and script_name:
        site_url = script_name
    else:
        site_url = self.site_url
    return {
        "site_title": self.site_title,
        "site_header": self.site_header,
        "site_url": site_url,
        "has_permission": self.has_permission(request),
        "available_apps": self.get_app_list(request),
        "is_popup": False,
        "is_nav_sidebar_enabled": self.enable_nav_sidebar,
        "log_entries": self.get_log_entries(request),
    }
```

| 键 | 来源 |
|---|---|
| `available_apps` | `self.get_app_list(request)` |
| `has_permission` | `request.user.is_active and request.user.is_staff` |
| `is_popup` | **恒为 `False`**（不是从 GET 读的！） |
| `is_nav_sidebar_enabled` | `self.enable_nav_sidebar` |
| `log_entries` | `self.get_log_entries(request)`（最近操作） |
| `site_header` | `self.site_header`（默认 `"Django administration"`） |
| `site_title` | `self.site_title`（默认 `"Django site admin"`） |
| `site_url` | `self.site_url`；当它是 `"/"` 且请求带 `SCRIPT_NAME` 时**替换成** `SCRIPT_NAME` |

**两个反直觉的点**：

1. **`is_popup` 在这里是硬编码 `False`**。真正的 popup 判断发生在
   `ModelAdmin.xxx_view` 里，它会在自己的 `extra_context` 中覆盖这个值，
   而不是靠 `each_context` 判断。所以你在 `each_context` 阶段永远拿到 `False`。
2. **父类的 `site_url` 会被 `SCRIPT_NAME` 改写，但 Unfold 随后又覆盖它**。
   部署在子路径（如 `/django/`）时，`AdminSite.each_context` 会把 `"/"` 变成
   `"/django/"`；但 Unfold 的 `data` 里还有 `site_url`，`context.update(data)`
   会用 `_get_config("SITE_URL")` 的结果把它覆盖回 `"/"`（或 `None`）。
   也就是说：**最终 context 里通常看不到父类的 SCRIPT_NAME 改写**。
   需要子路径前缀时，要显式设置 `SITE_URL`，或在模板层处理。

**最后一组是"共享键"**：`site_header` / `site_title` / `site_url` 三个键
Unfold 的 `data` 字典里也有，`context.update(data)` 会把它们覆盖掉。

### 3.2 阶段 ②：Unfold 的 32 个 data 键（29 新增 + 3 覆盖）

完整对应表（按源码顺序）：

| 上下文键 | 配置键 | 读取器 |
|---|---|---|
| `form_classes` | `FORMS.classes` | `_get_config` |
| `site_title` | `SITE_TITLE` | `_get_config` |
| `site_header` | `SITE_HEADER` | `_get_config` |
| `site_subheader` | `SITE_SUBHEADER` | `_get_config` |
| `site_version` | `SITE_VERSION` | `_get_config` |
| `site_url` | `SITE_URL` | `_get_config` |
| `site_dropdown` | `SITE_DROPDOWN` | `_get_site_dropdown_items` |
| `site_logo` | `SITE_LOGO` | `_get_theme_images` |
| `site_icon` | `SITE_ICON` | `_get_theme_images` |
| `site_symbol` | `SITE_SYMBOL` | `_get_config` |
| `site_favicons` | `SITE_FAVICONS` | `_get_favicons` |
| `login_image` | `LOGIN.image` | `_get_value` |
| `show_history` | `SHOW_HISTORY` | `_get_config` |
| `show_view_on_site` | `SHOW_VIEW_ON_SITE` | `_get_config` |
| `show_languages` | `SHOW_LANGUAGES` | `_get_config` |
| `language_flags` | `LANGUAGE_FLAGS` | `_get_config` |
| `show_back_button` | `SHOW_BACK_BUTTON` | `_get_config` |
| `theme` | `THEME` | `_get_config` |
| `border_radius` | `BORDER_RADIUS` | `_get_config` |
| `colors` | `COLORS` | `_get_colors` |
| `environment` | `ENVIRONMENT` | `_get_config` |
| `environment_title_prefix` | `ENVIRONMENT_TITLE_PREFIX` | `_get_config` |
| `languages_list` | `LANGUAGES.navigation` | `_get_value` |
| `languages_action` | `LANGUAGES.action` | `_get_value` |
| `account_links` | `ACCOUNT.navigation` | `_get_account_links` |
| `tab_list` | `TABS` | `get_tabs_list` |
| `styles` | `STYLES` | `_get_list` |
| `scripts` | `SCRIPTS` | `_get_list` |
| `command_show_history` | `COMMAND.show_history` | `_get_config` |
| `sidebar_show_all_applications` | `SIDEBAR.show_all_applications` | `_get_value` |
| `sidebar_show_search` | `SIDEBAR.show_search` | `_get_value` |
| `sidebar_navigation` | `SIDEBAR.navigation` | `get_sidebar_list`（仅当 `has_permission`） |

注意最后一行有个 **条件表达式**：

```python
"sidebar_navigation": self.get_sidebar_list(request)
    if self.has_permission(request)
    else [],
```

这就是"匿名用户侧边栏为空"的实现。它**不删除**条目，而是在 `each_context`
层直接把整个列表置空。

### 3.3 一个真实的坑：配置成 `None` 会**覆盖**掉 Django 的默认值

`_get_config` 的行为是：

```python
def _get_config(self, key, *args):
    config = get_config(self.settings_name)
    if key in config and config[key]:        # ← 注意这个真值判断
        return self._get_value(config[key], *args)
    # 没有 else，所以返回 None
```

看起来"配置里没有就返回 `None`，那 Django 的值应该还在"。**并不是**。

`data` 字典里那一项确实是 `None`，而 `each_context` 后面执行的是
`context.update(data)` —— **`None` 会把父类先放进去的值覆盖掉**。

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.contrib.admin.sites import AdminSite
from django.conf import settings

r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
print('Django 默认:', repr(AdminSite.each_context(admin.site, r)['site_title']))
print('当前配置  :', repr(admin.site.each_context(r)['site_title']))

orig = settings.UNFOLD['SITE_TITLE']
settings.UNFOLD['SITE_TITLE'] = None
try:
    print('置 None 后:', repr(admin.site.each_context(r)['site_title']))
finally:
    settings.UNFOLD['SITE_TITLE'] = orig
"
```

实际输出：

```text
Django 默认: 'Django 站点管理员'
当前配置  : 'Unfold 教程后台'
置 None 后: None
```

**结论**：`SITE_TITLE` / `SITE_HEADER` / `SITE_URL` 这三个**共享键**，
配成 `None` 的结果是"模板拿到 `None`"，而**不是**"退回 Django 默认"。

后果举例：

- `SITE_TITLE = None` → `<title>` 变成 `" | "`（`site_branding.html` 里
  `{{ site_title }}` 渲染成空）
- `SITE_URL = None` → 见第 05 讲 6.4 节，`{% if site_url %}` 为假，链接不渲染
  （**这个正好是我们想要的**，所以本工程用了它）

也就是说：**同一个"配置成 None"的写法，在两个键上效果相反**——
对 `SITE_URL` 是"隐藏链接"的**正确手段**，对 `SITE_TITLE` 则是"把标题清空"的**故障**。

### 3.4 阶段 ③：`GLOBAL_CALLBACK`

```python
global_callback = get_config(self.settings_name)["GLOBAL_CALLBACK"]

if isinstance(global_callback, str):
    global_context = import_string(global_callback)(request)
    if isinstance(global_context, dict):
        context.update(global_context)
```

三个关键点：

1. **必须是字符串**。写成 lambda 不会被调用（只判 `isinstance(..., str)`）。
   这与 `_get_value` 不同 —— `_get_value` 支持 callable，这里不支持。
2. **返回值必须是 dict**，否则静默忽略。
3. **对每一个 admin 请求都执行**，包括登录页、自定义页、changelist。

本工程的回调：

```python
def global_callback(request: HttpRequest) -> dict[str, Any]:
    return {
        "tutorial_banner": "这是通过 UNFOLD['GLOBAL_CALLBACK'] 注入的全局提示条。",
        "tutorial_build": "unfold 0.110.1",
    }
```

### 3.5 阶段 ④：`extra_context` 钩子

```python
if hasattr(self, "extra_context") and callable(self.extra_context):
    return self.extra_context(context, request)
```

`AdminSite` 上**默认没有** `extra_context` 属性（本机实测
`hasattr(AdminSite, "extra_context") == False`）。这纯粹是一个鸭子类型钩子：
你想用，就在自己的 `UnfoldAdminSite` 子类里定义它。

```python
class MyAdminSite(UnfoldAdminSite):
    def extra_context(self, context, request):
        context["my_thing"] = 42
        return context
```

注意它**替换**了返回值（`return self.extra_context(...)`），而不是 update。
所以你的函数必须返回完整的 context。

**返回非 dict 的后果（已实测）**：不是在模板层报错，而是在**视图层**
`login()` 里做 `context = {**self.each_context(request), ...}` 解包时直接抛：

```text
TypeError: 'str' object is not a mapping
```

也就是**首个 admin 请求直接 500**，整个后台不可用。详见本节末尾的补测记录。

## 4. 三种 Callback 的对比

这是最容易混淆的地方。做一张表：

| 回调 | 配置位置 | 签名 | 调用时机 | 返回值要求 |
|---|---|---|---|---|
| `DASHBOARD_CALLBACK` | `UNFOLD["DASHBOARD_CALLBACK"]` | `(request, context)` | **只有** `AdminSite.index()` | 必须返回 dict |
| `GLOBAL_CALLBACK` | `UNFOLD["GLOBAL_CALLBACK"]` | `(request)` | **每个** admin 请求的 `each_context` | dict 才生效，非 dict 静默忽略；**抛异常则全站 500**（无 try/except） |
| `ENVIRONMENT` | `UNFOLD["ENVIRONMENT"]` | `(request)` | 每个请求 | `[文本, 颜色]` 两元素 list |
| `ENVIRONMENT_TITLE_PREFIX` | 同名键 | `(request)` | 每个请求 | 字符串 |
| 侧边栏 `permission` | `SIDEBAR.navigation[].permission` | `(request)` | 每个请求、每个条目 | 真值即显示 |
| 侧边栏 `badge` | `SIDEBAR.navigation[].badge` | `(request)` | 每个请求、每个条目 | 数字/字符串 |

### 4.1 `DASHBOARD_CALLBACK` 的源码位置

```python
# sites.py :: index()
def index(self, request, extra_context=None):
    app_list = self.get_app_list(request)
    context = {**self.each_context(request), "title": ..., "app_list": app_list, ...}

    dashboard_callback = get_config(self.settings_name)["DASHBOARD_CALLBACK"]
    if isinstance(dashboard_callback, str):
        context = import_string(dashboard_callback)(request, context)   # ← 赋值

    request.current_app = self.name
    return TemplateResponse(request, self.index_template or "admin/index.html", context)
```

注意对比：

- `DASHBOARD_CALLBACK`：`context = callback(request, context)` —— **替换**
- `GLOBAL_CALLBACK`：`context.update(callback(request))` —— **合并**

前者叫"回调"却要求返回完整 context，后者只返回增量。两个签名不一致是历史遗留。

### 4.2 `DASHBOARD_CALLBACK` 不负责渲染

这是第 19 讲的核心坑，这里先记住：

```text
DASHBOARD_CALLBACK 只把变量放进 context
        ↓
但 Unfold 默认的 admin/index.html 只渲染 app_list + history
        ↓
所以你注入的 tutorial_kpis **不会自动出现**
        ↓
必须覆盖 templates/admin/index.html 才能显示
```

本工程的做法见 `templates/admin/index.html`（第 19 讲详解）。

## 5. 上下文注入 ≠ 页面显示

上面已经出现两次这个主题了，统一说清楚：

| 层 | 做什么 | 不做什么 |
|---|---|---|
| `each_context` | 把配置变成变量 | 不决定任何变量是否被渲染 |
| `GLOBAL_CALLBACK` | 往 context 加键 | 不插入任何 HTML |
| `DASHBOARD_CALLBACK` | 往 index 的 context 加键 | 同上 |
| 模板 | 决定哪些键被渲染 | 不改变 context |

实测（本工程，第 19 讲测试）：

```text
/admin/                             banner=1   ← index.html 调了 block.super
/admin/workshop/project/1/change/   banner=1   ← change_form.html 也调了
/admin/report/                      banner=1   ← 自定义页 extends base_site
/admin/workshop/task/               banner=0   ← change_list.html 没有 block.super
```

四条请求的 context 里**都**有 `tutorial_banner`（`GLOBAL_CALLBACK` 每次请求都跑），
但只有三条把它渲染了出来。**这就是"注入 ≠ 渲染"的机器化证据。**

## 6. 自定义页面如何复用这套上下文

`unfold/views.py` 提供了两个 mixin：

```python
class UnfoldSiteViewMixin(PermissionRequiredMixin, ContextMixin, View):
    admin_site: AdminSite | None = None

    def get_context_data(self, **kwargs):
        if self.admin_site is None:
            raise UnfoldException("... was not provided with 'admin_site' argument")
        if not hasattr(self, "title"):
            raise UnfoldException("... was not provided with 'title' attribute")

        self.request.current_app = self.admin_site.name
        context = super().get_context_data(**kwargs)
        context.update(
            **self.admin_site.each_context(self.request),
            **{"title": self.title},
        )
        return context
```

所以自定义页只要：

```python
class ReportView(UnfoldSiteViewMixin, TemplateView):
    title = "统计报表"
    permission_required = ()
    template_name = "workshop/report.html"
```

就自动获得全部 39 个键（含侧边栏、主题色、`GLOBAL_CALLBACK` 的注入）。
本工程的 `/admin/report/` 就是这样工作的。

**注意**：`UnfoldSiteViewMixin.__init__` 接收 `admin_site` 参数，而
`SITE_VIEWS` 的注册代码是 `import_string(path).as_view(admin_site=self)`，
两者必须能对上。第 19 讲会展开。

## 7. 可重复实验

### 7.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_config --noinput
# Ran 18 tests ... OK
```

与 `each_context` 直接相关的 5 条：

```python
test_core_keys_present                  # 14 个核心键都在
test_site_title_not_the_django_default  # SITE_TITLE 覆盖生效
test_styles_lambda_is_resolved_to_url   # STYLES 的 lambda 被解析
test_sidebar_navigation_empty_for_anonymous
test_global_callback_injects_context
test_environment_callback_returns_pair
test_environment_title_prefix
```

### 7.2 学习者在隔离环境验证

**实验 A：打印全部键**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
ctx = admin.site.each_context(r)
print('键数:', len(ctx))
print(sorted(ctx))
"
```

预期：`键数: 39`。

**实验 B：验证 `GLOBAL_CALLBACK` 必须是字符串**

把 `UNFOLD["GLOBAL_CALLBACK"]` 临时改成 lambda（`override_settings`），观察
`tutorial_banner` 是否还在 context 里：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import override_settings, RequestFactory
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
with override_settings(UNFOLD={'GLOBAL_CALLBACK': lambda req: {'x': 1}}):
    r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
    ctx = admin.site.each_context(r)
    print('x in ctx:', 'x' in ctx)          # False —— lambda 不会被调用
"
```

**实验 C：对比 `DASHBOARD_CALLBACK` 与 `GLOBAL_CALLBACK`**

访问 `/admin/` 与 `/admin/workshop/task/`，打印两个 response 的 context 键集合，
用集合差看 `tutorial_stats` 是否只出现在 index：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.test.utils import setup_test_environment
from django.contrib.auth import get_user_model
setup_test_environment()
c = Client()
c.force_login(get_user_model().objects.filter(is_superuser=True).first())
a = c.get('/admin/').context
b = c.get('/admin/workshop/task/').context
print('只在 index:', sorted(a.keys() - b.keys()))
"
```

预期（本机实测）：

```text
['admin_log', 'data', 'description', 'show_changelinks', 'size',
 'tutorial_chart', 'tutorial_kpis', 'tutorial_stats', 'tutorial_tracker']
```

其中 `tutorial_*` 是 `DASHBOARD_CALLBACK` 注入的；`admin_log` / `data` /
`description` / `show_changelinks` / `size` 是 `app_list.html` 渲染时额外加的模板变量。

### 7.3 不要做的事

- 不要在 `GLOBAL_CALLBACK` 里做很重的事情（尤其媒体查询/额外查询）：它每个请求都跑（含登录页）。
- 不要把 `GLOBAL_CALLBACK` 写成 lambda。
- 不要在 `extra_context` 里忘记 `return context`（它替换而不是合并）。
- 不要以为 `sidebar_navigation` 为空就是配置错了 —— 先检查 `has_permission`。

## 8. 常见误区

| 误区 | 事实 |
|---|---|
| "`DASHBOARD_CALLBACK` 和 `GLOBAL_CALLBACK` 一样" | 前者只 index 页、签名 `(request, context)` 且**替换**返回值；后者每请求、签名 `(request)` 且**合并** |
| "注入进 context 就会显示" | 还要模板愿意渲染；`change_list.html` 不调 `block.super` 就是反例 |
| "`GLOBAL_CALLBACK` 可以是 lambda" | 只判 `isinstance(..., str)`，lambda 被忽略 |
| "匿名用户侧边栏为空是因为过滤掉了" | 是 `each_context` 里整体置 `[]`，条目本身还在 |
| "`extra_context` 是 Django 自带钩子" | `AdminSite` 上没有这个属性，纯鸭子类型 |
| "`each_context` 有缓存" | 每请求重算，无缓存 |

## 9. 熟练使用清单

- [ ] 能说出 39 个键里哪 8 个来自 Django、哪 29 个是 Unfold 新增、哪 2 个来自本工程的回调
- [ ] 能说出 `site_header` / `site_title` / `site_url` 是"共享键"，配成 `None` 会覆盖而非回退
- [ ] 能背出三种回调的签名与调用时机
- [ ] 能解释为什么匿名用户 `sidebar_navigation` 是 `[]`
- [ ] 能写一个自定义页面并让它拿到完整上下文
- [ ] 能区分"注入"与"渲染"，并举出本工程里的反例

## 10. 自测与独立任务

**自测**

1. `each_context` 里 `context.update(data)` 用的是 `data`，为什么不直接写进 `context`？
2. 如果 `GLOBAL_CALLBACK` 返回 `{"site_title": "劫持"}`，会发生什么？为什么？
3. `extra_context` 的签名是 `(context, request)`，为什么不是 `(request, context)`？

**独立任务**

写一个 `extra_context` 钩子，给你的 `UnfoldAdminSite` 子类注入 3 个变量：

- 当前进程的启动时间（只算一次）
- 当前请求的完整路径
- 当前用户的 `is_superuser`

要求不改 `config/settings.py`，在你的测试模块里用 `override_settings` 或子类验证。

**待验证 / 已补测**

- [x] `extra_context` 返回非 dict 时的行为 —— **已验证（预期的错误信息是错的）**
- [x] `GLOBAL_CALLBACK` 抛异常时是否影响整个后台 —— **已验证（预期的 500 是错的）**
- [x] `available_apps` 在 `index` 与 `changelist` 下的差异 —— **已验证（没有差异）**

三条的实测结果都与我在正文里写的"预期"不符，逐条订正如下。

### ① `extra_context` 返回非 dict

我的预期是"模板渲染时报 `Context must be a dict`"。**实际不是。**

```python
admin.site.extra_context = lambda ctx, req: 'NOT A DICT'
```

结果在 `django/contrib/admin/sites.py::login` 里就炸了：

```text
File ".../django/contrib/admin/sites.py", line 429, in login
    context = {
TypeError: 'str' object is not a mapping
```

原因：`login()` 拿到 `each_context()` 的返回值后，直接做

```python
context = {
    **self.each_context(request),      # ← 在这里解包
    "title": ...,
}
```

`**` 解包要求 mapping，字符串不是，所以**在视图层**就抛 `TypeError`，
根本走不到模板。

**结论**：`extra_context` 必须返回 dict，否则**首个 admin 请求直接 500**（`DEBUG=True`
时是调试页，`DEBUG=False` 时是 500 响应）。错误信息是
`TypeError: 'str' object is not a mapping`，不是 `Context must be a dict`。

### ② `GLOBAL_CALLBACK` 抛异常

我的预期是"500"。实际行为取决于调用位置，但有共同点：**异常会原样冒出来**。

```python
def boom(request): raise RuntimeError('callback boom')
settings.UNFOLD['GLOBAL_CALLBACK'] = '__main__.boom'
```

```text
File ".../unfold/sites.py", line ..., in each_context
    global_context = import_string(global_callback)(request)
RuntimeError: callback boom
```

`each_context` 里**没有 try/except**。所以：

- `DEBUG=True` → Django 调试页（500）
- `DEBUG=False` → 标准 500 响应
- **整个后台不可用**（不止出问题的那个页面，因为 `each_context` 每个请求都跑）

**结论**：`GLOBAL_CALLBACK` 是全站单点故障。里面不要做可能抛异常的事
（网络请求、外部服务调用、未保护的文件读取）。这个结论比"会是 500"更值得强调。

### ③ `available_apps` 在 index 与 changelist 下

我的预期是有差异。**实测三个路径返回完全一样**：

```text
/admin/                      -> [{'app_label': 'workshop', ...}, {'app_label': 'auth', ...}]
/admin/workshop/task/        -> 同上
/admin/workshop/comment/     -> 同上
```

`available_apps` 是 **list[dict]**，不是 app_label 列表。想看标签要写
`[a["app_label"] for a in available_apps]`。

原因：`AdminSite.each_context` 里调的是 `self.get_app_list(request)`，
而 `ModelAdmin` 没有为 changelist 覆盖 `available_apps`——
它只是用 `app_list` 渲染**侧边栏**，不改变变量本身。

**结论**：`available_apps` 在整个后台是同一个列表（受用户权限影响，不受当前路径影响）。
如果想做"当前 app 高亮"，要自己比较 `request.path`，不能靠这个变量。

（补测脚本：用 `RequestFactory` + `admin.site.each_context(request)`，
不要从 `response.context` 取——changelist 的 `TemplateResponse` 里
`available_apps` 可能不在顶层。）

## 下一讲

[第 05 讲：站点外观与主题系统](05-theme-appearance.md)。
从 `skeleton.html` 的 80 行出发，看 `colors` 如何变成 `--color-primary-500` 这样的 CSS 变量。