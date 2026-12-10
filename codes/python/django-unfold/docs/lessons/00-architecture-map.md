# 第 00 讲：架构地图——Unfold 站在 Django Admin 的哪一层

> 前置知识：Python 类与 MRO、模块导入、Django 的 `INSTALLED_APPS` / AppConfig。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1（本机实测）。
> 阅读层级：【主链精读】包结构与覆盖范围；【机制精读】AppConfig 替换点；【暂缓】每个模板的内部实现。

## 1. 目标与边界

本讲建立一张后续 19 讲都要用到地图，回答五个问题：

1. `django-unfold` 是一个**主题（theme）**、一个**替代品**，还是**增强层**？
2. 它的代码在 `site-packages` 里是怎么组织的？哪些是"主链"，哪些是"可选"？
3. 它凭什么能改掉 Django Admin 的样子，而不需要你重写任何视图？
4. 哪些能力是"零成本获得"，哪些必须改代码才能获得？
5. 读源码时应该按什么顺序看？

**不在本讲**：安装步骤的具体命令（第 01 讲）、每个模板的渲染细节（第 05 讲起）、
`contrib.*` 各集成包（第 19 讲末尾的缺口清单）。

## 2. 三种可能的关系，先排除两种

社区里对这类包的描述很容易混淆。用本机安装后的**客观事实**来判定：

| 判定 | 证据 | 结论 |
|---|---|---|
| 是独立的后台框架？ | 包内没有任何 `Model`、`View` 去替代 Django 的 admin 视图 | ❌ 不是 |
| 是纯 CSS 主题？ | 包内有 282 行的 `admin.py`、629 行的 `sites.py`、1043 行的 `widgets.py` | ❌ 不只是 |
| 是增强层？ | 它**继承** `django.contrib.admin.ModelAdmin` 并把 `admin.site` 换成子类 | ✅ 是 |

准确说法：**Unfold 是构建在 `django.contrib.admin` 之上的增强层 + 主题**。

它遵守三条"不破坏"承诺：

- 不替换 `django.contrib.admin` 的任何 Python 类，只**子类化**；
- 不改变 URL 结构（`path("admin/", admin.site.urls)` 一个字都不用改）；
- 不改变权限模型（还是 `request.user.has_perm(...)` 那一套）。

## 3. 包结构：先分清"主链"和"可选"

在本机执行：

```bash
PY="C:/Users/helin/.conda/envs/django52/python.exe"
PYTHONUTF8=1 "$PY" -c "import unfold; print(unfold.__file__)"
```

输出：

```text
C:\Users\helin\.conda\envs\django52\Lib\site-packages\unfold\__init__.py
```

以该目录为根，目录结构如下（本讲核对时的实际结果）：

```text
unfold/
├── __init__.py           0 行      ← 空文件，没有副作用导入
├── apps.py              20 行      ★ 主链入口：替换 admin.site
├── sites.py            629 行      ★ 主链：UnfoldAdminSite
├── admin.py            282 行      ★ 主链：ModelAdmin / Inline 基类
├── forms.py            314 行      ★ 主链：AdminForm / 用户表单 / 分页 formset
├── fields.py           256 行        AdminField / AdminReadonlyField
├── widgets.py         1043 行        ★ 全部 widget 与 CSS 类常量
├── overrides.py         77 行        ★ 字段类型 → widget 的映射表
├── decorators.py       183 行      ★ @action / @display
├── settings.py         137 行      ★ CONFIG_DEFAULTS 与 get_config
├── checks.py            77 行        UnfoldModelAdminChecks（admin.E129）
├── components.py        47 行        组件注册表
├── datasets.py          98 行        BaseDataset
├── sections.py          94 行        BaseSection / TableSection / TemplateSection
├── dataclasses.py       67 行        Action / UnfoldAction / SearchResult / Favicon
├── enums.py             10 行        ActionVariant
├── utils.py            264 行        display_for_* / convert_color / parse_*
├── views.py            149 行        ChangeList / UnfoldSiteViewMixin
├── paginator.py         21 行        InfinitePaginator
├── exceptions.py         2 行        UnfoldException
│
├── mixins/                         ★ 主链：ModelAdmin 的四个 mixin
│   ├── action_model_admin.py       360 行
│   ├── dataset_model_admin.py      112 行
│   ├── formfield_model_admin.py    185 行
│   └── nested_inlines_model_admin.py 248 行
│
├── templatetags/
│   ├── unfold.py                   900+ 行   component / tab_list / render_section ...
│   └── unfold_list.py              557 行    result_list / paginator / filter 渲染
│
├── templates/                     205 个 .html
│   ├── admin/                        28 个（27 个覆盖 Django 同名模板 + 1 个新增）
│   ├── unfold/components/                    可复用 UI 组件
│   ├── unfold/helpers/                       页面片段
│   └── unfold/layouts/                       skeleton / base / base_simple / unauthenticated
│
├── static/unfold/                     29 个文件（styles.css 362 KB + alpine/htmx/chart）
│
├── models/fields.py                JSONSchemaField
│
└── contrib/                        ← 全部可选，不装不影响主链
    ├── filters/    (admin/ + forms.py + templates/)
    ├── forms/      (ArrayWidget / WysiwygWidget)
    ├── inlines/    (NonrelatedStackedInline / NonrelatedTabularInline)
    ├── constance/  guardian/  hijack/  import_export/
    ├── location_field/  reversion/  reversion_compare/
    ├── simple_history/  waffle/
    └── layout.py  ← ⚠ 注意：这个不在 contrib 里，见下
```

### 3.1 一个必须知道的例外

`unfold/layout.py`（74 行）**不在** `contrib/` 下，但它**依赖未声明的第三方包** `crispy_forms`：

```python
from crispy_forms.layout import BaseInput, LayoutObject
from crispy_forms.utils import TEMPLATE_PACK
```

本机实测：

```bash
PYTHONUTF8=1 "$PY" -c "import unfold.layout"
# ModuleNotFoundError: No module named 'crispy_forms'
```

判断规则：`crispy_forms` **没有**出现在 `django_unfold-0.110.1.dist-info/METADATA` 的
`Requires-Dist` 中（那里只有 `django>=5.2`、`jsonschema` extra、`pygments` extra）。所以
`unfold.layout` 是"可选模块放在了非可选位置"。它只在你**主动** `import unfold.layout`
时才会炸，主链功能不受影响——本工程的 325 项测试全部在未安装 `crispy_forms` 的情况下通过。

**这个例外的影响范围有多大**（实测）：

```bash
grep -rn "crispy" site-packages/unfold --include=*.py
# 只有两行，都在 unfold/layout.py：
#   from crispy_forms.layout import BaseInput, LayoutObject
#   from crispy_forms.utils import TEMPLATE_PACK
```

也就是说 `layout.py` 是全包**唯一**的 `crispy_forms` 导入点。配合 24 个
`unfold_crispy/` 模板（第 02 讲 6.1 有逐个可加载性实测：17 个能加载、7 个因
`{% load crispy_forms_* %}` 而失败）可以得出：

| 层 | 状态 |
|---|---|
| 模板层 | 部分可用（17/24 可加载） |
| Python 驱动层（`unfold/layout.py`） | **完全不可用** |
| 主链（admin / sites / forms / widgets / decorators …） | **完全不受影响** |

所以这个例外是"局部坏死"，不是"系统性风险"。

## 4. 主链：一次请求经过 Unfold 的哪几个点

以一个 changelist 请求 `GET /admin/workshop/task/` 为例：

```text
① django.setup() / 进程启动
     └─ unfold.apps.DefaultAppConfig.ready()
           admin.site       = UnfoldAdminSite()
           admin.sites.site = 同一个实例            ← 第 01 讲

② Django 收集模板目录
     └─ INSTALLED_APPS 顺序 = 模板优先级           ← 第 02 讲
        'unfold' 在 'django.contrib.admin' 之前
        所以 admin/base.html、admin/change_list.html ... 命中的都是 unfold 的版本

③ 请求进入 admin.site.urls
     └─ UnfoldAdminSite.get_urls()
           path("search/", ...)  +  _get_extra_urls()  +  super().get_urls()

④ ModelAdmin.changelist_view()
     └─ ActionModelAdminMixin.changelist_view()    ← 注入 actions_list / actions_row
     └─ ModelAdmin.get_changelist() → unfold.views.ChangeList
     └─ 渲染 unfold/templates/admin/change_list.html

⑤ 渲染期的上下文
     └─ UnfoldAdminSite.each_context()             ← 第 04 讲
           把 UNFOLD 字典变成 39 个模板变量（8 Django + 29 Unfold + 2 回调）
```

每一步都会有一讲专门展开。

## 5. 零成本 vs 必须改代码

这是学习者最容易误解的部分，提前划清界线：

| 能力 | 改动量 | 讲义位置 |
|---|---|---|
| 后台整体换皮、深色模式、主题切换 | 只加 `'unfold'` 到 `INSTALLED_APPS` | 第 01 讲 |
| 站点标题/页眉/图标/版本号 | 加 `UNFOLD` 字典 | 第 03、05 讲 |
| 侧边栏分组、图标、徽章、权限 | 加 `UNFOLD["SIDEBAR"]` | 第 06 讲 |
| 页签（模型级） | 加 `UNFOLD["TABS"]` | 第 07 讲 |
| 表单字段的样式 | **继承 `unfold.admin.ModelAdmin`** | 第 08、14 讲 |
| 列表页的徽章/头像/下拉 | 写 `@display` 装饰器 | 第 09 讲 |
| 高级过滤器 | 加 `'unfold.contrib.filters'` + 改 `list_filter` | 第 10、11 讲 |
| 行内动作、详情动作、提交行动作 | 写 `@action` 方法 | 第 12、13 讲 |
| 条件字段、字段集页签 | 改 `fieldsets` / 加 `conditional_fields` | 第 16 讲 |
| 列表行展开、内嵌数据集 | 写 Section / Dataset 类 | 第 17、18 讲 |
| 自定义后台页面 | 写 `UnfoldSiteViewMixin` 视图 | 第 19 讲 |

注意第 6 行：**只加 `'unfold'` 到 `INSTALLED_APPS` 不会让表单变好看**。
官方文档的原话是"Using the default admin class will result in unstyled forms"。
第 01 讲会用 `config/settings_minimal.py` 实测这一点。

## 6. 本工程的对应关系

本教程的示例工程是在同一个 `site-packages/unfold` 上跑起来的：

```text
django-unfold/
├── config/settings.py            ← UNFOLD 字典的全部配置
├── config/settings_minimal.py    ← 只有 'unfold' 的对照组
├── workshop/admin_layout.py      ← ProjectAdmin：布局类特性
├── workshop/admin_task.py        ← TaskAdmin：@display + 四类 @action
├── workshop/admin_filters.py     ← 全部高级过滤器
├── workshop/inlines.py           ← inline 分页/折叠/页签
├── workshop/sections.py          ← 行内展开
├── workshop/datasets.py          ← 内嵌数据集合
├── workshop/dashboard.py         ← 回调集合
└── workshop/tests/               ← 325 项断言，按讲义分文件
```

## 7. 阅读源码的顺序建议

**不要**从 `widgets.py`（1043 行）开始。推荐顺序：

```text
apps.py            (20 行)   ← 先看它怎么把 admin.site 换掉
  ↓
settings.py       (137 行)   ← CONFIG_DEFAULTS 决定了你能配什么
  ↓
sites.py           (629 行)  ← each_context 是所有模板变量的来源
  ↓
admin.py           (282 行)  ← ModelAdmin 加了哪些属性/钩子
  ↓
mixins/*                      ← 四个 mixin 的分工
  ↓
decorators.py + 对应 templates ← 装饰器的返回值如何变成 HTML
```

理由是：前四个文件决定了"你能配什么"，后面全部文件决定了"配了以后怎么渲染"。
配置侧的知识密度更高，也更容易验证。

## 8. 可重复实验

### 8.1 作者已完成的验证（本机，2026-12-09）

```bash
cd django-unfold
PY="C:/Users/helin/.conda/envs/django52/python.exe"
PYTHONUTF8=1 "$PY" manage.py check
# System check identified no issues (0 silenced).

PYTHONUTF8=1 "$PY" manage.py test --noinput
# Ran 325 tests in ~19s
# OK

PYTHONUTF8=1 "$PY" -c "
import importlib
for m in ['unfold.admin','unfold.forms','unfold.sites','unfold.decorators',
          'unfold.widgets','unfold.fields','unfold.sections','unfold.datasets',
          'unfold.paginator','unfold.components','unfold.contrib.filters',
          'unfold.contrib.filters.admin','unfold.contrib.forms',
          'unfold.contrib.inlines','unfold.contrib.inlines.admin',
          'unfold.mixins','unfold.models.fields','unfold.layout']:
    try:
        importlib.import_module(m); print('OK  ', m)
    except Exception as e:
        print('FAIL', m, '->', type(e).__name__, e)
"
```

实际输出中，只有 `unfold.layout` 失败（缺 `crispy_forms`），其余全部 OK。
这条命令就是本讲"主链 vs 可选"结论的**证据**。

### 8.2 学习者在隔离环境验证

1. 用上面的 `importlib` 循环，把自己机器上的结果记下来，和本文对照。
2. 统计 `templates/admin/` 下的文件数：

```bash
PYTHONUTF8=1 "$PY" -c "
from pathlib import Path
import unfold
root = Path(unfold.__file__).parent
admin_tpl = sorted(p.name for p in (root/'templates'/'admin').rglob('*.html'))
print('admin 模板数:', len(admin_tpl))
print('全部模板数:', len(list((root/'templates').rglob('*.html'))))
"
```

预期：`admin 模板数: 28`、`全部模板数: 205`。

### 8.3 不要做的事

- 不要 `pip install crispy_forms` 就以为能跑通 `unfold.layout`：它是为
  django-crispy-forms 的 layout 系统设计的，还需要把 `crispy_forms` 加进
  `INSTALLED_APPS` 并配置 `CRISPY_ALLOWED_TEMPLATE_PACKS`。本教程不覆盖这条路径。
- 不要把 `unfold/__init__.py` 当成入口：它是 **0 行**的空文件。所有副作用都在
  `apps.py` 的 `ready()` 里，这是 Django App 的标准做法。

## 9. 常见误区

| 误区 | 事实 |
|---|---|
| "Unfold 替换了 Django Admin" | 它替换的是 `admin.site` 这个**instances**，类体系仍是 Django 的 |
| "装了 Unfold，所有表单自动变好看" | 必须继承 `unfold.admin.ModelAdmin`，否则表单无样式 |
| "`contrib/` 里都是可选的，所以 `unfold/layout.py` 也是可选的" | 位置可选 ≠ 依赖可选；`layout.py` 在包根目录却依赖 crispy_forms |
| "先读 `widgets.py` 才能理解 Unfold" | 1043 行且全是 CSS 类常量，配置侧的知识密度更高 |
| "Unfold 有自己的一套权限" | 完全复用 Django 的 `has_perm` / `has_*_permission` |

## 10. 熟练使用清单

读完本讲，你应该能：

- [ ] 说出 Unfold 的三条"不破坏"承诺，并用本机文件为每条找到证据
- [ ] 画出上面那张"主链 vs 可选"的目录树（不用背行数，要能指出 `apps.py` / `sites.py` / `admin.py` / `settings.py` 四个核心文件）
- [ ] 解释 `unfold/layout.py` 的例外，并说明它为什么不影响主链
- [ ] 用 `importlib` 循环验证任意一个模块能否导入
- [ ] 列举至少 3 项"零配置就能获得"和 3 项"必须改代码"的能力

## 11. 自测与独立任务

**自测**

1. `unfold/__init__.py` 为什么是空的？如果在那里写 `from unfold.sites import *` 会发生什么？
2. `templates/admin/` 下 28 个文件里，哪一个是"新增"而不是"覆盖"？（提示：Django 的 `admin/` 目录下没有这个文件名）
3. 如果 `INSTALLED_APPS` 里把 `'unfold'` 放到 `'django.contrib.admin'` **之后**，第 3 节的哪一条主链会断掉？

**独立任务**

在不修改本工程的前提下，新建一个临时脚本，统计 `unfold/templates/admin/` 下每个文件的
大小，并按"是否覆盖 Django 同名模板"分组输出。要求：

- 用 `pathlib` 与 `django.contrib.admin` 的模板目录做对比；
- 输出两栏：`OVERRIDE` / `NEW`；
- 预期 `OVERRIDE` 27 个、`NEW` 1 个。

**待验证（`[ ]` 表示尚未执行）**

- [ ] 在装有 `crispy_forms` + `django-crispy-forms` 的环境中验证 `unfold.layout`
       的 `Submit` / `Button` / `FieldsetSubheader` / `Hr` 四个类
- [ ] 验证 Unfold 在不同 Django 版本（如 6.0）上的 `templates/admin/` 覆盖数量是否变化

## 下一讲

[第 01 讲：安装与启动链路](01-installation-startup.md)。
从 20 行的 `apps.py` 出发，看"把 `'unfold'` 放在 `INSTALLED_APPS` 第一位"
这一个动作到底触发了什么。