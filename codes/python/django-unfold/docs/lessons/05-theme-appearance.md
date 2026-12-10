# 第 05 讲：站点外观与主题系统

> 前置知识：CSS 自定义属性（`--var`）、`prefers-color-scheme`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`skeleton.html` 的 head/body 部分 + `utils.convert_color`；【暂缓】Alpine.js 的 `theme()` 组件实现。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. 后台页面最外层是哪个模板？它的结构是什么？
2. `UNFOLD["COLORS"]` 里的颜色是怎么变成 CSS 变量的？
3. 为什么写 `#4f46e5` 最后变成了 `rgb(79, 70, 229)`？
4. 深色模式、主题切换（light/dark/auto）是怎么实现的？
5. 自定义样式表（`STYLES`）应该在什么位置加载？

**不在本讲**：侧边栏结构（第 06 讲）、页签（第 07 讲）、登录页的完整定制（第 14 讲末尾）。

## 2. 模板层级：从 skeleton 到五层继承

```text
unfold/layouts/skeleton.html              ← 最底层：<html> / <head> / <body>
    ├── admin/base.html                   extends skeleton
    │     └── admin/base_site.html        extends base
    │           ├── admin/index.html
    │           ├── admin/change_list.html
    │           ├── admin/change_form.html
    │           ├── admin/login.html      extends unauthenticated
    │           └── （我们的自定义页）
    │
    └── unfold/layouts/unauthenticated.html
    └── unfold/layouts/base_simple.html
```

本工程实测的命中路径：

```text
admin/base.html            ...\site-packages\unfold\templates\admin\base.html
admin/base_site.html       ...\codes\python\django-unfold\templates\admin\base_site.html  ← 项目级覆盖
admin/index.html           ...\codes\python\django-unfold\templates\admin\index.html        ← 项目级覆盖
```

## 3. `skeleton.html` 的 head：主题色的注入点

`unfold/templates/unfold/layouts/skeleton.html` 的关键片段（前 80 行）：

```django
<!DOCTYPE html>
<html lang="{{ LANGUAGE_CODE }}" dir="{{ LANGUAGE_BIDI|yesno:"rtl,ltr,auto" }}"
      {% if theme %}class="{{ theme }}"{% endif %}
      x-data="theme({% if theme %}'{{ theme }}'{% endif %})"
      x-bind="themeBindings" x-cloak>
    <head>
        <title>{{ environment_title_prefix|default:"" }} {% block title %}{% endblock %}</title>

        <link href="{% static "unfold/fonts/inter/styles.css" %}" rel="stylesheet">
        <link href="{% static "unfold/fonts/material-symbols/styles.css" %}" rel="stylesheet">

        {% for style in styles %}
            <link href="{{ style }}" rel="stylesheet">
        {% endfor %}

        {% for favicon in site_favicons %}
            <link {% if favicon.rel %}rel="{{ favicon.rel }}"{% endif %} ...>
        {% endfor %}

        <link href="{% static 'unfold/css/styles.css' %}" rel="stylesheet">

        <script src="{% static 'unfold/js/alpine/alpine.anchor.js' %}" defer></script>
        ...（5 个 alpine 插件）
        <script src="{% static 'unfold/js/alpine/alpine.js' %}" defer></script>
        <script src="{% static 'unfold/js/htmx/htmx.js' %}"></script>
        <script src="{% static 'unfold/js/chart/chart.js' %}"></script>

        {% for script in scripts %}
            <script src="{{ script }}"></script>
        {% endfor %}

        {% block extrastyle %}{% endblock %}
        {% block extrahead %}{% endblock %}

        <script src="{% static 'unfold/js/app.js' %}"></script>
```

三个必须注意的顺序：

1. **`styles`（你的自定义 CSS）在 `unfold/css/styles.css` 之前加载**。
   这意味着你的样式优先级更低，需要更具体的选择器或 `!important` 才能覆盖 Unfold 的规则。
2. **`scripts`（你的自定义 JS）在 `app.js` 之前加载**。所以你在 `SCRIPTS` 里写的
   代码不能依赖 Unfold 的全局函数（还没定义）。
3. `{% block extrastyle %}` 和 `{% block extrahead %}` 在最后——这是给
   子模板（包括你的项目）插入资源的地方，优先级最高。

本工程利用了第 1 点：

```python
"STYLES": [lambda request: static("unfold_tutorial/css/tutorial.css")],
```

`static/unfold_tutorial/css/tutorial.css` 里用了 CSS 变量：

```css
.unfold-tutorial-banner {
    background-color: var(--color-primary-50, #eef2ff);
    border: 1px solid var(--color-primary-200, #c7d2fe);
    border-radius: var(--border-radius, 6px);
    color: var(--color-primary-800, #3730a3);
    padding: 0.5rem 0.75rem;
    font-size: 0.8125rem;
}
```

注意它用的是 `var(--color-primary-50)` 而不是硬编码颜色。**变量定义在 `<body>` 里**
（见下节），所以 `styles` 在 `<head>` 里加载也没关系 —— CSS 变量在文档树里是全局可见的。

## 4. 主题色：从配置到 CSS 变量

`skeleton.html` 的 `<body>` 开头：

```django
{% if colors %}
    <style id="unfold-theme-colors">
        :root {
            {% if border_radius %}
                --border-radius: {{ border_radius }};
            {% endif %}

            {% for name, weights in colors.items %}
                {% for weight, value in weights.items %}
                    --color-{{ name }}-{{ weight }}: {{ value }};
                {% endfor %}
            {% endfor %}
        }
    </style>
{% endif %}
```

所以 `UNFOLD["COLORS"]` 的 `{"primary": {"500": ...}}` 会渲染成：

```css
:root {
    --border-radius: 6px;
    --color-base-50: oklch(98.5% .002 247.839);
    ...
    --color-primary-500: rgb(79, 70, 229);
    --color-primary-600: rgb(67, 56, 202);
    ...
}
```

注意渲染出来的是 **`rgb(...)`** 而不是我们写的 `#4f46e5`。原因在 `convert_color`：

```python
# unfold/utils.py
def hex_to_rgb(hex_color):
    hex_color = hex_color.lstrip("#")
    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)
    return [r, g, b]


def hex_to_values(value):
    return ", ".join(str(item) for item in hex_to_rgb(value))


def convert_color(value):
    if value[0] == "#":
        return f"rgb({hex_to_values(value)})"          # ← HEX → rgb()
    elif value.startswith("rgb") or value.startswith("oklch"):
        return value                                    # ← 原样
    elif all(part.isdigit() for part in value.split()):
        return f"rgb({', '.join(value.split(' '))})"    # "255 0 0" → "rgb(255, 0, 0)"
    elif all(part.strip().isdigit() for part in value.split(",")):
        return f"rgb({', '.join(...)})"                 # "255, 0, 0" → 同上
    return value
```

### 4.1 为什么要转换

`--color-primary-500` 既要能用在 `background-color` 上，也要能用在
Tailwind 的透明度语法上，例如 `bg-primary-600/80`。现代 Tailwind 编译出的 CSS 是：

```css
.bg-primary-600\/80 {
    background-color: color-mix(in oklab, var(--color-primary-600) 80%, transparent);
}
```

`color-mix` 可以接受 `rgb()` 与 `oklch()`，但 `#hex` 的解析路径在不同浏览器上略有差异。
统一转成函数式颜色是更稳妥的写法。

### 4.2 混合写法的结果

本工程故意只写了两个 HEX 档位，其余保留默认的 `oklch`。实测：

```text
--color-primary-50:  oklch(97.7% .014 308.299)    ← 默认
--color-primary-400: oklch(71.4% .203 305.504)    ← 默认
--color-primary-500: rgb(79, 70, 229)             ← 我们写的
--color-primary-600: rgb(67, 56, 202)             ← 我们写的
--color-primary-950: oklch(29.1% .149 302.717)    ← 默认
```

**同一个色板里混用 oklch 与 rgb 是合法的**，浏览器不介意。但视觉上，
`oklch` 与 `rgb` 感知亮度不同，混用时中间档位会有轻微跳变。
如果你要换主色，建议把 11 个档位都写完（用 oklch 或者用工具生成完整梯度）。

## 5. 主题切换：`THEME` 与 Alpine

`<html>` 标签上：

```django
<html ... {% if theme %}class="{{ theme }}"{% endif %}
          x-data="theme({% if theme %}'{{ theme }}'{% endif %})"
          x-bind="themeBindings" x-cloak>
```

- `theme` 来自 `UNFOLD["THEME"]`，取值 `"dark"` / `"light"` / `"auto"` / `None`
- **不是 `None`** → 直接给 `<html>` 加 `class`，并禁用切换器（用户不能改）
- **是 `None`** → 交给 Alpine 的 `theme()` 组件，逻辑在 `unfold/js/app.js` 里

`theme()` 的典型行为（读 localStorage，回退到 `prefers-color-scheme`）：

```text
localStorage.adminTheme == 'dark'   → <html class="dark">
localStorage.adminTheme == 'light'  → <html class="light">
localStorage.adminTheme == 'auto'   → 跟随系统
```

本工程：

```python
"THEME": None,     # 交给用户切换，写入 localStorage
```

侧边栏底部的主题切换器（`unfold/helpers/theme_switch.html`）会写
`adminTheme` 这个 key。

### 5.1 `x-cloak` 的作用

`x-cloak` 属性配合 `unfold/css/styles.css` 里的 `[x-cloak] { display: none }`，
在 Alpine 初始化完成前隐藏元素，避免"先显示浅色再闪一下变深色"。
观察本工程渲染的 HTML：

```html
<html lang="zh-hans" dir="ltr" x-data="theme()" x-bind="themeBindings" x-cloak>
```

注意 `theme()` 的括号里是空的（因为 `THEME` 是 `None`）。

## 6. 其他外观配置

### 6.1 `BORDER_RADIUS`

```css
--border-radius: 6px;
```

默认值在 `CONFIG_DEFAULTS` 里**没有**（第 03 讲讲过），不写就是 `None`，
渲染时 `{% if border_radius %}` 为假，变量不出现，CSS 回退到
`unfold/css/styles.css` 没有声明 `--border-radius`；所有圆角用
`var(--border-radius, 6px)`，所以未配置时回退到 **6px**。

本工程写 `"6px"`，所以渲染出 `--border-radius: 6px`。

### 6.2 `SITE_SYMBOL` / `SITE_ICON` / `SITE_LOGO`

三个不同的东西：

| 配置 | 渲染位置 | 形态 |
|---|---|---|
| `SITE_SYMBOL` | 侧边栏顶部 38×38 的主色方块里 | Material Symbols 的**符号名**（如 `"school"`） |
| `SITE_ICON` | 侧边栏顶部，替代 `SITE_SYMBOL` 的方块 | 图片 URL（可 `{"light":..., "dark":...}`）；**不是 favicon** |
| `SITE_LOGO` | 侧边栏顶部，替代 symbol | 图片 URL（同上） |

本工程：

```python
"SITE_SYMBOL": "school",   # 不需要任何静态资源
"SITE_ICON": None,
"SITE_LOGO": None,
```

渲染结果（实测 HTML）：

```html
<span class="bg-primary-600 flex h-[38px] items-center justify-center rounded-default shrink-0 text-white text-xs w-[38px]">
    <span class="material-symbols-outlined md-18">school</span>
</span>
```

**为什么选 `SITE_SYMBOL` 而不是 `SITE_ICON`**：符号名走 Unfold 自带的
Material Symbols 字体（`static/unfold/fonts/material-symbols/`），不需要任何
图片文件。教程工程追求"零二进制资源"，所以用符号名。

### 6.3 `SITE_DROPDOWN`

侧边栏顶部站点名右侧的下拉菜单。本工程（纯后台，没有前台页面）：

```python
"SITE_DROPDOWN": [
    {"icon": "monitoring", "title": _("统计报表"), "link": "/admin/report/"},
    {"icon": "description", "title": _("Django 文档"), "link": "https://..."},
],
```

会被 `_get_site_dropdown_items` 转成 `DropdownItem` dataclass 列表：

```python
@dataclass
class DropdownItem:
    title: "StrOrPromise"
    link: str
    icon: str | None
    attrs: dict | None
```

实测渲染的 HTML（片段）：

```html
<a href="/admin/report/" class="flex flex-row items-center gap-3 ...">
    <span class="material-symbols-outlined">monitoring</span>
    <span class="grow truncate">统计报表</span>
</a>
```

注意：有 `SITE_DROPDOWN` 时，站点名**不再**是链接（`site_branding.html` 里的
`{% if site_dropdown %}` 分支）。

### 6.4 `SITE_URL`：本工程置空的一处细节

`SITE_URL` 只被两个模板读取，且都是 `{% if site_url %}`：

| 模板 | 渲染内容 |
|---|---|
| `unfold/helpers/unauthenticated_header.html` | 登录页左上角的 "Return to site" |
| `unfold/helpers/account_links.html` | 用户下拉里的 "View site" |

它们的语义都是"回到前台站点"。**本工程是纯后台项目，没有前台**，所以：

```python
"SITE_URL": None,
```

效果：两个链接整块不渲染，而不是渲染出指向 `/` 的死链。实测：

```text
登录页 "Return to site": False
后台   "View site"     : False
```

如果把 `SITE_URL` 保留成 `"/"`，用户点 "View site" 会被 302 弹回 `/admin/` ——
形式上没错，但体验上是个"点了没反应"的按钮。

### 6.5 `ACCOUNT.navigation` 的一个连带副作用

```python
"ACCOUNT": {"navigation": [{"title": ..., "link": ...}]},
```

`account_links.html` 的结构是 **if / else**：

```django
{% if account_links %}
    {% for link in account_links %}...{% endfor %}
{% else %}
    {% if user.has_usable_password %}
        <a href="{% url 'admin:password_change' %}">Change password</a>
    {% endif %}
{% endif %}
```

也就是说：**`ACCOUNT.navigation` 一旦非空，默认的"修改密码"链接就消失了**。

本工程的配置里因此显式补回来：

```python
"ACCOUNT": {
    "navigation": [
        {"title": _("统计报表"), "link": "/admin/report/"},
        {"title": _("修改密码"), "link": "/admin/password_change/"},
    ],
},
```

本工程测试固定了这一点（`test_backend_only.py`）：

```python
def test_account_links_render_instead(self):
    html = self.get_html("/admin/")
    self.assertIn("/admin/report/", html)
    self.assertIn("/admin/password_change/", html)
```

### 6.6 `SHOW_*` 系列开关

| 键 | 默认 | 效果 |
|---|---|---|
| `SHOW_HISTORY` | `True` | changelist / changeform 上的"历史"按钮 |
| `SHOW_VIEW_ON_SITE` | `True` | "在站点上查看"按钮 |
| `SHOW_BACK_BUTTON` | `False` | changeform 头部返回按钮 |
| `SHOW_LANGUAGES` | `False` | 语言切换器 |
| `SHOW_UI_WARNINGS` | `False` | 表单页的 UI 警告（如 autocomplete 字段配置不当） |

本工程打开大部分开关（`SHOW_UI_WARNINGS` 与 `SHOW_LANGUAGES` 为 `False`），
为了演示它们的样子。

## 7. 登录页的外观

`admin/login.html` 继承 `unfold/layouts/unauthenticated.html`：

```django
{% extends 'unfold/layouts/unauthenticated.html' %}

{% block content %}
    {% include "unfold/helpers/unauthenticated_title.html" with title=site_title|default:_('Django site admin') ... %}
    ...
    {% include "unfold/helpers/field.html" with field=form.username %}
    {% include "unfold/helpers/field.html" with field=form.password %}
    ...
{% endblock %}
```

`unauthenticated.html` 的布局是一个两栏 flex：

```django
<div id="page" class="bg-white flex min-h-screen">
    <div class="flex grow items-center justify-center">
        <div class="w-full sm:w-96">{% block content %}{% endblock %}</div>
        {% include "unfold/helpers/unauthenticated_header.html" %}
    </div>
    {% if login_image %}
        <div class="bg-cover grow hidden max-w-3xl xl:max-w-4xl xl:block"
             style="background-image: url('{{ login_image }}')"></div>
    {% endif %}
</div>
```

所以 `UNFOLD["LOGIN"]["image"]` 只是在右侧加一张背景图。本工程留空，
登录页是居中的单卡片。

**重要**：`login.html` 只渲染 `form.username` 和 `form.password` **两个字段**。
即使你在 `LOGIN.form` 指向的自定义表单里加了第三个字段，也不会自动出现。
第 14 讲会实测这一点并给出解法。

## 8. 可重复实验

### 8.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_config --noinput
# Ran 18 tests ... OK
```

其中外观相关的：

```text
test_hex_is_converted_to_rgb           # #4f46e5 → rgb(79, 70, 229)
test_oklch_passthrough                 # oklch 原样
test_rgb_passthrough                   # rgb 原样
test_space_separated_digits            # "255 0 0" → "rgb(255, 0, 0)"
test_comma_separated_digits            # "255, 0, 0" → "rgb(255, 0, 0)"
test_hex_to_values_uses_comma          # hex_to_values 用 ", " 连接
test_admin_site_colors_are_converted   # _get_colors 逐档转换
```

以及渲染层面的：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
html = Client().get('/admin/login/').content.decode()
import re
i = html.find('unfold-theme-colors')
print(html[html.find('--color-primary-500'):][:40])
print('--border-radius 出现:', '--border-radius: 6px' in html)
print('SITE_SYMBOL 渲染(login):', 'school' in html)
"
```

实际输出：

```text
--color-primary-500: rgb(79, 70, 229);
--border-radius 出现: True
SITE_SYMBOL 渲染(login): False
```

`SITE_SYMBOL` 只在登录后的侧边栏导航头（`navigation_header.html`）里渲染；
登录页走 `unauthenticated.html`，没有侧边栏，所以这里是 `False`。
要验证它，请求 `/admin/`（登录后）或单独渲染 `unfold/helpers/site_icon.html`。

### 8.2 学习者在隔离环境验证

**实验 A：完整色板生成**

把 `UNFOLD["COLORS"]["primary"]` 的 11 个档位全部写成 HEX，然后：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
colors = admin.site.each_context(r)['colors']
for k, v in sorted(colors['primary'].items(), key=lambda x: int(x[0])):
    print(f'  --color-primary-{k}: {v}')
"
```

观察全部变成 `rgb(...)`。

**实验 B：`THEME` 强制深色**

把 `"THEME": "dark"` 后访问后台，观察：

- `<html class="dark">`
- 主题切换器消失（因为 `skeleton.html` 只在 `theme` 为空时渲染切换器）

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client, override_settings
with override_settings(UNFOLD={'THEME': 'dark'}):
    html = Client().get('/admin/login/').content.decode()
    print('html 有 class=dark:', 'class=\"dark\"' in html)
    print('theme() 带参数:', \"theme('dark')\" in html)
"
```

**实验 C：`BORDER_RADIUS` 不写会怎样**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client, override_settings
with override_settings(UNFOLD={'BORDER_RADIUS': None}):
    html = Client().get('/admin/login/').content.decode()
    print('--border-radius 出现:', '--border-radius' in html)   # False
"
```

**实验 D：`STYLES` 的加载顺序**

查渲染的 HTML 里两个 `<link>` 的先后：

```bash
PYTHONUTF8=1 "$PY" -c "
import os, re
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
html = Client().get('/admin/login/').content.decode()
links = re.findall(r'<link href=\"([^\"]*)\" rel=\"stylesheet\">', html)
for i, l in enumerate(links): print(i, l)
"
```

预期 `unfold_tutorial/css/tutorial.css` 在 `unfold/css/styles.css` **之前**。

**实验 E：`SITE_URL` 置空后的两处变化（6.4 节）**

⚠ 用 `override_settings(UNFOLD={...})` 会把整个 `UNFOLD` **替换**成你给的那一小块，
`SITE_VIEWS` 等一系列键会丢失。只改一个键时，直接改 `settings.UNFOLD` 更安全：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.conf import settings

print('SITE_URL =', settings.UNFOLD['SITE_URL'])
print('登录页 Return to site:',
      'Return to site' in Client().get('/admin/login/').content.decode())

original = settings.UNFOLD['SITE_URL']
settings.UNFOLD['SITE_URL'] = '/'
try:
    print('改成 / 之后 Return to site:',
          'Return to site' in Client().get('/admin/login/').content.decode())
finally:
    settings.UNFOLD['SITE_URL'] = original
"
```

预期：

```text
SITE_URL = None
登录页 Return to site: False
改成 / 之后 Return to site: True
```

**说明**：`get_config()` 每次调用都重新合并（第 03 讲讲过的"无缓存"），
所以直接改 `settings.UNFOLD` 会立即生效——这正是实验能成立的原因。

**实验 F：`ACCOUNT.navigation` 挤掉"修改密码"（6.5 节）**

不要用 `override_settings(UNFOLD={...})` 做这个实验 —— 那会把整个 `UNFOLD`
**替换**成你给的那一小块，`SITE_VIEWS` / `SIDEBAR` / `TABS` 全部丢失，
反查 `admin:workshop_report` 会直接 `NoReverseMatch`（这也是个值得知道的陷阱）。

更安全的做法是用 `get_config` 的合并语义，只改 `ACCOUNT` 一处：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.conf import settings
from django.contrib.auth import get_user_model

c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())

# 当前配置：ACCOUNT.navigation 非空
html = c.get('/admin/').content.decode()
print('ACCOUNT 非空 → 我们补的修改密码链接:', '/admin/password_change/' in html)

# 模拟\"navigation 为空\"：直接改 settings.UNFOLD 的深层 dict 再还原
original = settings.UNFOLD['ACCOUNT']['navigation']
settings.UNFOLD['ACCOUNT']['navigation'] = []
try:
    html2 = c.get('/admin/').content.decode()
    print('ACCOUNT 为空 → 默认 Change password 出现:', '/admin/password_change/' in html2)
finally:
    settings.UNFOLD['ACCOUNT']['navigation'] = original
"
```

预期两行都是 `True`。差别在于**谁**提供了这个链接：

- `ACCOUNT` 非空 → 我们的 `"修改密码"` 项（`/admin/password_change/` 字面量）
- `ACCOUNT` 为空 → Unfold 模板里的 `{% url 'admin:password_change' %}`

**结论**：一旦配置了 `ACCOUNT.navigation`，就等于接管了整个用户菜单，
默认的"修改密码"必须自己补回来。

### 8.3 不要做的事

- 不要指望 `STYLES` 里的 CSS 能覆盖 Unfold 的规则：它在前面加载，优先级更低。
  要么用更具体的选择器，要么用 `{% block extrastyle %}`。
- 不要混用 `SITE_ICON` 的 `light` 与 `dark` 只给一半（第 03 讲讲过的静默返回 `None`）。
- 不要在 `THEME` 设了固定值时还期待切换器出现。
- 不要在纯后台项目里把 `SITE_URL` 留成 `"/"`：那两个链接点了会被弹回 `/admin/`。
- 不要在 `ACCOUNT.navigation` 非空时忘记补回"修改密码"入口。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "`COLORS` 写 HEX 会原样输出" | `convert_color` 会转成 `rgb(...)` |
| "混用 oklch 和 rgb 会报错" | 合法，但感知亮度有差异 |
| "`STYLES` 后加载，能覆盖一切" | 实际在 `unfold/css/styles.css` **之前** |
| "`THEME` 设成 dark 也能让用户切回 light" | 设了固定值就禁用切换器 |
| "`SITE_ICON` 和 `SITE_SYMBOL` 是一回事" | 前者是图片 URL，后者是 Material Symbols 符号名 |
| "`LOGIN.image` 是必填" | 可选，不填就是单卡片布局 |
| "`SITE_URL` 只是配置项，不填也没影响" | 它会决定登录页 "Return to site" 与用户下拉 "View site" 是否渲染 |
| "`ACCOUNT.navigation` 是**追加**到默认链接后面" | 是 **if/else 替换**，非空时默认的"修改密码"消失 |

## 10. 熟练使用清单

- [ ] 能画出 skeleton → base → base_site → 具体页的五层继承
- [ ] 能说出 `convert_color` 的四个分支
- [ ] 知道 `STYLES` / `SCRIPTS` 相对于 Unfold 自身资源的加载顺序
- [ ] 能区分 `SITE_SYMBOL` / `SITE_ICON` / `SITE_LOGO`
- [ ] 能说出 `THEME` 三取值的效果
- [ ] 知道登录页只渲染 username + password 两个字段
- [ ] 知道 `SITE_URL` 控制哪两个链接
- [ ] 知道 `ACCOUNT.navigation` 非空会挤掉默认的"修改密码"

## 11. 自测与独立任务

**自测**

1. 为什么 `--color-primary-500` 会被转成 `rgb()` 而不是保留 HEX？请从
   Tailwind 的 `color-mix` 用法角度解释。
2. `--border-radius` 不写时，CSS 从哪里拿到圆角值？
3. `<html>` 上 `x-cloak` 解决了什么问题？如果去掉会怎样？

**独立任务**

做一个"品牌化"练习，不改任何 Python 代码，只通过 `UNFOLD` 配置完成：

1. 把主色换成一套你自己生成的完整 11 档色板（用 oklch 或 hex 都行）；
2. 圆角改成 `0px`（方形风格）；
3. 强制浅色主题；
4. 加一个自定义 CSS，把 `.unfold-tutorial-banner` 的背景改成你的主色 100 号档位。

要求：用 `var(--color-primary-100)` 而不是硬编码，并验证变量确实生效。

**待验证 / 已补测**

- [ ] `oklch` 色板在旧版浏览器的降级表现 —— **需要真实浏览器，无法在此验证**
- [x] `SCRIPTS` 早期加载能做什么 —— **已验证（顺序确认）**
- [x] `SITE_FAVICONS` 的 `href` 传 lambda vs 静态字符串 —— **已验证（结果相同）**

### ① `SCRIPTS` 的加载位置

```bash
PYTHONUTF8=1 "$PY" -c "
import os, re
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.conf import settings
settings.UNFOLD['SCRIPTS'] = [lambda r: '/static/my-probe.js']
try:
    h = Client().get('/admin/login/').content.decode()
    print([x.split('/')[-1] for x in re.findall(r'<script src=\"([^\"]+)\"', h)])
finally:
    settings.UNFOLD['SCRIPTS'] = []
"
```

实际输出：

```text
['alpine.anchor.js', 'alpine.persist.js', 'alpine.sort.js', 'alpine.focus.js',
 'alpine.resize.js', 'alpine.js', 'htmx.js', 'chart.js', 'my-probe.js', 'app.js']
```

**结论**：`SCRIPTS` 的 **DOM 顺序**在 Alpine/HTMX/Chart 之后、`app.js` 之前。
但 Alpine 的 6 个脚本都带 `defer`，`SCRIPTS` 是同步脚本；按 HTML 规范，
同步脚本先执行，`defer` 脚本在文档解析完后才执行。所以：

| 你能用 | 你不能用 |
|---|---|
| `window.htmx`、`window.Chart`（同步脚本已执行） | `window.Alpine`（`defer`，此时还未执行） |
| `document.addEventListener('alpine:init', ...)` | 直接调用 `Alpine.directive()` / `app.js` 的全局函数 |

所以 `SCRIPTS` 适合：注入第三方库、注册 `alpine:init` 监听、打点；
**不适合**在脚本里直接使用 `window.Alpine` 或 Unfold 的 JS API。

### ② `SITE_FAVICONS` 的两种写法

```text
lambda  href: lambda r: '/static/x.svg'  -> <link rel="icon" href="/static/x.svg"  >
静态串  href: '/static/y.svg'            -> <link rel="icon" href="/static/y.svg"  >
```

**渲染结果完全相同**。原因：`_get_favicons` 对 `href` 统一走 `_get_value`，
它先尝试 `import_string`，失败后退回原字符串（第 03 讲第 4 节的语义）。
两种写法只有"能否按请求动态计算 URL"这一处差别。

### ③ oklch 的浏览器降级（未验证）

这一条**无法在当前环境验证**（需要一个不支持 `oklch()` 的浏览器）。
已知事实：`convert_color` 会把 HEX 转成 `rgb()`，但**默认色板里的值全是 `oklch()`**
（本机 `CONFIG_DEFAULTS["COLORS"]` 实测 11 个档位均为 oklch）。
所以如果你的目标浏览器不支持 oklch，需要把 11 个档位**全部**改写成
`rgb()`/HEX，只改几个档位会让其余档位失效。

## 下一讲

[第 06 讲：侧边栏 SIDEBAR](06-sidebar.md)。
从 `get_sidebar_list` 的 340 行代码出发，看导航项如何变成带徽章、权限、折叠的菜单。