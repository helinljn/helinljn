# django-unfold 源码级教程

一个**可运行**的 Django 示例工程，配套 **20 讲**源码级讲义。讲义读的是
`site-packages/unfold` 里的真实代码，不是文档的复述。

| 项 | 版本 |
|---|---|
| Python | 3.12.16 |
| Django | 5.2.19 |
| django-unfold | 0.110.1 |
| 数据库 | SQLite（仅本地演示） |

> 最后核对：2026-12-10，基于 django-unfold 0.110.1 / Django 5.2.19。
> 升级 Django 或 Unfold 后，请重跑 `docs/verify.py` 并检查讲义中的行号/计数。

> **关于本工程**：它从零新建，独立于同目录下的 `django-learning/` 与 `django/`。
> 后两者未被修改。

---

## 一、安装与快速开始

### 1. 安装

依赖清单就是本目录的 [requirements.txt](requirements.txt)，只有两个包：

```bash
# 方式 A：装进现有环境（推荐）
PYTHONUTF8=1 "$PY" -m pip install -r requirements.txt

# 方式 B：新建 venv（Windows 用 .venv\Scripts\activate）
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> ⚠ **不要用 `../environment.yml`。** 那个文件属于**同级的 `django/` 项目**
> （`django/AGENTS.md` 与 `django/README.md` 在引用它），里面是
> whitenoise / django-redis / redis-py / python-decouple / PyMySQL，
> 本教程**一个都不用**；而且它写的是 `django=5.2`（解析到 5.2.x 最新），
> 不保证落在本教程实测的 5.2.19 上。

可选依赖按需安装：

```bash
# 只影响 unfold.layout / unfold_crispy 的 7 个模板
pip install django-crispy-forms

# JSONSchemaField / 代码高亮
pip install "django-unfold[jsonschema,pygments]"
```

版本基线：Python 3.12、Django 5.2.19、django-unfold 0.110.1。
Unfold 的 METADATA 还声称支持 Django 6.0 / 6.1，但本教程**只在 5.2.19 上验证过**。

> 所有命令都在 `django-unfold/` 目录下执行。Windows 下建议保留
> `PYTHONUTF8=1`，避免中文输出/文件编码问题；POSIX 下可以省略。

### 2. 检查本机环境

```bash
cd django-unfold
PY="C:/Users/helin/.conda/envs/django52/python.exe"

PYTHONUTF8=1 "$PY" -V
# Python 3.12.16

PYTHONUTF8=1 "$PY" -c "import django, unfold; print(django.get_version()); print(unfold.__file__)"
# 5.2.19
# C:\Users\helin\.conda\envs\django52\Lib\site-packages\unfold\__init__.py
```

### 3. 初始化数据库

```bash
PYTHONUTF8=1 "$PY" manage.py migrate
PYTHONUTF8=1 "$PY" manage.py seed_demo          # 6 项目 / 40 任务 / 77 评论 / 12 周报
```

`seed_demo` 是**幂等**的：检测到已有任务就跳过，不会重复生成；需要重建时加
`--wipe`。如果数据库里还没有任何用户，它会创建 `demo/demo12345` 并授予
workshop + auth 的**只读 view 权限**（不能新增/修改/删除）；如果 demo 已存在，
则只补权限。

要看完整后台（含用户/权限管理），再建一个超管：

```bash
PYTHONUTF8=1 "$PY" manage.py createsuperuser
```

### 4. 启动

```bash
PYTHONUTF8=1 "$PY" manage.py runserver 127.0.0.1:8010
```

打开 <http://127.0.0.1:8010/> 或 <http://127.0.0.1:8010/admin/>。

> 本工程是**纯后台演示模板**，没有前台页面。根路径 `/` 会 302 到 `/admin/`，
> 登录页也不会出现 "Return to site"（`SITE_URL` 已置空）。详见第九节。

> **端口说明**：本工程用 `8010`，避免与 `django/`（8000）冲突。

### 5. 跑测试

```bash
PYTHONUTF8=1 "$PY" manage.py check
PYTHONUTF8=1 "$PY" manage.py makemigrations --check --dry-run
PYTHONUTF8=1 "$PY" manage.py test --noinput
PYTHONUTF8=1 "$PY" docs/verify.py
```

预期：

```text
System check identified no issues (0 silenced).
No changes detected
Ran 325 tests in ~19s
OK
docs/verify.py: PASS
```

> 讲义里的实验脚本一律用
> `c.force_login(get_user_model().objects.filter(is_superuser=True).first())`
> 登录，**不写死任何账号密码** —— 只要你库里有超管就能直接跑通。
> 若还没有超管，先执行 `manage.py createsuperuser`。

---

## 二、⚠️ 三条必读的坑

### 坑 1：`django/` 这个目录名遮蔽了 Django 包

在同级目录 `codes/python/` 下执行 `python -c "import django"`，拿到的是
**本地的 `django/` 文件夹**（它是另一个项目），不是 `site-packages/django`。

**规则**：所有命令都必须 `cd django-unfold` 之后再执行。
本工程任何文件都不依赖那个同名目录。

### 坑 2：不要用 DSH 自带解释器

`C:/ProgramData/dsh/.../python.exe` **没有安装 Django**。它只用于跑脚本。

**规则**：始终用 `C:/Users/helin/.conda/envs/django52/python.exe`。

### 坑 3：本工程没有安装 `crispy_forms`

`unfold/layout.py` 会 `import crispy_forms`，所以：

```bash
PYTHONUTF8=1 "$PY" -c "import unfold.layout"
# ModuleNotFoundError: No module named 'crispy_forms'
```

**影响范围是局部的**（实测，第 00 讲 3.1 / 第 02 讲 6.1）：

| 层 | 状态 |
|---|---|
| 主链（admin / sites / forms / widgets / decorators / mixins …） | ✅ 完全不受影响，325 项测试全绿 |
| `unfold/layout.py`（4 个布局类） | ❌ 完全不可导入 |
| `unfold_crispy/` 的 24 个模板 | ⚠️ 17 个能加载、7 个因 `{% load crispy_forms_* %}` 失败 |

`layout.py` 是全包**唯一**的 `crispy_forms` 导入点（`grep -rn crispy --include=*.py`
只有它的 2 行 import）。第 19 讲末尾有完整的可选依赖缺口清单。

> 不打算安装可选依赖时，这个工程可以照常使用——但要知道
> `unfold_crispy/` 那 24 个模板在你这里基本是死资产。

---

## 三、目录结构

```text
django-unfold/
├── manage.py
├── requirements.txt                  唯一依赖清单：Django 5.2.19 + django-unfold 0.110.1
├── .gitignore                        忽略 *.sqlite3 / *.log / __pycache__
├── .vscode/
│   ├── settings.json                 解释器指向 django52
│   └── launch.json                   调试配置（justMyCode: false）
├── static/unfold_tutorial/css/tutorial.css   自定义样式（UNFOLD["STYLES"]）
├── templates/admin/
│   ├── index.html                    仪表盘覆盖（第 19 讲）
│   └── base_site.html                content 横幅（仅对调用 block.super 的页面，第 19 讲）
│
├── config/
│   ├── settings.py                   完整 UNFOLD 配置（每块带 [讲 NN] 注释）
│   ├── settings_minimal.py           对照组：UNFOLD = {}
│   ├── urls.py                       admin 挂载行与 startproject 一致；另有根路径 302 与 auth URL
│   ├── wsgi.py / asgi.py
│   └── __init__.py
│
├── workshop/                         主业务应用
│   ├── models.py                     Project / Task / Comment / Tag / WeeklyReport
│   ├── admin.py                      注册入口（只注册 Tag）
│   ├── admin_layout.py               ProjectAdmin：布局类特性
│   ├── admin_task.py                 TaskAdmin：@display + 四类 @action + WeeklyReportAdmin
│   ├── admin_comment.py              CommentAdmin：最小基线
│   ├── admin_filters.py              23 个可用类的清单 + 26 个实际挂载项
│   ├── admin_actions.py              dialog 表单 + 业务实现 + Django 原生 action
│   ├── inlines.py                    TaskInline / CommentInline
│   ├── sections.py                   3 种 Section
│   ├── datasets.py                   2 个 Dataset
│   ├── dashboard.py                  6 个回调
│   ├── components.py                 2 个自定义组件（register_component）
│   ├── site_views.py                 ReportView（SITE_VIEWS）
│   ├── forms.py                      ProjectAdminForm + TagArrayForm
│   ├── fields_demo.py                4 个字段类用法 + describe_field_layers
│   ├── apps.py                       在 ready() 里注册组件
│   ├── migrations/0001_initial.py
│   ├── management/commands/seed_demo.py
│   ├── templates/workshop/
│   │   ├── injections/               6 个模板注入点
│   │   ├── sections/                 2 个 Section 模板
│   │   └── report.html               自定义页模板
│   └── tests/                        325 项测试，按讲义分 14 个文件
│
├── accounts/
│   ├── admin.py                      User/Group 的 unregister + 重注册
│   ├── forms.py                      TutorialAdminLoginForm
│   └── apps.py
│
└── docs/
    ├── lessons/                      20 讲
    ├── labs/
    │   ├── 00-unfold-source-reading.md      源码调查方法
    │   └── 01-optional-dependencies.md      可选依赖缺口清单
    └── verify.py                     文档契约校验（计数/模板/测试数/断链）
```

---

## 四、20 讲索引

| # | 讲 | 主要源码 | 本工程对应 |
|---|---|---|---|
| 00 | [架构地图](docs/lessons/00-architecture-map.md) | 包结构、`unfold/templates` 205 个模板 | — |
| 01 | [安装与启动链路](docs/lessons/01-installation-startup.md) | `apps.py`、`sites.py::__init__` | `settings.py`、`settings_minimal.py` |
| 02 | [模板覆盖机制](docs/lessons/02-template-override.md) | Django `get_app_template_dirs` | `INSTALLED_APPS`、`templates/` |
| 03 | [配置字典与深度合并](docs/lessons/03-config-dict.md) | `settings.py`（137 行） | `config/settings.py` |
| 04 | [each_context 的 39 个变量](docs/lessons/04-each-context.md) | `sites.py::each_context` | `dashboard.py` 回调 |
| 05 | [站点外观与主题](docs/lessons/05-theme-appearance.md) | `skeleton.html`、`convert_color` | `COLORS`、`tutorial.css` |
| 06 | [侧边栏 SIDEBAR](docs/lessons/06-sidebar.md) | `get_sidebar_list` 等 4 个方法 | `SIDEBAR` 配置 |
| 07 | [TABS 与字段集页签](docs/lessons/07-tabs.md) | `_get_tabs_list`、`fieldsets_tabs.html` | `TABS`、`ProjectAdmin.fieldsets` |
| 08 | [ModelAdmin 与四个 mixin](docs/lessons/08-modeladmin-base.md) | `admin.py`、`mixins/*` | 所有 `*Admin` |
| 09 | [列表页与 @display](docs/lessons/09-display-decorator.md) | `decorators.display`、`display_for_*` | `admin_task.py` 的 4 个函数 |
| 10 | [过滤器（一）选择类](docs/lessons/10-filters-choice.md) | `dropdown_filters.py`、`choice_filters.py` | `admin_filters.py` |
| 11 | [过滤器（二）数值日期](docs/lessons/11-filters-range.md) | `numeric_filters.py` 等 | `admin_filters.py` |
| 12 | [动作（一）四类与 URL](docs/lessons/12-actions-basic.md) | `decorators.action`、`admin.py::get_urls` | `TaskAdmin` 的 6 个 `@action` |
| 13 | [动作（二）权限与 dialog](docs/lessons/13-actions-advanced.md) | permissions 分支、`checks.py` | `admin_actions.py` |
| 14 | [表单与控件](docs/lessons/14-forms-widgets.md) | `overrides.py`、`widgets.py`、`forms.py`、**`fields.py`** | `accounts/admin.py`、`workshop/forms.py`、`workshop/fields_demo.py` |
| 15 | [Inlines](docs/lessons/15-inlines.md) | `BaseInlineMixin`、`PaginationFormSetMixin` | `workshop/inlines.py` |
| 16 | [条件字段与注入点](docs/lessons/16-conditional-injection.md) | `change_form.html`、`changeform_data` | `conditional_fields`、6 个注入点模板 |
| 17 | [Sections](docs/lessons/17-sections.md) | `sections.py`、`render_section` | `workshop/sections.py` |
| 18 | [Datasets](docs/lessons/18-datasets.md) | `datasets.py`、`DatasetChangeList` | `workshop/datasets.py` |
| 19 | [仪表盘、组件、自定义页](docs/lessons/19-dashboard-components.md) | `index()`、`search()`、`SITE_VIEWS`、**`components.py`** | `templates/admin/index.html`、`workshop/site_views.py`、`workshop/components.py` |

**附加实验手册**：

- [实验手册 00 —— 如何阅读 site-packages](docs/labs/00-unfold-source-reading.md)
- [实验手册 01 —— 可选依赖缺口清单](docs/labs/01-optional-dependencies.md)

---

## 五、字段 → 特性对照表

`workshop/models.py` 的每个字段都为某讲准备：

| 模型 | 字段 | 服务于 |
|---|---|---|
| `Project` | `status` (TextChoices) | `DropdownFilter` / `RadioFilter` 子类、`ChoicesDropdownFilter` |
| | `budget` (Decimal) | `RangeNumericFilter` |
| | `progress` (PositiveInteger) | `SliderNumericFilter` |
| | `start_date` (Date) | `RangeDateFilter`、`date_hierarchy` |
| | `is_archived` (Bool) | `BooleanRadioFilter` |
| | `tags` (M2M) | `RelatedDropdownFilter`、`MultipleRelatedDropdownFilter`、`autocomplete_fields` |
| | `description` (Text) | `FieldTextFilter`、条件字段 |
| `Task` | `priority` (TextChoices) | `CheckboxFilter` / `MultipleDropdownFilter` 子类、`label` 徽章 |
| | `owner` (FK User) | `autocomplete_fields`、`RelatedDropdownFilter` |
| | `project` (FK) | `RelatedCheckboxFilter`、`AutocompleteSelectFilter` |
| | `due_date` (Date) | `RangeDateFilter`、`empty_value` |
| | `estimate_hours` (Int) | `SingleNumericFilter`、`RangeNumericFilter`、`Slider` |
| | `is_done` (Bool) | `boolean=True` 图标、`list_editable` |
| | `created_at` (DateTime) | `RangeDateTimeFilter` |
| `Comment` | `task` (FK) | inline 分页、`list_sections` |
| `Tag` | `name` (unique) | `autocomplete_fields` 数据源 |
| `WeeklyReport` | 全部 | 第二个 Dataset、条件字段练习 |

---

## 六、测试组织

```text
workshop/tests/
├── base.py                     AdminTestCase 基类
├── test_bootstrap.py      (13)  第 00-02 讲：安装、AppConfig、模板覆盖、seed_demo
├── test_backend_only.py   (16)  纯后台约定：/ 重定向、SITE_URL 禁用、无前台路由
├── test_config.py         (18)  第 03-05 讲：配置合并、颜色、each_context
├── test_navigation.py     (21)  第 06-07 讲：SIDEBAR、TABS
├── test_modeladmin.py     (24)  第 08-09 讲：MRO、@display
├── test_filters.py        (20)  第 10-11 讲：23 个类清单、26 个挂载项、覆盖完整性
├── test_actions.py        (32)  第 12-13 讲：四类动作、权限、dialog
├── test_forms_widgets.py  (34)  第 14 讲：字段映射、User 表单、monkeypatch
├── test_fields.py         (13)  第 14 讲 7.2-7.4：字段类、autocomplete、JSONSchema
├── test_inlines_layout.py (24)  第 15-16 讲：inline、条件字段、注入点
├── test_sections_datasets.py (25) 第 17-18 讲：Section、Dataset
├── test_dashboard_views.py   (44) 第 19 讲：回调、组件、自定义页、命令面板
├── test_components.py     (16)  第 19 讲 4.4：自定义组件、注册时机、渲染
└── test_review_regressions.py (25) 易错点回归：IGNORED_PARAMS / @display / horizontal
                             ────
                             325
```

跑单个讲：

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_actions --noinput
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_actions.ActionUrlTests --noinput
```

测试**只断言稳定信号**：

- ✅ class 名、上下文键、URL 可解析、`TemplateDoesNotExist` 是否发生
- ❌ 完整 HTML 快照（会随 Unfold 小版本漂移）

---

## 七、对照组：`settings_minimal`

本工程提供 `config/settings_minimal.py`，把 `UNFOLD = {}`：

```bash
PYTHONUTF8=1 "$PY" manage.py check --settings=config.settings_minimal
PYTHONUTF8=1 "$PY" manage.py runserver 127.0.0.1:8011 --settings=config.settings_minimal
```

用它对比：

| | `config.settings` | `config.settings_minimal` |
|---|---|---|
| 侧边栏 | 3 组自定义导航 | Django 默认 app_list |
| 站点名 | 自定义 | `None` → 默认 |
| 页签 | 2 组 | 无 |
| 仪表盘 | KPI 卡片 | 只有 app_list + history |
| 登录表单 | `TutorialAdminLoginForm` | `unfold.forms.AuthenticationForm` |

**注意**：`LOGIN.form` 在 `UnfoldAdminSite.__init__` 里读一次，
用 `override_settings` 改不生效（第 03 讲）。

---

## 八、本工程明确的边界

### 已验证

- 325 项测试全绿
- `manage.py check` 无 issue
- `makemigrations --check` 无变化
- 15 个后台 URL 全部 200（**超管**登录后；`demo` 是只读用户，不保证所有 URL 200）
- `/` 302 → `/admin/`（含 `follow=True` 的完整重定向链）
- 8 个 Unfold 特性在渲染出的 HTML 里有对应标记（具体断言见 `test_dashboard_views.py`）
- 讲义「待验证」项以各讲末尾清单为准；README 不再维护固定总数，避免与讲义漂移

### 验证状态（按原因分类）

每一讲末尾都有 `[x]`（已补测）与 `[ ]`（仍保留）的清单。下面只列**代表性**项目，
完整清单以讲义为准。保留项不是遗漏，而是在当前环境下确实无法验证。

#### A. 需要真实浏览器

Alpine.js 的显隐、Chart.js 的绘制、拖拽排序、Trix 编辑器、select2 的事件——
这些只能在有 DOM 和 JS 运行时验证。

| 讲 | 未验证项 |
|---|---|
| 05 | `oklch` 色板在旧版浏览器的降级表现 |
| 09 | `formatting="price"` 的右对齐**视觉效果**（class 已确认渲染） |
| 10 | facets 计数在下拉选项上的**渲染**（`?_facets=` 开关已确认可用） |
| 11 | `AutocompleteSelectFilter` 的前端搜索交互 |
| 16 | `warn_unsaved_form` 的 `beforeunload` 弹窗（类名已确认） |
| 16 | `changeform_condition` 在 `Select2Widget` 上的效果 |
| 17 | `height` 参数的可滚动效果（`max-height` + `sticky` 已确认） |
| 16 | 多个条件字段在真实交互中的联动（表达式已确认正确） |

#### B. 需要额外依赖

见本节末尾的「未验证（本机缺少可选依赖）」明细表。

#### C. 需要其他环境或额外用例

| 讲 | 未验证项 | 原因 |
|---|---|---|
| 00 / 01 / 02 | Unfold 在 Django 6.0 / 6.1 上的行为（覆盖数量、`ready()`） | 本机只有 Django 5.2.19 |
| 13 | `PermissionDenied` 在 `DEBUG=False` 下的 403 页面 | 需要真实 WSGI 服务 + 非超管 staff 账号 |
| 14 / 15 | `NonrelatedTabularInline` 的完整用例（类可用性与必需方法已确认） | 本工程未配置非关联 inline |
| 18 | Dataset 的 action 确认页（"未勾选"分支已测） | 未写"勾选后执行 action"的完整 POST 流程 |

> **说明**：`RangeNumericListFilter`、`IGNORED_PARAMS` 的累积语义、
> `@display` 的 `image` / `wrapper_class`、`list_filter_options.horizontal`
> 等条目在第二轮 review 中已被**实测推翻并订正**，对应结论固化在
> `workshop/tests/test_review_regressions.py`（25 项）。

### 设计取舍：这是一个纯后台模板

本工程**没有前台页面**，并且做了四处配套处理：

| 改动 | 原因 |
|---|---|
| `config/urls.py` 的 `/` 用 `RedirectView(pattern_name="admin:index", permanent=False)` | 纯后台不需要首页；用 `pattern_name` 而不是硬编码 `"/admin/"`，改前缀时自动跟随；`permanent=False` 避免 301 被浏览器长期缓存 |
| 删除 `workshop/views.py` | 不留"有前台视图但没路由"的死代码 |
| `SITE_URL: None` | 有值时登录页会出现 "Return to site"、用户下拉出现 "View site"，两者都指向 `/`，在纯后台项目里是死链 |
| `SITE_DROPDOWN` / `ACCOUNT.navigation` 改指向 `/admin/report/` | 原本都指向前台 `/` |

**一个容易漏的副作用**：`ACCOUNT.navigation` 一旦非空，Unfold 的
`account_links.html` 就走 `if` 分支，**跳过**默认渲染的"修改密码"链接。
所以配置里必须自己把 `/admin/password_change/` 补回来，否则用户会丢失改密码入口。
（`test_backend_only.py::test_account_links_render_instead` 固定了这一点。）

### 未验证（本机缺少可选依赖）

| 能力 | 缺少的包 |
|---|---|
| `unfold.layout`（Submit / Button / FieldsetSubheader / Hr） | `django-crispy-forms` |
| `contrib.import_export` | `django-import-export` |
| `contrib.guardian` | `django-guardian` |
| `contrib.simple_history` | `django-simple-history` |
| `contrib.constance` | `django-constance` |
| `contrib.hijack` | `django-hijack` |
| `contrib.reversion` / `reversion_compare` | `django-reversion` / `-compare` |
| `contrib.waffle` | `django-waffle` |
| `contrib.location_field` | `django-location-field` |
| `jinja2` backend 下 Unfold 是否可用 | `jinja2` |
| `JSONSchemaField` | `jsonschema`（extra） |
| `django-money` 的 widget | `django-money` |
| 嵌套 inline（`inlines` 里再套） | — （有实现，本工程未启用） |
| `NonrelatedTabularInline` | — （有实现，本工程未启用） |

### 刻意没做

- 不引入任何图片 / 字体文件（`SITE_ICON` / `SITE_LOGO` 留空）
- 不使用 `ImageField` / `FileField`（避免 `MEDIA_ROOT` 干扰）
- 不覆盖 `admin/base.html`（只覆盖 `base_site.html` 与 `index.html`）
- 不修改同级的 `environment.yml` / `environment-linux.yml`（它们属于 `django/` 项目，与本教程无关）
- **不提供任何前台页面**（`/` 重定向到 `/admin/`，见第八节）

---

## 九、常用命令速查

```bash
cd django-unfold
PY="C:/Users/helin/.conda/envs/django52/python.exe"

# 检查
PYTHONUTF8=1 "$PY" manage.py check
PYTHONUTF8=1 "$PY" manage.py makemigrations --check --dry-run

# 数据库
PYTHONUTF8=1 "$PY" manage.py migrate
PYTHONUTF8=1 "$PY" manage.py seed_demo
PYTHONUTF8=1 "$PY" manage.py seed_demo --wipe --tasks 80

# 测试
PYTHONUTF8=1 "$PY" manage.py test --noinput
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_config --noinput
PYTHONUTF8=1 "$PY" docs/verify.py

# 服务
PYTHONUTF8=1 "$PY" manage.py runserver 127.0.0.1:8010
PYTHONUTF8=1 "$PY" manage.py runserver 127.0.0.1:8011 --settings=config.settings_minimal

# 静态文件
PYTHONUTF8=1 "$PY" manage.py findstatic unfold/css/styles.css

# Shell
PYTHONUTF8=1 "$PY" manage.py shell
```

### 关键页面

| 地址 | 内容 |
|---|---|
| `/` | **302 → `/admin/`**（纯后台，无前台页面） |
| `/admin/` | 仪表盘（KPI 卡片 + tracker + app_list） |
| `/admin/workshop/project/` | 项目列表（`@display` 全参数 + `list_before/after` 注入） |
| `/admin/workshop/project/<id>/change/` | 字段集页签 + 条件字段 + 4 个注入点 + inline + dataset |
| `/admin/workshop/task/` | 任务列表（14 个过滤器 + 模型级页签 + 行内 Section） |
| `/admin/workshop/task/<id>/change/` | 四类动作 + dialog + 条件字段 + 行内展开 |
| `/admin/workshop/tag/` | 唯一使用 **Django 原生** ModelAdmin 的模型（对照组） |
| `/admin/auth/user/` | Unfold 三件套表单 |
| `/admin/report/` | 自定义页（`SITE_VIEWS`） |
| `/admin/login/` | 自定义登录表单（模板只渲染 2 个字段，见第 14 讲） |
| `/admin/search/?s=task` | 命令面板结果（HTMX 片段） |

---

## 十、写作约定

每讲的固定结构：

1. `# 第 NN 讲：标题`
2. 引用块：前置知识 / 环境基准 / 阅读层级
3. `## 1. 目标与边界` — 编号问题 + "不在本讲"
4. `## 2. 源码：...` — 直接贴 `site-packages` 的代码
5. `## 3..N` — 逐层展开
6. `## N. 可重复实验` — 「作者已完成的验证」+「学习者在隔离环境验证」+「不要做的事」
7. `## N. 常见误区` — 表格
8. `## N. 熟练使用清单` — checkbox
9. `## N. 自测与独立任务` — 含「待验证」复选框
10. `## 下一讲`

**硬约束**：

- 所有"已验证"结论都对应本机跑过的命令
- 未执行的一律写成 `[ ]` 待验证项
- 优先用符号名（类名/方法名/配置键）定位；确需行号时标注“核对时行号”，
  并接受它会随版本漂移。可自动化的计数用 `docs/verify.py` 固定。
- 每条**可自动验证**的断言尽量对应到 `workshop/tests/` 里的一个测试；
  纯视觉/浏览器项保留为 `[ ]`。

---

## 十一、升级 Django 或 Unfold 之后

本教程的每个数字都锚定在 **Python 3.12.16 / Django 5.2.19 / django-unfold 0.110.1**。
升级后**一定会有结论漂移**，按下面的顺序检查，能最快定位到受影响的讲。

### 1. 先跑两个自动化检查

```bash
PYTHONUTF8=1 "$PY" docs/verify.py        # 计数类结论：39 键 / 28 模板 / 23 过滤器 / 31 配置项
PYTHONUTF8=1 "$PY" manage.py test --noinput   # 行为类结论：325 项
```

`verify.py` 的每一条 FAIL 都直接告诉你**哪个数字变了**，对照下表即可定位到讲：

| verify.py 断言 | 漂移后要复查 |
|---|---|
| `each_context 键数` / `data 字典键数` | 第 04 讲（可能新增了模板变量） |
| `admin 模板总数` / `覆盖数` / `新增数` | 第 00、02 讲（上游增删了模板） |
| `unfold/templates 总数` | 第 02 讲第 6 节的目录表 |
| `过滤器类数` | 第 10 讲第 3 节的类清单 |
| `组件模板数` | 第 19 讲第 4 节的组件树 |
| `CONFIG_DEFAULTS 顶层键` | 第 03 讲（可能新增配置项） |
| `测试方法数` | README 第六节的测试分布表 |
| `list_display_links ⊆ list_display` | 第 08 讲第 7 节（Unfold 掩盖的检查） |
| `@display 参数个数` | 第 09 讲第 2 节的参数表 |

### 2. 重点复查「依赖上游具体行为」的结论

这几条是**实证结论**，不是文档抄来的，上游一改就会失效。
它们都固化在 `workshop/tests/test_review_regressions.py`（25 项），
跑测试就能发现：

| 结论 | 依据 | 讲 |
|---|---|---|
| `image=True` 是**死参数**（只写不读） | 全包 grep 只有 `decorators.py` 写入 | 09 |
| `wrapper_class` 作用在 `<th>` 而非 `<td>` | `unfold_list.py` 只在 `result_headers` 读 | 09 |
| `IGNORED_PARAMS` **不随请求累积** | 每次请求重建 | 08、18 |
| `RangeNumericListFilter` 是 **Simple** 过滤器，必须子类化 | `issubclass` 实测 | 11 |
| `chart` 组件的 `data` 必须是 **JSON 字符串** | 模板里是 `data-value="{{ data }}"` | 19 |
| `NonrelatedTabularInline` 需实现 2 个方法 | 源码是 `raise NotImplementedError` | 15 |

### 3. 复查「行号无关但版本敏感」的章节

- 第 01 讲：`unfold/apps.py` 的 `ready()` 行为、`UnfoldAdminSite` 替换时机
- 第 03 讲：`LOGIN.form` 在 `__init__` 里**只读一次**（重启才生效）
- 第 02 讲：`INSTALLED_APPS` 顺序决定模板命中，`DIRS` 优先于 `APP_DIRS`
- 第 18 讲：Dataset 的参数名是 `<model>-q` / `<model>-p`（带连字符）

### 4. 升级后仍**不需要**改的

- 本工程任何 `ModelAdmin` 都不用改（Unfold 的 API 面很稳定）
- `docs/verify.py` 里的**断言值**才需要跟着改（改一处，全库一致）
- 若只是小版本升级（如 0.110.1 → 0.110.x），通常只有计数类会变

> **建议**：升级时把 `requirements.txt` 与 `verify.py` 的期望值**一起**改，
> 并把这次升级的差异记在第 19 讲末尾的「课程结束」下方，形成版本沿革。

---

## 十二、致谢与参考

- 官方文档：<https://unfoldadmin.com/docs/>
- 官方 demo（覆盖全部 `contrib` 集成）：<https://github.com/unfoldadmin/formula>
- 上游仓库：<https://github.com/unfoldadmin/django-unfold>
- 姊妹教程：同目录下的 `django-learning/docs/lessons/`（Django 本身的 25 讲）

本教程的写法、讲义结构与测试组织参考了 `django-learning`，
但对象从 `site-packages/django` 换成了 `site-packages/unfold`。