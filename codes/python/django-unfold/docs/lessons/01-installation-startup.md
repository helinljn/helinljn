# 第 01 讲：安装与启动链路——`apps.py` 那 20 行到底做了什么

> 前置知识：Django AppConfig、`django.setup()` 的 `apps.populate()` 流程。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`apps.py` 全文 + `UnfoldAdminSite.__init__`；【暂缓】`sites.py` 其余方法（第 04 讲）。

## 1. 目标与边界

本讲回答：

1. "把 `'unfold'` 加到 `INSTALLED_APPS` 第一位"这一个动作，究竟触发了什么？
2. 为什么 `urls.py` 里的 `admin.site.urls` **一个字都不用改**？
3. `admin.site` 和 `admin.sites.site` 为什么要一起替换？
4. 为什么"只装不继承"时表单会没有样式？
5. `contrib.*` 三个包分别在什么位置起作用？

**不在本讲**：`UNFOLD` 配置字典（第 03 讲）、`each_context` 的 39 个变量（第 04 讲）。

## 2. 源码：`unfold/apps.py` 全文

文件位于 `site-packages/unfold/apps.py`，**总共 20 行**：

```python
from django.apps import AppConfig
from django.contrib import admin
from django.contrib.admin import sites

from unfold.sites import UnfoldAdminSite


class DefaultAppConfig(AppConfig):
    name = "unfold"
    default = True

    def ready(self):
        site = UnfoldAdminSite()

        admin.site = site
        sites.site = site


class BasicAppConfig(AppConfig):
    name = "unfold"
```

### 2.1 `default = True` 的作用

Django 在 `INSTALLED_APPS` 里看到裸字符串 `'unfold'` 时，会去找
`unfold.apps` 里**默认**的 AppConfig。`default = True` 就是标记这个类的：

```text
django/apps/config.py :: AppConfig.create()
    entry = 'unfold'
    mod = import_module('unfold')
    app_config_class = <默认类>
       # 遍历 unfold.apps 里所有 AppConfig 子类，
       # 找 default is True 的那个 → DefaultAppConfig
```

所以本工程 `INSTALLED_APPS` 里写的是 `"unfold"`，实际生效的是 `DefaultAppConfig`。
如果把 `'unfold'` 写成点分路径 `'unfold.apps.BasicAppConfig'`，`ready()` 不会执行，
`admin.site` 就不会被替换 —— 页面退回 Django 原生外观，且不会报任何错。

这是第一个坑：**拼错的 AppConfig 路径不会报错，只会静默失效**。

### 2.2 `ready()` 的时机

`django.setup()` → `apps.populate(INSTALLED_APPS)` → 按顺序对每个 app 调用
`app_config.ready()`。`unfold` 排在 `django.contrib.admin` **之前**，所以：

```text
1. unfold.apps.DefaultAppConfig.ready()
       admin.site = UnfoldAdminSite()
       admin.sites.site = 同一个实例
2. django.contrib.admin.apps.AdminConfig.ready()
       autodiscover()          ← 导入各 app 的 admin.py
```

第 2 步的 `autodiscover` 会用 `site` 参数去注册模型，而那个 `site` 已经是 Unfold 版本了。
**顺序错了，替换就白做**——这也是"`'unfold'` 必须放第一位"的真正原因。

### 2.3 为什么两个名字都要改

Python 里有两份引用指向同一个对象：

```python
# django/contrib/admin/sites.py 文件末尾
site = DefaultAdminSite()

# django/contrib/admin/__init__.py
from django.contrib.admin.sites import site          # ← 模块级引用
```

`admin.site = site` 只改了 `django.contrib.admin` 这个**模块的命名空间**。
`django.contrib.admin.sites.site` 仍然指向旧的 `DefaultAdminSite()` 实例。

后果是：任何 `from django.contrib.admin.sites import site` 的第三方包，
拿到的还是旧对象，它渲染出来的页面不会套 Unfold 模板。Unfold 同时改两处，
就是为了堵住这个口子。

本工程的测试把这件事固定下来：

```python
# workshop/tests/test_bootstrap.py
def test_sites_module_site_is_replaced_too(self):
    self.assertIs(sites.site, admin.site)
```

### 2.4 `UnfoldAdminSite.__init__`：进程启动时才读配置

`sites.py` 里：

```python
class UnfoldAdminSite(AdminSite):
    default_site = "unfold.admin.UnfoldAdminSite"
    settings_name = "UNFOLD"

    def __init__(self, name="admin"):
        from unfold.forms import AuthenticationForm

        super().__init__(name)

        custom_login_form = get_config(self.settings_name)["LOGIN"]["form"]

        if custom_login_form is not None:
            self.login_form = import_string(custom_login_form)
        elif self.login_form is None:
            self.login_form = AuthenticationForm
```

两个必须记住的事实：

1. **`UNFOLD["LOGIN"]["form"]` 在进程启动时读取一次**。之后用 `override_settings`
   修改它**不会生效**，因为 `admin.site` 已经实例化完毕。本工程专门在
   `config/settings.py` 的注释里写了这一点。
2. `default_site` 的字符串是 `"unfold.admin.UnfoldAdminSite"`，但 `unfold/admin.py`
   里**没有**这个类（它在 `unfold/sites.py`）。这不影响运行，因为 `default_site`
   只在 `admin.autodiscover()` 那种"延迟创建 site"的路径上被 `import_string` 使用；
   而 Unfold 走的是**立即创建**的路子。这是包内的一个小瑕疵，值得知道但不用修。

## 3. "只装不继承"会发生什么

官方文档 FAQ 的第一条是"Form fields seems to be unstyled"，
原因就是 chapter 3 那句"Using the default admin class will result in unstyled forms"。

具体机制：Django 的 `admin.ModelAdmin.formfield_for_dbfield()` 会给字段套上
**Django 原生 widget**（`AdminTextInputWidget` 等）。Unfold 的样式来自它自己那套
带 Tailwind 类名的 widget（`UnfoldAdminTextInputWidget`）。而"套哪个 widget"
由 `ModelAdmin` 的 `formfield_for_dbfield` 决定。

所以：

```text
继承 unfold.admin.ModelAdmin
    → FormFieldModelAdminMixin.formfield_for_dbfield()
        → 查 FORMFIELD_OVERRIDES 表
            → 返回 UnfoldAdminTextInputWidget 等
                → 有 class="border border-base-200 bg-white ..."
                    → 有样式

继承 django.contrib.admin.ModelAdmin
    → Django 的 formfield_for_dbfield()
        → 返回 AdminTextInputWidget
            → 没有 Tailwind 类
                → 看起来"没样式"（其实模板是 Unfold 的，只是控件 class 对不上）
```

本工程的 `workshop/admin.py` 里故意保留了 `TagAdmin(admin.ModelAdmin)`：

```python
@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):   # ← 故意用 Django 原生类
    search_fields = ("name", "description")
    list_display = ("name", "description")
```

第 09 讲会用它的 changelist 和 Unfold 版做对比。

## 4. 三个 `contrib` 包的安装位置

`config/settings.py`：

```python
INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "unfold.contrib.inlines",
    "django.contrib.admin",
    ...
]
```

它们的 AppConfig 都很薄，只有 `name` 和 `label`：

```python
# unfold/contrib/filters/apps.py
class DefaultAppConfig(AppConfig):
    name = "unfold.contrib.filters"
    label = "unfold_filters"
```

**为什么必须显式安装**：Django 的模板加载器只收集 `INSTALLED_APPS` 里每个 app 的
`templates/` 目录。`unfold.contrib.filters` 的模板放在
`unfold/contrib/filters/templates/unfold/filters/*.html`，如果这个 app 没装，
模板**根本不会被找到**，过滤器渲染时会抛 `TemplateDoesNotExist`。

实测（本工程第 01 讲测试）：

```python
def test_contrib_filter_templates_resolve(self):
    for name in ("unfold/filters/filters_field.html",
                 "unfold/filters/filters_numeric_slider.html",
                 "unfold/filters/filters_date_range.html"):
        self.assertIn("unfold", get_template(name).origin.name.replace("\\", "/"))
```

代价是要多写三行 `INSTALLED_APPS`。用不到就删掉，不会有副作用。

## 5. 启动链路的完整时序

```text
manage.py
  └─ os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
  └─ execute_from_command_line(sys.argv)
       └─ django.setup()
            └─ apps.populate(settings.INSTALLED_APPS)
                 ├─ 'unfold'                      → DefaultAppConfig.ready()
                 │      admin.site = UnfoldAdminSite()
                 │      sites.site = 同一实例
                 │      UnfoldAdminSite.__init__ 读 UNFOLD["LOGIN"]["form"]
                 ├─ 'unfold.contrib.filters'      → 注册 label=unfold_filters
                 ├─ 'unfold.contrib.forms'        → 注册 label=unfold_forms
                 ├─ 'unfold.contrib.inlines'      → 注册 label=unfold_inlines
                 ├─ 'django.contrib.admin'        → AdminConfig.ready()
                 │      autodiscover() → 导入 workshop/admin.py 等
                 │                      → @admin.register(...) 注册到 Unfold 版 site
                 ├─ 'workshop'
                 └─ 'accounts'                    → accounts/admin.py
                        admin.site.unregister(User); admin.site.unregister(Group)
                        @admin.register(User) 用 unfold.forms 三件套重新注册
```

## 6. URL 配置为什么不用改

本工程的 `config/urls.py`：

```python
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    # 纯后台项目：根路径直接 302 到 /admin/
    path("",
         RedirectView.as_view(pattern_name="admin:index", permanent=False),
         name="index"),
    path("admin/", admin.site.urls),   # ← 和标准 startproject 完全一样
    path("accounts/", include("django.contrib.auth.urls")),
]
```

**与 Unfold 有关的那一行没有改动**：`path("admin/", admin.site.urls)`。

`admin.site` 在 `urls.py` **被导入时**求值。此时 `django.setup()` 早已完成，
`admin.site` 已经是 `UnfoldAdminSite` 实例。所以这一行拿到的就是新 site。

如果换成 `from django.contrib.admin.sites import site` 再 `site.urls`，
只要 `'unfold'` 装在 `'django.contrib.admin'` 之前，也一样拿到新实例——
这就是 `sites.site` 也被替换的意义。

### 6.1 关于根路径重定向

本工程是**后台演示模板，没有前台页面**，所以 `""` 交给 `RedirectView`：

| 选择 | 理由 |
|---|---|
| `pattern_name="admin:index"` | 不用硬编码 `"/admin/"`；将来改 admin 前缀时这里自动跟随 |
| `permanent=False`（302） | 301 会被浏览器长期缓存，以后真要加前台首页时极难排查 |
| `name="index"` | 保留这个 URL 名，避免其它地方 `reverse("index")` 断掉 |

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
r = Client().get('/')
print(r.status_code, r['Location'])
"
# 302 /admin/
```

配套改动见第 05 讲的 6.4 / 6.5 两节（`SITE_URL` 置空、`ACCOUNT.navigation` 改指向）。

## 7. 可重复实验

### 7.1 作者已完成的验证（本机）

```bash
cd django-unfold
PY="C:/Users/helin/.conda/envs/django52/python.exe"

# ① admin.site 的类型
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.contrib.admin import sites
print('admin.site ->', type(admin.site).__module__ + '.' + type(admin.site).__name__)
print('sites.site ->', type(sites.site).__name__)
print('同一对象 ->', sites.site is admin.site)
print('已注册模型 ->', [m.__name__ for m in admin.site._registry])
"
```

实际输出：

```text
admin.site -> unfold.sites.UnfoldAdminSite
sites.site -> UnfoldAdminSite
同一对象 -> True
已注册模型 -> ['User', 'Group', 'Tag', 'Project', 'Task', 'Comment', 'WeeklyReport']
```

```bash
# ② 三个 contrib 是否装上了
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.apps import apps
labels = {c.label for c in apps.get_app_configs()}
for l in ('unfold','unfold_filters','unfold_forms','unfold_inlines'):
    print(f'{l:16}', l in labels)
"
```

```bash
# ③ 只装不继承的对照（TagAdmin 用 Django 原生 ModelAdmin）
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from workshop.admin import TagAdmin
print('TagAdmin 的 MRO:', [c.__name__ for c in TagAdmin.__mro__[:4]])
"
```

```bash
# ④ 测试
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_bootstrap --noinput
# Ran 13 tests ... OK
```

```bash
# ⑤ 根路径重定向（本工程是纯后台，没有前台页面）
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
r = Client().get('/')
print('状态码:', r.status_code, ' 目标:', r['Location'])
r2 = Client().get('/', follow=True)
print('重定向链:', r2.redirect_chain)
"
# 状态码: 302  目标: /admin/
# 重定向链: [('/admin/', 302), ('/admin/login/?next=/admin/', 302)]
```

（未登录时第二跳是 admin 自己的登录重定向，属于正常行为。）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_backend_only --noinput
# Ran 16 tests ... OK
```

### 7.2 学习者在隔离环境验证

1. **故意改错 AppConfig**：把 `INSTALLED_APPS` 里的 `"unfold"` 改成
   `"unfold.apps.BasicAppConfig"`，然后访问 `/admin/`。观察：
   - 是否报错？（不报）
   - 页面是否还是 Unfold 的样子？（不是）
   - `admin.site` 的类型是什么？（`DefaultAdminSite`）

   改回来再验证一次。这个实验能让你永久记住"静默失效"这个特性。

2. **故意调换顺序**：把 `"unfold"` 移到 `"django.contrib.admin"` 之后，观察
   页面样式。然后检查 `admin.site` 的类型——它**仍然**是 `UnfoldAdminSite`
   （因为 `ready()` 照样执行），但 `autodiscover` 早于它，模型注册到了旧 site。
   这说明"顺序"影响的是**模板命中**与**注册时机**，不只是类型。

3. **对照配置**：本工程提供了 `config/settings_minimal.py`：

   ```bash
   PYTHONUTF8=1 "$PY" manage.py check --settings=config.settings_minimal
   PYTHONUTF8=1 "$PY" manage.py runserver 127.0.0.1:8011 --settings=config.settings_minimal
   ```

   它把 `UNFOLD = {}`，于是所有文案、侧边栏、页签都走默认值。
   你会看到侧边栏退化成 Django 默认的 app_list。

### 7.3 不要做的事

- 不要在 `unfold/__init__.py` 里加东西：它是 0 行的空文件，任何导入都可能引入
  循环依赖（`apps.py` → `sites.py` → `forms.py` → `widgets.py` 已经足够深）。
- 不要在两个地方创建 `UnfoldAdminSite`：`ready()` 里创建的那个才是生效的。
  如果你在 `urls.py` 里 `UnfoldAdminSite()` 新建一个，会得到两个互不相通的
  registry。**实测数字**：全局 site 有 **7** 个模型，新建的实例是 **0** 个，
  且 `admin.site` 仍指向旧实例（详见第 10 节补测记录）。

## 8. 常见误区

| 误区 | 事实 |
|---|---|
| "`'unfold'` 放哪都行" | 必须在 `django.contrib.admin` 之前，否则模板命中与注册时机都错 |
| "`unfold.apps.BasicAppConfig` 和默认配置一样" | 它没有 `ready()`，`admin.site` 不会被替换 |
| "改了 `UNFOLD['LOGIN']['form']` 重启都不用" | 它在 `__init__` 里读一次，改完必须重启进程 |
| "只要装了 Unfold，我的 ModelAdmin 就有样式" | 必须继承 `unfold.admin.ModelAdmin` |
| "contrib 包是可选的，所以装了也没用" | 装了就提供模板与类，不装则 `TemplateDoesNotExist` |
| "`default_site` 指向 `unfold.admin.UnfoldAdminSite`，所以那里有个类" | 那是个无效路径，实际类在 `unfold/sites.py` |

## 9. 熟练使用清单

- [ ] 能背出 `ready()` 的四行代码，并解释 `sites.site` 那行存在的理由
- [ ] 能解释 `default = True` 的作用，并说出写错路径的后果
- [ ] 能在 30 秒内查出 `admin.site` 的实际类型
- [ ] 能说清 `contrib.*` 为什么必须显式安装
- [ ] 能解释为什么 `urls.py` 的 `admin.site.urls` 一行都不用改
- [ ] 知道本工程的 `/` 是 `RedirectView` 而不是视图，并能说出为什么用 `pattern_name`
- [ ] 知道 `permanent=False` 被选中的理由

## 10. 自测与独立任务

**自测**

1. 如果 `INSTALLED_APPS` 里同时写了 `"unfold"` 和 `"unfold.apps.DefaultAppConfig"`，
   会发生什么？
2. `UnfoldAdminSite.__init__` 里 `elif self.login_form is None` 这个分支什么时候会走到？
3. 为什么 `autodiscover()` 必须在 `ready()` **之后**执行才有效？如果 `unfold` 排在
   `django.contrib.admin` 后面，模型注册到哪个 site 上？

**独立任务**

写一个 20 行以内的脚本，打印出：

- `admin.site` 的类型与 `settings_name`；
- 当前进程里所有 label 以 `unfold` 开头的 AppConfig 及其 `path`；
- `admin.site._registry` 里每个模型的 `app_label.model_name`。

要求不修改任何工程文件，用 `manage.py shell -c` 或独立脚本都可以。

**待验证 / 已补测**

- [ ] 在 Django 6.0 / 6.1 上（Unfold METADATA 声称支持）验证 `ready()` 行为是否一致
      （本机只有 5.2.19，**无法验证**）
- [x] `UnfoldAdminSite` 被实例化两次时 registry 的实际表现 —— **已验证**
- [x] `LOGIN.form` 用 `override_settings` 不生效、重启后生效 —— **已验证**

### ① `UnfoldAdminSite` 实例化两次

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from unfold.sites import UnfoldAdminSite
raw = UnfoldAdminSite()
print('全局 site 的 registry 模型数:', len(admin.site._registry))
print('新建 site 的 registry 模型数  :', len(raw._registry))
print('两者是同一对象吗:', raw is admin.site)
"
```

实际输出：

```text
全局 site 的 registry 模型数: 7
新建 site 的 registry 模型数  : 0
两者是同一对象吗: False
```

**结论**：第 7.3 节提到的坑是真的。新建的 `UnfoldAdminSite` 是一个**空 registry**：

- `ready()` 里创建的那个实例由 `autodiscover()` 填充了 7 个模型
- 你在 `urls.py` 里 `UnfoldAdminSite()` 新建的那个**一个模型都没有**
- 它的侧边栏、app_list、`/admin/` 首页全部是空的

而且 `admin.site` 仍然是原来那个，你的新实例只是"多出来一个没人用的对象"。
要定制 site，正确做法是**子类化 + 通过 AppConfig 指定**，不是 new 一个。

### ② `LOGIN.form` 的生效时机

同一进程内（`override_settings`）：

```text
当前 login_form: TutorialAdminLoginForm
override 后    : TutorialAdminLoginForm (不变)
```

新进程内（用临时 settings 把 `UNFOLD["LOGIN"]["form"]` 设为 `None`）：

```text
新进程内的 login_form: AuthenticationForm
```

**结论**：`LOGIN.form` 在 `UnfoldAdminSite.__init__` 里读**一次**。

| 场景 | 是否生效 |
|---|---|
| 改 `settings.py` + 重启进程 | ✅ 生效 |
| `override_settings(UNFOLD={...})` | ❌ 不生效 |
| 直接改 `settings.UNFOLD` 深层字典 | ❌ 不生效（`login_form` 已绑定） |

复现方式：把 `UNFOLD` 的 `LOGIN.form` 写到临时 settings 模块里，
用 `DJANGO_SETTINGS_MODULE=<临时模块>` 起一个新进程（上面的补测就是这么做的）。

## 下一讲

[第 02 讲：模板覆盖机制](02-template-override.md)。
解释"为什么 Unfold 能改掉后台样子"——答案不在 Python 里，而在 Django 的模板加载器里。