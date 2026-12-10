# 第 02 讲：模板覆盖机制——为什么 Unfold 能改掉后台的样子

> 前置知识：Django 模板引擎的 loader 概念、`INSTALLED_APPS` 顺序。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`app_directories.Loader` 与 `get_app_template_dirs`；【机制精读】filesystem loader 与 DIRS 的优先级。

## 1. 目标与边界

本讲回答：

1. Unfold 凭什么"接管"了 `/admin/` 的每一个页面？起作用的是 Python 代码还是别的东西？
2. `INSTALLED_APPS` 的顺序为什么是**语义**而不是风格？
3. `templates/` 目录（项目级 `DIRS`）和 app 目录（`APP_DIRS`）谁的优先级高？
4. Unfold 覆盖了多少个 Django 模板？新增了哪些？
5. 我们自己的项目要覆盖某个 admin 页面时，应该放哪里？

**不在本讲**：单个模板的内部结构（第 05 讲起逐页分析）。

## 2. 先看事实：Unfold 覆盖了 27 个模板

在 `site-packages/unfold/templates/admin/` 下共有 **28** 个 `.html`。和
`django/contrib/admin/templates/admin/` 做同名比对，结果是：

```text
OVERRIDE 27
   actions.html                          app_index.html
   app_list.html                         auth/user/add_form.html
   auth/user/change_password.html        base.html
   base_site.html                        change_form.html
   change_form_object_tools.html         change_list.html
   change_list_object_tools.html         change_list_results.html
   date_hierarchy.html                   delete_confirmation.html
   delete_selected_confirmation.html     edit_inline/stacked.html
   edit_inline/tabular.html              filter.html
   includes/fieldset.html                includes/object_delete_summary.html
   index.html                            login.html
   nav_sidebar.html                      object_history.html
   pagination.html                       search_form.html
   submit_line.html

NEW 1
   dataset_actions.html        ← Django 没有这个文件，是 Unfold 为 datasets 新增的
```

复现命令（本机实测）：

```bash
cd django-unfold
PY="C:/Users/helin/.conda/envs/django52/python.exe"
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from pathlib import Path
import unfold, django.contrib.admin
u = Path(unfold.__file__).parent/'templates'/'admin'
d = Path(django.contrib.admin.__file__).parent/'templates'/'admin'
ov, new = [], []
for p in sorted(u.rglob('*.html')):
    rel = p.relative_to(u)
    (ov if (d/rel).exists() else new).append(str(rel))
print('OVERRIDE', len(ov)); print('NEW', len(new), new)
"
# OVERRIDE 27
# NEW 1 ['dataset_actions.html']
```

注意 `dataset_actions.html` 在 `rglob` 结果里，但它**不在顶层** ——
它其实是 `admin/dataset_actions.html`，只是 Django 没有同名文件。

## 3. 机制：Django 模板加载器的两级顺序

`config/settings.py`：

```python
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],     # ← 第一优先级
        "APP_DIRS": True,                     # ← 第二优先级（按 INSTALLED_APPS 顺序）
        ...
    },
]
```

Django 解析 `DIRS` 时用的是 **filesystem loader**，解析 `APP_DIRS` 时用的是
**app_directories loader**。两者在 `django.template.engine.Engine.get_template_loaders()`
里被拼成一个列表，**顺序就是查找顺序**：

```text
1. filesystem.Loader(DIRS=[BASE_DIR/templates])
2. app_directories.Loader()
       ↓
       get_app_template_dirs('templates')
           = tuple(
               Path(config.path) / 'templates'
               for config in apps.get_app_configs()      ← ★ 这里按顺序！
               if (...).is_dir()
             )
```

关键就在 `apps.get_app_configs()` 的返回顺序：**它严格等于 `INSTALLED_APPS` 的顺序**。

所以：

```python
INSTALLED_APPS = [
    "unfold",                    # ← 第 1 个 templates/ 目录被检查
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "unfold.contrib.inlines",
    "django.contrib.admin",      # ← 第 5 个才轮到
    ...
]
```

当模板引擎要找 `admin/base.html`：

```text
检查 1: BASE_DIR/templates/admin/base.html          → 我们项目没写，跳过
检查 2: unfold/templates/admin/base.html            → ✅ 命中，返回
       （后面的 django/contrib/admin/templates/admin/base.html 根本不会被查）
```

实测（本工程第 02 讲测试）：

```python
def test_admin_base_html_comes_from_unfold(self):
    template = get_template("admin/base.html")
    self.assertIn("unfold", template.origin.name.replace("\\", "/"))
    self.assertNotIn("django/contrib/admin", template.origin.name.replace("\\", "/"))
```

实际 `origin.name`：

```text
C:\Users\helin\.conda\envs\django52\Lib\site-packages\unfold\templates\admin\base.html
```

### 3.1 顺序错了会怎样

把 `"unfold"` 移到 `"django.contrib.admin"` 之后：

```text
检查 1: BASE_DIR/templates/admin/base.html             → 没有
检查 2: django/contrib/admin/templates/admin/base.html → ✅ 命中 Django 原生版
       （unfold 的同类文件永远不会被查）
```

结果：`admin.site` 仍然是 `UnfoldAdminSite`（`ready()` 照样执行），
但页面全部退回 Django 原生外观。这是最难排查的一类问题——**没报错，只是样子不对**。

## 4. 项目级覆盖：我们也可以"插队"

`DIRS` 里的 `BASE_DIR/templates` 排在**所有 app** 之前。所以项目里的
`templates/admin/index.html` 会**优先于** `unfold/templates/admin/index.html` 命中。

本工程就是靠这一点实现仪表盘的：

```text
django-unfold/
├── templates/admin/index.html        ← 项目级，优先级最高
└── templates/admin/base_site.html    ← 项目级
```

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template.loader import get_template
for n in ('admin/base.html','admin/index.html','admin/base_site.html','admin/change_list.html'):
    print(f'{n:26}', get_template(n).origin.name)
"
```

实际输出：

```text
admin/base.html            ...\site-packages\unfold\templates\admin\base.html
admin/index.html           ...\codes\python\django-unfold\templates\admin\index.html   ← 项目级
admin/base_site.html       ...\codes\python\django-unfold\templates\admin\base_site.html ← 项目级
admin/change_list.html     ...\site-packages\unfold\templates\admin\change_list.html
```

这是给学习者的第一个实操结论：**想改哪个后台页面，就在项目 `templates/admin/`
下放一个同名文件，`{% extends %}` 原来那个再用 `{{ block.super }}` 补内容。**

### 4.1 一个必须知道的限制：`{% extends %}` 只能是第一个标签

```django
{# 这样写会报错：非文本节点在 extends 之前 #}
{% load i18n %}
{% extends "admin/index.html" %}
{% comment %}...{% endcomment %}

{# TemplateSyntaxError: {% extends ... %} must be the first tag in the template. #}
```

注意：`{# ... #}` 单行注释是文本节点，放在 `extends` 之前是合法的；
真正会触发 `must_be_first` 的是 `{% load %}` / `{% comment %}` 这类标签。

正确写法：

```django
{% extends "admin/index.html" %}
{% load i18n unfold %}
{% comment %}注释放在 extends 之后{% endcomment %}
```

作者在本工程里踩过这个坑（`templates/admin/index.html` 的初版就是错的）。

## 5. 覆盖不等于生效：一个真实案例

第 19 讲会详细展开，这里先埋一个伏笔。

本工程在 `templates/admin/base_site.html` 里覆写了 `{% block content %}`，
加了一条 `tutorial_banner`：

```django
{% extends "admin/base_site.html" %}
{% block content %}
    {% if tutorial_banner %}<div class="unfold-tutorial-banner">{{ tutorial_banner }}</div>{% endif %}
    {{ block.super }}
{% endblock %}
```

但实测发现：**changelist 页看不到这条横幅**。原因不是模板没生效，而是
`unfold/templates/admin/change_list.html` **自己定义了** `{% block content %}`，
且其中没有 `{{ block.super }}`：

```django
{# admin/change_list.html #}
{% extends "admin/base_site.html" %}
{% block content %}
    <div id="content-main">
        ...（自己的内容，没有 {{ block.super }}）
    </div>
{% endblock %}
```

继承链是 `change_list.html` → `base_site.html` → `base.html` → `skeleton.html`。
子模板覆盖了 `content` 却不调用 `block.super`，父模板的同名 block 内容就不会出现。

实测对比：

```text
/admin/                        200  banner=1   ← 项目 templates/admin/index.html 自己渲染
/admin/workshop/task/          200  banner=0   ← change_list.html 没调 block.super
/admin/workshop/project/1/change/ 200  banner=1 ← change_form_before_template 注入
/admin/report/                 200  banner=1   ← report.html 自己渲染
```

**结论**：覆盖模板前必须先读原模板有没有 `block.super`。`base_site.html` 的
`content` 覆盖只对“子模板调用 `block.super` 或不覆盖 content”的页面生效；
本工程的 index、changeform、report 各有自己的 banner 来源。想给列表页加东西，
用 `ModelAdmin.list_before_template`（第 16 讲）比覆盖模板更稳。

## 6. `unfold/helpers/` 与 `unfold/components/` 的区别

`unfold/templates/` 下有几个目录，用途不同（本机 `find ... -name '*.html' | wc -l` 实测）：

| 目录 | 数量 | 用途 | 是否被"覆盖" |
|---|---:|---|---|
| `admin/` | 28 | 替换 Django admin 同名模板（`nav_sidebar.html` 也在这一层） | ✅ 是覆盖 |
| `unfold/helpers/` | 106 | Unfold 自己的页面片段（`field.html`、`messages/` 等） | ❌ 是新增 |
| `unfold/components/` | 17 | 可复用的 UI 组件（`card`、`button`、`chart/`×3、`tracker` 等） | ❌ 是新增 |
| `unfold/widgets/` | 20 | 控件的 HTML 片段 | ❌ 是新增 |
| `unfold/layouts/` | 4 | 布局骨架（`skeleton` / `base` / `base_simple` / `unauthenticated`） | ❌ 是新增 |
| `unfold_crispy/` | 24 | crispy-forms 的布局模板 | ❌ 是新增 |
| `auth/` + `registration/` | 5 | 认证相关覆盖（部分） | ✅ 部分覆盖 |
| `templatetags/` | 1 | `preserve_changelist_filters.html` | ❌ 是新增 |
| **合计** | **205** | | |

`admin/` 是主要“抢”来的目录，`auth/`、`registration/` 也有少量覆盖；其余都是
Unfold 自己的资产，靠 `{% include %}` 或 `{% component %}` 使用。理解这一点，
你就知道**改 `helpers/` 里的文件不是好主意**（升级会被覆盖），
要改就在项目里覆盖整个入口模板。

### 6.1 `unfold_crispy/` 的 24 个模板：一半能用，一半不能（实测）

这 24 个模板经常被误当成"全都依赖 crispy_forms"。实际拆开看：

| 分组 | 数量 | 不装 `crispy_forms` 时 |
|---|---:|---|
| 不 `{% load crispy_* %}` 的（如 `layout/hr.html`、`layout/fieldset_subheader.html`、`layout/row.html`） | 17 | **能正常加载** |
| 显式 `{% load crispy_forms_* %}` 的 | 7 | **抛 `TemplateSyntaxError`** |

那 7 个是：

```text
unfold_crispy/field.html
unfold_crispy/uni_form.html
unfold_crispy/whole_uni_form.html
unfold_crispy/whole_uni_formset.html
unfold_crispy/layout/checkbox.html
unfold_crispy/layout/radio_checkbox_select.html
unfold_crispy/layout/table_inline_formset.html
```

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template.loader import get_template
for n in ('unfold_crispy/layout/hr.html',
          'unfold_crispy/layout/fieldset_subheader.html',
          'unfold_crispy/uni_form.html',
          'unfold_crispy/field.html'):
    try:
        get_template(n); print(f'{n:44} OK')
    except Exception as e:
        print(f'{n:44} {type(e).__name__}: {str(e)[:60]}')
"
```

```text
unfold_crispy/layout/hr.html                 OK
unfold_crispy/layout/fieldset_subheader.html OK
unfold_crispy/uni_form.html                  TemplateSyntaxError: 'crispy_forms_utils' is not a registered tag library
unfold_crispy/field.html                     TemplateSyntaxError: 'crispy_forms_field' is not a registered tag library
```

**Python 侧更严格**：`unfold/layout.py` 是全包**唯一**导入 `crispy_forms` 的地方
（`grep -rn crispy --include=*.py` 只有它的 2 行 import）：

```python
from crispy_forms.layout import BaseInput, LayoutObject
from crispy_forms.utils import TEMPLATE_PACK
```

所以**即使那 17 个模板能被加载，驱动它们的 Python 类（`Submit` / `Button` /
`FieldsetSubheader` / `Hr`）也导不进来**。

**结论**（三句话）：

1. 24 个 `unfold_crispy` 模板中 17 个可加载、7 个不可加载——**模板层是"部分可用"**；
2. 但 Python 层 `unfold/layout.py` 整体不可导入——**驱动层是完全不可用**；
3. 因此在不装 `crispy_forms` 的环境里，这个目录**实际上是一堆死资产**，
   唯一价值是"如果你想用 crispy，模板已经给你准备好了"。

这也解释了第 19 讲为什么把 `unfold.layout` 单独列进缺口清单，
而不是把它和 `contrib.*` 混在一起。

## 7. 可重复实验

### 7.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_bootstrap --noinput
# Ran 13 tests ... OK
```

其中与模板相关的 6 条：

```text
test_admin_base_html_comes_from_unfold
test_admin_index_html_is_project_override
test_admin_change_list_html_comes_from_unfold
test_unfold_specific_template_exists
test_contrib_filter_templates_resolve
test_contrib_forms_templates_resolve
```

以及一条反向验证：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template.loader import get_template
print(get_template('unfold/helpers/navigation.html').origin.name)
"
# ...\unfold\templates\unfold\helpers\navigation.html
```

### 7.2 学习者在隔离环境验证

**实验 A：打印全部命中路径**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from pathlib import Path
import unfold
from django.template.loader import get_template
root = Path(unfold.__file__).parent/'templates'
for p in sorted((root/'admin').rglob('*.html')):
    name = str(p.relative_to(root)).replace('\\\\','/')
    print(f'{name:36} {get_template(name).origin.name.split(\"site-packages\")[-1]}')
"
```

预期：28 个 `admin/` 模板中，**26 个命中 `unfold`**，另 2 个（`index.html`、
`base_site.html`）被项目级 `templates/admin/` 覆盖；`dataset_actions.html`
也命中 unfold。

**实验 B：把 `INSTALLED_APPS` 顺序调换**

临时修改 `config/settings.py`（改完记得改回来），把 `"unfold"` 移到
`"django.contrib.admin"` 之后，然后跑：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template.loader import get_template
print(get_template('admin/base.html').origin.name)
"
```

预期：变成 `django\contrib\admin\templates\admin\base.html`。
再跑 `manage.py test workshop.tests.test_bootstrap`，会看到
`test_admin_base_html_comes_from_unfold` 失败 —— 这就是本讲结论的机器化验证。

**实验 C：验证 `DIRS` 优先级**

> ⚠ **先创建文件，再跑下面的命令。** 不创建的话会得到
> `TemplateDoesNotExist: probe.html` —— 这是**预期**的，不是环境坏了。

在 `django-unfold/templates/` 下新建一个 `probe.html`：

```django
{% comment %}探针模板{% endcomment %}
<div id="probe">from project DIRS</div>
```

然后：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template.loader import get_template
print(get_template('probe.html').origin.name)
"
```

预期：命中项目目录（`...\django-unfold\templates\probe.html`）而不是任何 app。
做完记得删掉 `probe.html`，它只是探针，不该留在工程里。

### 7.3 不要做的事

- 不要直接改 `site-packages/unfold/templates/` 里的文件：升级会被覆盖，
  而且 `pip install --force-reinstall` 之后你的修改会静默消失。
- 不要为了改一个小地方就复制整个 `base.html`：继承 + `block` 足够。
  复制整个模板会在 Unfold 升级时失去所有新特性。

## 8. 常见误区

| 误区 | 事实 |
|---|---|
| "`INSTALLED_APPS` 顺序只是风格问题" | 它决定模板查找顺序，错了页面就没有样式 |
| "覆盖了父模板的 block 就一定能替换内容" | 子模板（如 `change_list.html`）若覆盖 `content` 且不调 `block.super`，父模板的 `content` 内容不会出现 |
| "`DIRS` 和 `APP_DIRS` 是并列的" | 有严格先后：`DIRS` 先，`APP_DIRS` 后 |
| "`{% extends %}` 前可以放注释" | 不行，会抛 `TemplateSyntaxError` |
| "Unfold 只改了 CSS" | 它替换了 27 个 **HTML 模板**，这才是"改样子"的机制 |
| "改 `helpers/` 里的文件最快" | 升级会覆盖，应该在项目里覆盖入口模板 |

## 9. 熟练使用清单

- [ ] 能在 1 分钟内打印出任意 admin 模板的实际命中路径
- [ ] 能解释 `get_app_template_dirs` 为什么依赖 `INSTALLED_APPS` 顺序
- [ ] 能说出 Unfold 覆盖了 27 个、新增了 1 个 admin 模板
- [ ] 知道 `DIRS` 优先于 `APP_DIRS`，并能用它做项目级覆盖
- [ ] 覆盖模板前会先看原模板有没有 `block.super`
- [ ] 知道 `{% extends %}` 必须是第一个标签

## 10. 自测与独立任务

**自测**

1. `get_app_template_dirs('templates')` 返回的是 tuple，为什么必须是有序的？
2. 如果一个 app 有 `templates/` 目录但它**不是** Django app（没有 AppConfig），
   它的模板会被收录吗？
3. 本工程 `templates/admin/index.html` 覆盖了 Unfold 的同名文件。
   如果删掉它，`/admin/` 会变成什么样？为什么？

**独立任务**

写一个脚本，对 `unfold/templates/admin/` 下 **每一个** 模板，输出三样东西：

- 模板名
- 它实际命中的完整路径
- 它对应的 Django 原生文件是否存在（`OVERRIDE` / `NEW`）

要求：按 `OVERRIDE` / `NEW` 分组，且每组内按路径排序。

**待验证 / 已补测**

- [ ] 在不同 Django 版本上确认覆盖数量（6.0 是否仍是 27+1）—— **本机只有 5.2.19，无法验证**
- [x] `APP_DIRS: False` + 手动 `loaders` 配置时 Unfold 是否仍生效 —— **已验证（失效）**
- [ ] `django.template.backends.jinja2` 下 Unfold 是否可用 —— **本机未装 `jinja2`，无法验证**
      （预期：不可用，因为全部模板是 Django 模板语法）

### ① `APP_DIRS` 关闭后的表现

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test.utils import override_settings
from django.template.loader import get_template

base = {
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [],
    'OPTIONS': {'context_processors': []},
}
only_fs = dict(base, OPTIONS={
    **base['OPTIONS'],
    'loaders': ['django.template.loaders.filesystem.Loader'],
})
with override_settings(TEMPLATES=[only_fs]):
    try:
        print(get_template('admin/base.html').origin.name)
    except Exception as e:
        print('失败:', type(e).__name__)
"
```

实际输出：

```text
失败: TemplateDoesNotExist
```

对照（正常配置 `APP_DIRS: True`）：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template.loader import get_template
print(get_template('admin/base.html').origin.name)
"
# ...\site-packages\unfold\templates\admin\base.html
```

**结论**：Unfold 的模板**完全依赖 `app_directories.Loader`**。
一旦显式指定 `loaders` 而漏掉它（或用 `APP_DIRS: False` 且不手动补上），
**Unfold 整体失效**——不是降级，是 `TemplateDoesNotExist`，后台直接打不开。

这也解释了为什么 `APP_DIRS: True` 对使用 Unfold 的项目是**硬要求**。

### ② 为什么 jinja2 backend 不可用

本机 `jinja2` 未安装：

```text
jinja2 未安装 -> 无法验证 jinja2 backend
backend 导入失败: ModuleNotFoundError
```

理论判断（**未实测**）：Unfold 的 205 个模板全部是 Django 模板语法
（`{% extends %}`、`{% block %}`、`{% load unfold %}`、`{% component %}`），
而 `django.template.backends.jinja2` 用的是 Jinja2 语法，二者不兼容。
即使装上 `jinja2`，Unfold 也不可能工作——除非 `TEMPLATES` 里同时配置
Django backend 并把 admin 相关请求路由过去。

## 下一讲

[第 03 讲：UNFOLD 配置字典与深度合并](03-config-dict.md)。
从 `settings.py` 的 137 行 `CONFIG_DEFAULTS` 出发，解释"只写 2 个颜色档位
为什么其余 9 个档位还在"。