# 第 03 讲：UNFOLD 配置字典与 `get_config` 的深度合并

> 前置知识：Python dict、`getattr(settings, ...)`、Django settings 的惰性。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`unfold/settings.py` 全文 137 行；【机制精读】`_get_value` 的字符串解析。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. `UNFOLD` 字典里**到底能写哪些键**？默认值从哪来？
2. 为什么只写 `COLORS.primary.500` 一个档位，其余 10 个档位还在？
3. 配置值是字符串、lambda、还是静态值时，分别怎么被解析？
4. 哪些键是 Unfold 会读但**默认表里没有**的？
5. 为什么 `UNFOLD["LOGIN"]["form"]` 改了不生效，而 `UNFOLD["SITE_TITLE"]` 改了立刻生效？

**不在本讲**：每个键在模板里的具体效果（第 04、05 讲）、SIDEBAR 与 TABS 的结构细节（第 06、07 讲）。

## 2. 源码：`CONFIG_DEFAULTS` 的 31 个顶层键

`site-packages/unfold/settings.py` 的 `CONFIG_DEFAULTS` 共有 **31** 个键：

```text
ACCOUNT          COLORS           COMMAND          DASHBOARD_CALLBACK
ENVIRONMENT      ENVIRONMENT_TITLE_PREFIX          FORMS
GLOBAL_CALLBACK  LANGUAGES        LANGUAGE_FLAGS   LOGIN
SCRIPTS          SHOW_BACK_BUTTON SHOW_HISTORY     SHOW_LANGUAGES
SHOW_UI_WARNINGS SHOW_VIEW_ON_SITE                 SIDEBAR
SITE_DROPDOWN    SITE_FAVICONS    SITE_HEADER      SITE_ICON
SITE_LOGO        SITE_SUBHEADER   SITE_SYMBOL      SITE_TITLE
SITE_URL         SITE_VERSION     SITE_VIEWS       STYLES
TABS
```

但 `unfold/sites.py` 里 `_get_config(...)` 实际会读的字面量键是 **21 个**
（直接单行 grep 会得到 20，因为 `ENVIRONMENT_TITLE_PREFIX` 跨行书写），
其中有两个**不在**默认表里：

```bash
SP="$(PYTHONUTF8=1 "$PY" -c 'import unfold, os; print(os.path.dirname(unfold.__file__))')"
grep -oE '_get_config\("[A-Z_]+"' "$SP/sites.py" | sort -u
```

```text
...（19 个在上面的清单里）
_get_config("BORDER_RADIUS"     ← 不在 CONFIG_DEFAULTS
_get_config("THEME"             ← 不在 CONFIG_DEFAULTS
```

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.settings import get_config, CONFIG_DEFAULTS
cfg = get_config()
print('UNFOLD 里有但默认没有:', sorted(set(cfg) - set(CONFIG_DEFAULTS)))
print('默认有但 UNFOLD 没有:', sorted(set(CONFIG_DEFAULTS) - set(cfg)))
"
```

```text
UNFOLD 里有但默认没有: ['BORDER_RADIUS', 'THEME']
默认有但 UNFOLD 没有: []
```

**结论**：`get_config` 是"默认值 + 你的覆盖"的并集，你**可以**写默认表里没有的键，
它们会被原样保留。`THEME` 和 `BORDER_RADIUS` 就属于这种"文档里有、默认表里没有"的键。

## 3. `get_config` 的合并算法

```python
def get_config(settings_name: str | None = None) -> dict[str, Any]:
    if settings_name is None:
        settings_name = "UNFOLD"

    def merge_dicts(dict1, dict2):
        result = dict1.copy()

        for key, value in dict2.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                result[key] = merge_dicts(result[key], value)   # ← 递归
            else:
                result[key] = value                              # ← 直接覆盖

        return result

    return merge_dicts(CONFIG_DEFAULTS, getattr(settings, settings_name, {}))
```

三条规则：

1. **两边都是 dict → 递归合并**（这是"只改一个颜色档位"能工作的原因）
2. **否则直接覆盖**（list、str、int、callable 都是整体替换，**不合并**）
3. **左边的 `dict1` 先 `copy()`**：这只保护**顶层**，未覆盖的嵌套 dict 仍与
   `CONFIG_DEFAULTS` 共享。实测 `get_config()["COLORS"]["base"] is
   CONFIG_DEFAULTS["COLORS"]["base"]` 为 `True`；修改它会影响后续 `get_config()`。
   所以不要原地修改返回值里的嵌套 dict，需要时先 `deepcopy`。

### 3.1 规则 1 的证据：颜色档位

本工程 `config/settings.py` 只写了两个档位：

```python
"COLORS": {
    "primary": {
        "500": "#4f46e5",
        "600": "#4338ca",
    },
},
```

合并后实测：

```text
COLORS.primary 档位: ['50','100','200','300','400','500','600','700','800','900','950']
primary.500 = #4f46e5                     ← 我们写的
primary.600 = #4338ca                     ← 我们写的
primary.50  = oklch(97.7% .014 308.299)   ← 默认值，被保留
primary.400 = oklch(71.4% .203 305.504)   ← 默认值，被保留
```

本工程测试把这条固定下来：

```python
def test_partial_color_override_keeps_other_shades(self):
    with override_settings(UNFOLD={"COLORS": {"primary": {"500": "#ff0000"}}}):
        config = get_config()

    self.assertEqual(config["COLORS"]["primary"]["500"], "#ff0000")
    self.assertEqual(
        config["COLORS"]["primary"]["50"], CONFIG_DEFAULTS["COLORS"]["primary"]["50"]
    )
    self.assertEqual(
        config["COLORS"]["base"]["500"], CONFIG_DEFAULTS["COLORS"]["base"]["500"]
    )
```

### 3.2 规则 2 的证据：`SIDEBAR.navigation` 是整体替换

```python
def test_nested_sidebar_defaults_survive_partial_override(self):
    with override_settings(UNFOLD={"SIDEBAR": {"navigation": [{"title": "X", "items": []}]}}):
        config = get_config()

    self.assertFalse(config["SIDEBAR"]["show_search"])        # 默认值保留
    self.assertEqual(len(config["SIDEBAR"]["navigation"]), 1) # 我们写的列表，整体替换
```

注意 `show_search`（默认 `False`）和 `navigation`（被替换）**同时**出现在结果里。
这就是"嵌套一层合并、list 不合并"的组合效果。

如果 `SIDEBAR` 写成 `"SIDEBAR": "something"`（不是 dict），那么整个 `SIDEBAR`
被替换成字符串，后续 `sidebar_config.get("show_search")` 会 AttributeError。

### 3.3 最容易踩的合并陷阱

```python
UNFOLD = {
    "SIDEBAR": {
        "navigation": [...],      # 只写 navigation
    },
}
```

**正确**：`show_search` / `show_all_applications` 保留默认。

```python
UNFOLD = {
    "SIDEBAR": {
        "show_search": True,
        "navigation": [...],
    },
    # 忘了 show_all_applications
}
```

同样正确，默认值 `False` 会补上。

但如果你的项目里有**两处**都写 `UNFOLD`（比如 `settings.py` 和 `settings_prod.py`），
后者用 `dict.update()` 而不是 `get_config` 的方式合并，就会整体替换掉 `SIDEBAR`。
**Unfold 的合并只在 `get_config` 内部**，`settings` 层的覆盖仍然是 Python 语义。

## 4. `_get_value`：一个值可能是三种东西

`sites.py` 里的核心解析函数：

```python
def _get_value(self, value, *args):
    if value is None:
        return None

    if isinstance(value, str):
        try:
            callback = import_string(value)     # ← 尝试当成点分路径
            return callback(*args)
        except (ImportError, ValueError):
            pass                                # ← 失败就当成普通字符串

        return value

    if isinstance(value, Callable):
        return value(*args)                     # ← lambda / 函数

    return value                                # ← 静态值
```

所以任何一个配置值都可以是：

| 形态 | 例子 | 解析结果 |
|---|---|---|
| `None` | `"SITE_ICON": None` | `None` |
| 静态值 | `"SITE_TITLE": "我的后台"` | `"我的后台"` |
| lambda | `"SITE_URL": lambda request: static(...)` | 调用 `lambda(request)` |
| 点分路径 | `"ENVIRONMENT": "app.cb.environment_callback"` | `import_string` 后调用 |
| **看起来像点分路径但导入失败的字符串** | `"SITE_TITLE": "app.title"` | **原样返回** `"app.title"` |

最后一行是陷阱：一个想显示 `"app.title"` 的标题，如果恰好有同名模块且**可调用**，
就会被当成回调执行，返回值可能不是字符串。

### 4.1 `*args` 是什么

`_get_value(value, *args)` 的 `args` 由调用方决定。在 `each_context` 里传的是
`request`：

```python
"site_title": self._get_config("SITE_TITLE", request),
```

所以 lambda 的签名应该是 `lambda request: ...`（或者用 `lambda _: ...` 忽略它）。

例外：`SITE_VIEWS` 的解析用的是 `self._get_config("SITE_VIEWS")`，**不传 request**。
本工程的 `SITE_VIEWS` 是静态列表，所以没问题；如果你写成 `lambda request: [...]`，
这里会抛 `TypeError: missing 1 required positional argument`。

## 5. 解析时机：三类不同的读取方式

`each_context` 里对不同的键用了不同的读取器：

| 读取器 | 处理的键 | 特点 |
|---|---|---|
| `_get_config(key, request)` | 大部分标量键 | 先取出整块配置，再 `_get_value` |
| `_get_list(key, request)` | `STYLES`、`SCRIPTS` | 要求是 **list**，逐项 `_get_value` |
| `_get_theme_images(key, request)` | `SITE_ICON`、`SITE_LOGO` | 若是 dict 且同时有 `light`/`dark` → 返回双图 dict；dict 缺少任一 → 返回 `None`；否则返回单值 |
| `_get_colors(key, request)` | `COLORS` | 逐档调用 `convert_color()` |
| `_get_favicons(key, request)` | `SITE_FAVICONS` | 转成 `Favicon` dataclass 列表 |
| `_get_site_dropdown_items(key, request)` | `SITE_DROPDOWN` | 转成 `DropdownItem` dataclass 列表 |

`_get_list` 有个特殊行为：

```python
def _get_list(self, key, *args):
    items = get_config(self.settings_name)[key]     # ← 注意：不走 _get_config
    if isinstance(items, list):
        return [self._get_value(item, *args) for item in items]
    return []
```

它**直接读 `get_config()[key]`**，不判真值。所以 `"STYLES": None` 会让它返回 `[]`
（不是报错），但 `"STYLES": "a.css"` 也返回 `[]`（因为不是 list）。
本工程写的是 `"STYLES": [lambda request: static(...)]`，正确。

### 5.1 `SITE_ICON` / `SITE_LOGO` 的 dict 规则

```python
def _get_theme_images(self, key, *args):
    images = self._get_config(key, *args)
    if isinstance(images, dict):
        if "light" in images and "dark" in images:
            return {"light": ..., "dark": ...}
        return None        # ← 只有 light 或只有 dark → 返回 None，不报错！
    return images
```

两个坑：

1. 只给 `light` 不给 `dark` → 图标**静默消失**（返回 `None`）。
2. `SITE_ICON` 和 `SITE_LOGO` 的尺寸建议不同：图标 32px 高、logo 也是 32px 高。
   这只在文档里有提示，代码不校验。

## 6. 配置读取的三个不同时机

这是本讲最实用的部分：

| 时机 | 键 | 说明 |
|---|---|---|
| **进程启动时一次** | `LOGIN.form` | `UnfoldAdminSite.__init__` 里读，改完必须重启 |
| **每个请求** | 绝大多数键 | `each_context` 每请求跑一次，`override_settings` 会生效 |
| **请求 + 事件时** | `permission` / `badge` / `link` 回调 | 侧边栏每个条目、每个请求都调一次 |

验证第 1 条：

```python
from django.test import override_settings
from django.contrib import admin

# 进程启动时已实例化，login_form 已绑定
print(admin.site.login_form)   # <class 'accounts.forms.TutorialAdminLoginForm'>

with override_settings(UNFOLD={"LOGIN": {"form": None}}):
    # admin.site.login_form 仍然是 TutorialAdminLoginForm —— 不会变
    print(admin.site.login_form)
```

验证第 2 条：

```python
with override_settings(UNFOLD={"SITE_TITLE": "临时标题"}):
    request = RequestFactory().get("/admin/")
    request.user = AnonymousUser()
    print(admin.site.each_context(request)["site_title"])   # '临时标题'
```

本工程测试里，所有 `ConfigMergeTests` 都依赖第 2 条（`get_config` 无缓存）。

## 7. 本工程的配置结构

`config/settings.py` 的 `UNFOLD` 字典按主题分块，每块带 `# [讲 NN]` 注释：

```python
UNFOLD = {
    # --- 站点标识 [讲 05] ---
    "SITE_TITLE": "Unfold 教程后台",
    "SITE_HEADER": "Django Unfold 学习工程",
    ...
    # --- 主题 [讲 05] ---
    "THEME": None,              # 注意：默认表里没有这个键
    "BORDER_RADIUS": "6px",     # 同上
    "COLORS": {"primary": {"500": ..., "600": ...}},
    # --- 回调 [讲 19] ---
    "DASHBOARD_CALLBACK": "workshop.dashboard.dashboard_callback",
    ...
}
```

一个**必须注意**的写法：

```python
# ❌ 会抛 AppRegistryNotReady
"link": reverse_lazy("admin:workshop_task_changelist") + "?is_done__exact=1",

# ✅ 正确
"link": lambda request: reverse_lazy("admin:workshop_task_changelist")
        + "?is_done__exact=1",
```

原因：`reverse_lazy` 返回的是惰性代理，`__add__` 会**立刻**触发反查。
而 `config/settings.py` 在 `apps.populate()` 之前就被导入，此时 URL 还没配好，
会抛 `AppRegistryNotReady: Apps aren't loaded yet`。

作者在本工程里踩过这个坑，`config/settings.py` 的 TABS 注释里保留了完整说明。

## 8. 可重复实验

### 8.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_config --noinput
# Ran 18 tests ... OK
```

覆盖的点：

```text
test_defaults_present_when_unfold_empty
test_partial_color_override_keeps_other_shades
test_nested_sidebar_defaults_survive_partial_override
test_non_dict_value_replaces_wholesale
test_hex_is_converted_to_rgb
test_oklch_passthrough
test_rgb_passthrough
test_space_separated_digits
test_comma_separated_digits
test_hex_to_values_uses_comma
test_admin_site_colors_are_converted
test_core_keys_present
test_site_title_not_the_django_default
test_styles_lambda_is_resolved_to_url
test_sidebar_navigation_empty_for_anonymous
test_global_callback_injects_context
test_environment_callback_returns_pair
test_environment_title_prefix
```

### 8.2 学习者在隔离环境验证

**实验 A：打印合并结果**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.settings import get_config, CONFIG_DEFAULTS
import json
cfg = get_config()
print('顶层键数:', len(cfg), '默认键数:', len(CONFIG_DEFAULTS))
print(json.dumps(cfg['COLORS']['primary'], ensure_ascii=False, indent=2))
"
```

预期：`33` 与 `31`，且 `primary` 有 11 个档位（你只写了 2 个）。

**实验 B：验证读取时机**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import override_settings
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory

print('启动时 login_form:', admin.site.login_form.__name__)

with override_settings(UNFOLD={'LOGIN': {'form': None}}):
    print('改后 login_form  :', admin.site.login_form.__name__)   # 不变

with override_settings(UNFOLD={'SITE_TITLE': '临时标题'}):
    r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
    print('改后 site_title  :', admin.site.each_context(r)['site_title'])  # 变了
"
```

**实验 C：故意写错类型**

把 `UNFOLD["STYLES"]` 改成 `"a.css"`（字符串而不是列表），然后：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import override_settings
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
with override_settings(UNFOLD={'STYLES': 'a.css'}):
    r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
    print('styles =', admin.site.each_context(r)['styles'])
"
# styles = []    ← 不报错，静默丢弃
```

这个实验说明：**类型写错不会报错，只会静默失效**。这是第三类坑。

### 8.3 不要做的事

- 不要在 `settings.py` 之外用 `dict.update` 合并 `UNFOLD`：那会退化成浅覆盖。
- 不要把 `SITE_ICON` 写成 `{"light": ...}` 只有一半：会静默消失。
- 不要在 settings 层用 `reverse_lazy(...) + "..."`：会在导入期炸。
- 不要指望 `override_settings(UNFOLD=...)` 能改变 `LOGIN.form`。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "`UNFOLD` 只能写 `CONFIG_DEFAULTS` 里的键" | 可以写任意键，会被原样保留（`THEME`、`BORDER_RADIUS` 就是这样） |
| "list 也会递归合并" | 只有 dict 递归，list/str/int/callable 都是整体替换 |
| "改 `LOGIN.form` 重启不用" | 必须重启，它在 `__init__` 里读一次 |
| "`_get_list` 和 `_get_config` 一样" | `_get_list` 直接读 `get_config()[key]`，不判真值，非 list 返回 `[]` |
| "`SITE_ICON` 只给 light 也行" | 必须 `light` + `dark` 同时给，否则返回 `None` |
| "配置写错会有提示" | 绝大多数情况是**静默失效** |

## 10. 熟练使用清单

- [ ] 能背出 `merge_dicts` 的三条规则，并各举一个配置例子
- [ ] 能说出至少 2 个"默认表里没有"但文档里有的键
- [ ] 能解释 `_get_value` 如何区分字符串/回调/静态值
- [ ] 能说出配置读取的三种时机，并举例
- [ ] 知道 `reverse_lazy + "?"` 在 settings 里会炸
- [ ] 知道常见的"静默失效"三类：类型错、只给一半、键名拼错

## 11. 自测与独立任务

**自测**

1. `merge_dicts` 为什么要在开头 `dict1.copy()`？如果去掉会怎样？
2. 如果 `UNFOLD["COLORS"]["primary"]` 写成 `["#fff", "#000"]`（list 而不是 dict），
   会发生什么？在哪一步出错？
3. `_get_value` 对 `"abc"` 这样的字符串会尝试 `import_string("abc")`，失败了就返回
   `"abc"`。如果有个第三方包叫 `abc`，会发生什么？

**独立任务**

写一个脚本，比较 `config.settings` 与 `config.settings_minimal` 两个配置下
`admin.site.each_context(request)` 的差异，输出：

- 两个配置的键集合差集；
- `site_title` / `site_header` / `sidebar_navigation` 长度的对比表。

要求用 `override_settings` 或 `--settings` 参数，不修改任何文件。

**待验证 / 已补测**

- [x] `THEME` 的取值对 `skeleton.html` 的实际影响 —— **已验证**
- [x] `BORDER_RADIUS` 传入非 CSS 长度值（如 `6` 整数）时的渲染结果 —— **已验证**
- [x] `SITE_FAVICONS` 的 `href` 传 lambda 与传静态字符串的差别 —— **已验证**

补测记录：

```bash
PYTHONUTF8=1 "$PY" -c "
import os, re
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.conf import settings
for v in ('dark','light',None):
    settings.UNFOLD['THEME'] = v
    h = Client().get('/admin/login/').content.decode()
    print(re.search(r'<html[^>]*>', h).group(0))
"
```

实际输出（`THEME` 三取值）：

```html
<!-- dark -->
<html lang="zh-hans" dir="ltr" class="dark" x-data="theme('dark')" x-bind="themeBindings" x-cloak>
<!-- light -->
<html lang="zh-hans" dir="ltr" class="light" x-data="theme('light')" x-bind="themeBindings" x-cloak>
<!-- None -->
<html lang="zh-hans" dir="ltr"  x-data="theme()" x-bind="themeBindings" x-cloak>
```

**与正文说法一致**：非 `None` 时给 `<html>` 加 class，并把值传进 `theme()`；
`None` 时是 `theme()`（无参），交给 Alpine 读 localStorage。

`BORDER_RADIUS` 的实测：

| 配置值 | 渲染出的 `--border-radius` |
|---|---|
| `"6px"` | `6px` |
| `6`（整数） | `6` ← **不做任何校验，也不报错** |
| `"abc"` | `abc` ← 同上 |
| `None` | **整条不渲染** |

结论：`BORDER_RADIUS` 是**原样透传**，写错单位不会报错，只会让圆角失效。
`{{ border_radius }}` 不做任何长度校验。

`SITE_FAVICONS` 的实测：

```text
lambda  [{"rel": "icon", "href": lambda r: "/static/x.svg"}]
        -> <link rel="icon" href="/static/x.svg">
静态串  [{"rel": "icon", "href": "/static/y.svg"}]
        -> <link rel="icon" href="/static/y.svg">
```

注意 `SITE_FAVICONS` 必须是 **list of dict**；直接传一个 dict 会遍历它的键，
报 `TypeError: string indices must be integers`。

**两者渲染结果完全相同** —— 因为 `_get_favicons` 对 `href` 统一走 `_get_value`，
静态字符串会先尝试 `import_string` 失败后退回原值（第 4 节讲的 `_get_value` 语义）。
用 lambda 的唯一好处是能按请求动态生成 URL。

## 下一讲

[第 04 讲：`each_context` 的 39 个模板变量](04-each-context.md)。
看这些配置如何在每个请求里被解析成模板上下文，以及 `GLOBAL_CALLBACK` 的插入位置。