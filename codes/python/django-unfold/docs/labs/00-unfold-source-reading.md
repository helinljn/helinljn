# 实验手册 00：如何阅读 `site-packages/unfold`

> 本手册不绑定某一讲，而是提供**可复用的调查方法**。
> 每一讲里的"源码定位"都用这套方法完成。

## 1. 定位包的位置

不要凭记忆写路径，让解释器告诉你：

```bash
cd django-unfold
PY="C:/Users/helin/.conda/envs/django52/python.exe"
PYTHONUTF8=1 "$PY" -c "import unfold; print(unfold.__file__)"
```

预期输出（本机）：

```text
C:\Users\helin\.conda\envs\django52\Lib\site-packages\unfold\__init__.py
```

**注意**：`unfold/__init__.py` 是 **0 行**的空文件。真正的入口是 `apps.py`。

## 2. 三个必会的调查命令

### 2.1 看某个符号在哪定义

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
import inspect, unfold.admin
print(inspect.getsourcefile(unfold.admin.ModelAdmin))
print(inspect.getsourcelines(unfold.admin.ModelAdmin)[1])
"
```

输出：

```text
...\unfold\admin.py
57
```

### 2.2 看某个模块导出了什么

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
import unfold.sites, inspect
names = [n for n, v in vars(unfold.sites).items() if not n.startswith('_')]
print(names)
"
```

### 2.3 看一个类的方法清单

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
from unfold.sites import UnfoldAdminSite
import inspect
for name, fn in inspect.getmembers(UnfoldAdminSite, inspect.isfunction):
    if not name.startswith('__'):
        print(f'  {name}')
"
```

## 3. 模板的定位

### 3.1 某个模板实际由谁提供

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.template.loader import get_template
for n in ('admin/base.html', 'admin/change_list.html',
          'unfold/helpers/navigation.html',
          'unfold/filters/filters_field.html'):
    print(f'{n:40}', get_template(n).origin.name)
"
```

### 3.2 列出某个目录的全部模板

```bash
PYTHONUTF8=1 "$PY" -c "
from pathlib import Path
import unfold
root = Path(unfold.__file__).parent / 'templates' / 'admin'
for p in sorted(root.rglob('*.html')):
    print(p.relative_to(root))
"
```

## 4. 配置的定位

### 4.1 看默认配置

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.settings import CONFIG_DEFAULTS
for k in sorted(CONFIG_DEFAULTS):
    print(k, '=', repr(CONFIG_DEFAULTS[k])[:60])
"
```

### 4.2 看合并后的结果

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.settings import get_config
import json
cfg = get_config()
print(json.dumps({k: cfg[k] for k in ('SITE_TITLE','SIDEBAR','COMMAND')},
                 ensure_ascii=False, indent=2, default=str))
"
```

### 4.3 看某个配置在源码里被读了几次

```bash
PYTHONUTF8=1 "$PY" -c "
from pathlib import Path
import unfold, re
root = Path(unfold.__file__).parent
for p in sorted(root.rglob('*.py')):
    if '__pycache__' in str(p):
        continue
    text = p.read_text(encoding='utf-8')
    hits = re.findall(r'_get_config\(\"([A-Z_]+)\"', text)
    if hits:
        print(p.relative_to(root), sorted(set(hits)))
"
```

## 5. VS Code 里 Step Into 进 `site-packages`

### 5.1 关键设置

`.vscode/launch.json` 已经配好：

```json
{
    "justMyCode": false,
    "django": true,
    "console": "integratedTerminal"
}
```

**`justMyCode: false` 是必须的**。默认 `true` 时调试器会跳过
`site-packages` 里的代码，你就进不去 Unfold 了。

### 5.2 四个推荐断点

按"从外到内"的顺序：

```text
① unfold/sites.py :: each_context          每次请求的上下文装配
② unfold/sites.py :: get_sidebar_list      侧边栏生成
③ unfold/admin.py :: ModelAdmin.get_urls   动作 URL 生成
④ unfold/templatetags/unfold.py :: do_component   组件渲染
```

### 5.3 变量查看技巧

在 `each_context` 断点处：

- `request.path` — 当前页面
- `data` — Unfold 注入的 32 个键（29 新增 + 3 覆盖）
- `result` — 合并后的 39 个键

在 `get_urls` 断点处：

- `custom_urls` / `action_row_urls` / `actions_list_urls` / `action_detail_urls` — 四类 URL 列表
- 注意：代码里 `action_row_urls` 定义在 `actions_detail_urls` 之后，但 `get_urls()`
  返回顺序是 `custom_urls + action_row_urls + actions_list_urls + action_detail_urls + urls`，
  所以 row 实际注册在 detail **之前**；同路径会先命中 row。

## 6. 一个完整的调查示例：`site_title` 从哪来

目标：搞清楚页面上显示的站点标题来自哪里。

```text
① 模板：unfold/templates/unfold/helpers/site_branding.html
       {{ site_header|default:_('Django administration') }}
       → 用的是 site_header，不是 site_title

② 上下文：unfold/sites.py::each_context
       "site_header": self._get_config("SITE_HEADER", request)

③ 配置读取：unfold/sites.py::_get_config
       config = get_config(self.settings_name)
       if key in config and config[key]: return self._get_value(config[key], *args)

④ 默认值：unfold/settings.py::CONFIG_DEFAULTS
       "SITE_HEADER": None

⑤ 我们的覆盖：config/settings.py
       "SITE_HEADER": "Django Unfold 学习工程"
```

**验证**：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib import admin
from django.test import RequestFactory
from django.contrib.auth.models import AnonymousUser
r = RequestFactory().get('/admin/'); r.user = AnonymousUser()
print('site_header =', admin.site.each_context(r)['site_header'])
"
```

### 6.1 一个反直觉的发现

`site_title` 和 `site_header` 是**两个不同的变量**：

| 变量 | 用在 |
|---|---|
| `site_header` | 侧边栏顶部的站点名（`site_branding.html`） |
| `site_title` | `<title>` 标签的后缀（`base.html` / `login.html`） |

本工程：

```python
"SITE_TITLE": "Unfold 教程后台",       # <title> 里
"SITE_HEADER": "Django Unfold 学习工程",  # 侧边栏里
```

实测 `<title>`：

```html
<title>[TUT]  登录 | Unfold 教程后台</title>
```

结构是 `{{ environment_title_prefix }} {% block title %} | {{ site_title }}`。

## 7. 三个"静默失效"的排查流程

Unfold 的很多问题不报错，只是"不生效"。下面是排查顺序。

### 7.1 模板没生效

```text
① get_template(name).origin.name 是不是 unfold？
   → 不是：检查 INSTALLED_APPS 顺序（第 02 讲）
② 是：检查你的覆盖模板有没有 {% extends %} 且是第一个标签
③ 检查父模板的 block 有没有 {{ block.super }}
④ 检查 is_popup 等条件
```

### 7.2 配置没生效

```text
① get_config() 里的值对不对？
   → 不对：检查 settings 层的合并（不是 get_config 的问题）
② 对，但页面没变：检查配置读取的**时机**
   → LOGIN.form 是启动时读一次（第 03 讲）
③ 时机对：检查有没有对应的模板读这个变量
```

### 7.3 表单没样式

```text
① ModelAdmin 是不是继承 unfold.admin.ModelAdmin？
   → 不是：这是最常见的原因（第 01 讲）
② 是：formfield_overrides 有没有被覆盖？
③ 有：检查是不是被更具体的规则（ModelForm.Meta.widgets）盖掉了（第 14 讲）
④ 都没有：检查该字段类型在 FORMFIELD_OVERRIDES 里吗（第 14 讲）
```

## 8. 测试驱动阅读法

本工程的做法：**先写断言，再看源码为什么满足它**。

### 8.1 一个例子

第 04 讲要求"`each_context` 有 39 个键"。做法是：

```python
# 1. 先写一个计数测试
def test_each_context_key_count(self):
    self.assertEqual(len(self._context()), 39)

# 2. 跑，看实际数字
#    实际是 39：8 个 Django 键 + 32 个 data 键 − 3 个共享覆盖 + 2 个 callback

# 3. 如果数出 41，通常是重复计了 data 里的 3 个共享键，
#    或把 GLOBAL_CALLBACK 的两个键又算进了 data

# 4. 修正断言或修正理解
self.assertEqual(len(self._context()), 39)   # 8 + 32 - 3 + 2
```

### 8.2 本工程的测试分层

```text
SimpleTestCase   — 纯逻辑（MRO、配置合并、颜色转换、组件渲染）
TestCase         — 需要数据库（changelist、changeform、动作执行）
AdminTestCase    — 自带超管 + 一条 Task 数据（自定义基类）
```

`workshop/tests/base.py` 里的 `AdminTestCase` 是所有需要数据库的测试的基类。

## 9. 常见调查误区

| 做法 | 问题 |
|---|---|
| 在 `site-packages` 里加 `print` | 升级丢失，且影响所有项目 |
| 直接 `new RangeNumericFilter(...)` 测试 | 会先撞上父类的 `title` 校验（第 11 讲） |
| 只看 `__init__.py` | Unfold 的 `__init__.py` 是空的，逻辑在 `apps.py` |
| 从 `widgets.py` 开始读 | 1043 行全是 CSS 类名，知识密度低 |
| 读官方文档代替读源码 | 文档说"可以配置"，源码说"什么条件下不生效" |

## 10. 一份完整的"新特性调查清单"

遇到一个没用过的 Unfold 特性时，按这个顺序调查：

```
[ ] 1. 配置键叫什么？在 CONFIG_DEFAULTS 里吗？
[ ] 2. 谁读它？（grep _get_config / get_config）
[ ] 3. 读到后交给哪个模板？
[ ] 4. 模板里怎么用？（{% if %} / {{ }} / {% for %}）
[ ] 5. 有没有"只增不减"或"启动时读一次"的副作用？
[ ] 6. 有没有类属性 vs 鸭子类型属性的区别？
[ ] 7. 能不能写一条测试固定它的行为？
```

本教程 20 讲全部按这个清单组织。