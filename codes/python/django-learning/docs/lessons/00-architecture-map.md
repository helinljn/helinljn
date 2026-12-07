# 第 00 讲：Django 总体架构地图——先理解系统，再阅读代码

> 前置知识：Python 类、模块、装饰器、迭代器和上下文管理器。  
> 本讲版本：Python 3.12.16、Django 5.2.19。  
> 阅读层级：【主链精读】全局职责与依赖；【机制精读】横切设计；【暂缓】各组件内部实现。

## 1. 本课目标与边界

本课建立一张可用于后续 24 讲的框架地图，回答：

1. “Django 项目”“Django 应用”和 Django 框架本身分别是什么？
2. 开发服务器、WSGI、请求处理、路由、视图、ORM、模板怎样协作？
3. 为什么 `settings`、`apps`、模型字段、QuerySet 和中间件是理解 Django 的关键？
4. 哪些设计是 Django 反复使用的，学习时应如何迁移已有服务器经验？
5. “熟练使用”与“读过源码”为什么是两个相互促进、但不能互相替代的维度？

本讲不展开 socket、元类、SQL 编译和模板解析器的具体代码；它们分别在后续课程完成。

## 2. 三层结构：框架、项目、应用

### 2.1 Django 框架

框架安装位置以当前解释器的真实输出为准：

```text
python -c "import django; print(django.__file__)"
```

请以这条命令在本机打印的路径阅读源码，本文不固化某个用户目录。

它提供可复用基础设施：管理命令、HTTP 抽象、路由、ORM、模板、认证、Admin 和测试。`django.conf.settings` 等进程级对象保存共享配置，`django.apps.apps` 维护应用和模型注册表。

### 2.2 当前项目

项目把配置、入口和业务组合起来：

```text
manage.py                 管理命令入口
config/settings.py       声明组件、数据库和项目配置
config/urls.py           根路由
config/wsgi.py           生产 WSGI 入口
config/asgi.py           ASGI 入口
accounts/                注册与认证相关业务
tasks/                   项目、任务、表单、Admin 与测试
```

项目不是一个 Python 类实例。它更接近由入口模块、配置和一组应用构成的组合体。

### 2.3 Django App

`tasks` 和 `accounts` 是可插拔应用。一个应用通常包含：

- `apps.py`：应用配置和初始化钩子；
- `models.py`：模型声明；
- `views.py`：业务请求处理；
- `urls.py`：应用局部路由；
- `templates/`：应用模板；
- `migrations/`：schema 演进；
- `tests.py`：自动化验证。

“可插拔”并不意味着应用天然没有耦合。比如 `Task.owner` 指向用户模型、`config.urls` 导入业务视图，都是明确的依赖。设计目标是尽量让共享机制通过稳定接口连接，而不是宣称所有应用都完全独立。

## 3. 全局图：启动与请求是两条相交的主线

```text
                         项目配置与 INSTALLED_APPS
                                    │
        管理命令入口                 │                WSGI/ASGI 入口
        manage.py                   │                config.wsgi/asgi.py
             │                      │                       │
             └──────────────► django.setup() ◄──────────────┘
                                    │
                         应用与模型注册表 Apps
                                    │
       ┌────────────────────────────┴─────────────────────────┐
       │                                                      │
runserver 开发服务器                                  生产服务器（后续专题）
       │                                                      │
       └────────────────────────► HTTP 请求 ◄─────────────────┘
                                    │
                             WSGIRequest
                                    │
                        BaseHandler + 中间件链
                                    │
                          URL Resolver / 路由
                                    │
                       View（函数视图或类视图）
                  ┌──────────┬─────────┼──────────┐
                  │          │         │          │
              Form/ModelForm  ORM    认证权限    业务逻辑
                  │          │         │          │
                  └──────────┴────┬────┴──────────┘
                                  │
                       Template / Redirect / Response
                                  │
                         中间件响应阶段与 HTTP 输出
```

关键点：

- **启动时**建立配置、应用注册表、handler 和中间件链；不是每个请求都从头 `django.setup()`。
- **请求时**复用已初始化的基础设施，为本次请求创建 request、解析用户与 session、选择视图并生成 response。
- **ORM、Form、模板**不是 WSGI 规范的组成部分，而是 Django 在视图上下文中提供的能力。
- **数据库连接与事务**贯穿 ORM 和请求，但具有独立生命周期；不能简单认为“一个请求天然对应一个新物理连接”。

## 4. 请求处理子系统

### 4.1 网络适配与框架边界

开发服务器接收 HTTP，将请求转换为 WSGI `environ`。Django 的 WSGI handler 再构造 `WSGIRequest`。可以把边界理解为：

```text
TCP/HTTP 服务器职责       WSGI 协议职责          Django 框架职责
读取字节、连接管理   →    environ + callable →   请求对象、分发、业务、响应
```

WSGI 是同步服务器和 Python Web 应用之间的调用约定，不是 Django 模型、模板或开发服务器的别名。ASGI 是另一套异步接口；当前项目虽有两个入口文件，本课程主线先完整掌握同步 WSGI。

### 4.2 中间件：请求流水线

中间件包装下一个 handler。请求可逐层进入，响应再逐层返回；某一层也可以直接返回响应，使视图不执行。

在当前项目中：

- Session 中间件提供 session；
- Authentication 中间件依赖 session 提供 `request.user`；
- CSRF 中间件参与危险请求校验；
- Message 中间件提供一次性消息能力。

框架在此处强调**组合与横切关注点**，而不是让 `home()` 或 `task_create()` 自行重复处理 cookie、用户恢复、CSRF 等逻辑。

### 4.3 路由与视图：定位和执行业务

Resolver 将 URL 转换为“视图 callable + 参数”。视图只需遵守请求进、响应出的调用约定，其余能力按需组合。

```text
路径 /tasks/3/edit/
  → 路由参数 task_id=3
  → login_required 包装后的 task_update
  → 根据 id 和 owner 查询
  → Form/ModelForm 校验与保存
  → redirect(...)
```

这里不存在一个全局 `TaskController` 单例。函数视图是 callable；类视图也通过 `as_view()` 暴露 callable。后续会解释两者是相同分发边界上的不同组织方式。

## 5. 模型与 ORM：元数据驱动的一组子系统

### 5.1 模型类不只是数据库表

以下为**示意**模型，字段有省略；当前项目的完整定义见 `tasks/models.py`：

```python
class Task(models.Model):
    title = models.CharField(max_length=200)
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True)
```

类定义经历模型元类处理后，会产生或组织：

- `_meta`：表名、字段、关系、排序等模型元数据；
- 字段和关系描述符：控制 Python 属性访问；
- Manager：查询入口；
- 应用注册表记录：让关系查找、迁移、Admin 等能找到模型；
- 数据库映射信息：供查询编译和 schema editor 使用。

同一个模型声明被 ORM、迁移、ModelForm 和 Admin 复用。这是 Django 开发效率高的重要原因，也是“隐式行为”集中的地方。

### 5.2 查询不是立刻执行

```text
Task.objects.filter(...)       构造 QuerySet/Query，通常不访问数据库
       │
       ▼
迭代、len、布尔判断、索引等     触发求值
       │
       ▼
Query → SQLCompiler → 参数化 SQL → backend cursor → 模型实例
       │
       ▼
QuerySet 结果缓存               同一 QuerySet 后续迭代可复用
```

这里同时存在两种缓存：QuerySet 结果缓存与外键对象缓存，另有进程级模型/路由等缓存。它们的范围和失效条件完全不同，不能笼统称为“Django 缓存”。

### 5.3 迁移是模型状态到 schema 操作的编译与执行系统

迁移不是简单地“比较当前 models.py 后直接 ALTER TABLE”。它维护历史模型状态和操作依赖，再交由数据库 backend 执行。这样才能处理多个迁移文件、应用依赖和可回滚性；详细调用链在第 12 讲。

## 6. Form、认证和权限：模型之上的协作

### 6.1 Form 与 ModelForm

Form 负责请求数据到 Python 值的转换与校验；ModelForm 额外利用模型字段生成表单字段，并在校验后构造/更新模型实例。

```text
request.POST → TaskForm → cleaned_data / errors
                          │
                          └→ 模型实例与模型级校验（ModelForm 流程）
```

`Task.owner` 不在 `TaskForm.fields` 中，而由视图从 `request.user` 写入。这是信任边界：不应让客户端任意提交 owner。

### 6.2 Session 与认证

登录不是把密码存进 cookie。核心状态是 session：浏览器持有会话标识 cookie，服务端后端保存会话数据，认证流程记录用户标识等信息。

```text
登录：凭据 → authenticate() → login() → session 写入 → Set-Cookie
后续请求：cookie → session 后端 → get_user() → request.user
```

`request.user` 使用延迟求值，避免所有请求都无条件查询用户；匿名请求也得到 `AnonymousUser`，让业务使用统一接口。

### 6.3 认证、框架权限与业务权限

- 认证回答“你是谁”；
- `login_required` 回答“是否已登录”；
- Django 自带 ModelBackend 权限可参与模型/Admin 权限；
- `owner=request.user` 的查询条件实现当前项目的对象级业务权限；
- CSRF 是另一个维度，防止跨站伪造请求，不代替身份认证和对象授权。

## 7. 模板、消息、Admin 和测试

### 7.1 模板渲染

`render()` 将模板名称和上下文字典交给模板后端。模板经过加载、词法/语法解析和节点渲染，输出 HTML。自动转义降低 XSS 风险；context processors 提供 `request`、`user` 和 `messages` 等公共上下文。

模板变量访问是动态查找过程。`task.project.name` 可能触发外键查询，所以“页面慢”不一定慢在字符串拼接，可能是模板渲染中发生了大量 ORM 查询。

### 7.2 Admin

Admin 通过 `AdminSite` 注册表、`ModelAdmin` 配置和通用视图/表单复用模型元数据。`TaskAdmin.list_select_related` 最终影响 ChangeList 的 QuerySet，不是模板层面的装饰配置。

Admin 是内置管理界面，不是自动生成的业务前台；它的权限和性能配置需要独立考虑。

### 7.3 测试

Django Test Client 直接调用 Django handler，通常不监听端口、不经过真实 HTTP 网络栈。测试 runner 建立测试数据库；`TestCase` 使用事务和回滚隔离数据。

因此测试既要验证状态码，也要验证数据库状态、权限边界和 SQL 次数。仅靠“浏览器打开成功”无法确认对象权限和性能。

## 8. Django 反复使用的设计思想

| 设计思想 | 典型位置 | 解决的问题 | 需要警惕的代价 |
| --- | --- | --- | --- |
| 配置驱动与默认覆盖 | settings、数据库、模板后端 | 同一框架适配不同项目 | 全局状态与初始化顺序 |
| 显式初始化 | `django.setup()`、`apps.populate()` | 在导入完成后建立一致注册表 | 过早导入模型、循环导入 |
| 注册表 | Apps、AdminSite、URL resolver | 按名称/类型发现组件 | 隐式依赖与重复注册 |
| 元数据驱动 | 模型 `_meta`、Form fields | ORM、迁移、Admin 共享声明 | 元类和动态生成增加跟踪难度 |
| 代理与延迟求值 | settings、`request.user` | 延后昂贵或依赖环境的初始化 | 属性访问可能有隐藏副作用 |
| 描述符 | 模型字段、外键关系 | 把属性访问映射到字段/缓存/查询 | 看似简单访问实际执行更多逻辑 |
| 不可变式链式构造 | QuerySet clone | 复用基础查询并保留分支 | 必须理解求值与缓存边界 |
| 组合与包装 | 中间件、WSGI handlers | 叠加横切能力 | 执行顺序与短路 |
| 模板方法/Mixin | 管理命令、类视图、Admin | 固定骨架并开放扩展点 | 深层 MRO 不宜盲目继承 |
| 后端抽象 | DB、session、模板、存储 | 替换具体实现 | backend 能力和语义有差异 |

与 C++ 服务框架对照时，可借鉴请求流水线、连接管理、接口适配和元数据驱动的经验；但不要强行寻找一一对应的 RAII 或静态模板。Python 的导入副作用、动态分派和描述符决定了许多 Django 行为。

## 9. 如何读一条 Django 源码链

每次跟踪固定记录六项：

```text
入口：哪个项目语句触发？
协议：下一层要求什么接口？
对象：谁保存当前状态？
分派：实际类型/MRO/backend 是哪一个？
副作用：是否导入模块、执行 I/O、写缓存或修改数据库？
返回：结果如何逐层传回，资源如何关闭？
```

例如 `Task.objects.filter(is_done=True)` 不应停于“返回 QuerySet”，还要继续问：

1. `objects` 何时安装？
2. Manager 怎样生成 QuerySet？
3. `filter` 修改了什么内部状态？
4. 哪个操作触发 SQL？
5. SQL 由谁编译、谁执行？
6. 数据库行如何变成 `Task`？

这套方法会在本系列反复使用。

## 10. 核心范围与非目标

本系列的核心主线覆盖：

- 同步 WSGI 请求主链；
- 管理命令、配置、应用注册；
- 路由、视图、中间件和异常；
- 模型、QuerySet、SQL、关系、写入、迁移和事务；
- Form/ModelForm、Session、认证、权限和 CSRF；
- 函数/类视图、模板、分页、消息、Admin 和测试；
- 综合扩展、查询分析、生产部署边界；
- 可选的 MySQL/Redis 外部服务实验（第 22～23 讲）与 [ASGI/异步专题](24-asgi-async.md)。

不在核心主链中展开：完整 ASGI 实现、缓存框架所有后端、国际化内部、GIS、所有数据库 backend、DRF、Celery、Channels。第 21 讲给出综合验收与后续路线；第 22～23 讲是在默认 SQLite 基线之外的可选实验，第 24 讲是 ASGI/异步可选专题。

“核心过程都清楚”是指能够独立定位与解释这些范围，而不是记住所有源码行。

## 11. 本课观察实验

### 11.1 查看真实对象

在项目根目录执行 Django shell（不写数据库）：

```python
from django.apps import apps
from django.conf import settings
from tasks.models import Task

print(settings.SETTINGS_MODULE)
print(list(apps.app_configs))
print(type(Task._meta))
print(Task._meta.label)
print([(f.name, type(f).__name__) for f in Task._meta.fields])
```

预期：`settings` 指向 `config.settings`，注册表包含当前应用，`_meta` 包含 Task 的字段和关系信息。

### 11.2 区分声明与执行

先预测以下每行是否执行 SQL，再在第 08 讲验证：

```python
from tasks.models import Task

tasks = Task.objects.all()
filtered = tasks.filter(is_done=False)
print(filtered.query)
print(list(filtered))
print(list(filtered))
```

不要只记录“有或没有 SQL”，还要记录发生在哪一次操作以及为什么。

### 11.3 画出当前项目的调用图

以 `/tasks/` 为目标，不看后续正文，先画：

```text
浏览器 → ？ → ？ → task_list → ？ → HttpResponse
```

标出你认为 QuerySet 求值、模板查找、用户恢复发生的位置。第 03～16 讲结束后回到这张图修正。

## 12. 常见误区

1. **把 Django 当成开发服务器。** runserver 只是开发入口，框架可在不同 WSGI/ASGI 服务器下运行。
2. **把项目、应用和框架混为一谈。** 它们分别承担组合配置、业务模块和基础设施职责。
3. **认为 `django.setup()` 执行所有初始化。** 它建立关键共享状态，但路由加载、handler 构造和数据库连接各有触发时机。
4. **认为模型类只是数据库表结构。** 它还是供 ORM、迁移、Form、Admin 使用的元数据中心。
5. **认为惰性求值就是缓存。** 延迟计算与保存结果是不同问题。
6. **认为源码读懂就自然熟练。** 熟练还需要独立实现、测试、排错和性能验证。
7. **认为 Admin/ModelForm 的自动化意味着没有业务边界。** 自动化建立在元数据上，权限和业务不变量仍需显式设计。

## 13. 熟练使用清单

进入下一讲前，你应能：

- [ ] 指出项目、应用、框架各自的代码位置与职责。
- [ ] 画出启动链路和请求链路，并标出二者交汇点。
- [ ] 说出 WSGI、视图、ORM、模板之间不是同一层抽象。
- [ ] 列出至少五种 Django 横切设计及其代价。
- [ ] 为一个陌生 Django API 制定“入口—协议—对象—分派—副作用—返回”的调查步骤。
- [ ] 区分认证、权限、CSRF、模型校验和数据库约束。

## 14. 自测与独立任务

1. 为什么“应用可插拔”不等于“应用零依赖”？
2. 为什么不应在每个请求中重新执行完整 `django.setup()`？
3. QuerySet 结果缓存与外键对象缓存有什么不同？
4. 为什么模板中的一行属性访问可能导致数据库压力？
5. 当前项目的 `owner` 为什么不能只依赖 ModelForm 自动映射？
6. 画出 `/projects/1/` 的架构图，标出至少八个组件，并注明哪些属于启动时、哪些属于请求时。

独立任务：从 `config/settings.py` 任选一个配置项，找出读取它的 Django 模块，并说明它影响了哪个子系统；先记录静态调用链，下一次用断点验证。

## 15. 验证状态与恢复点

- 本课内容：依据当前项目结构及 Django 5.2.19 模块职责静态整理。
- 已验证：本机解释器与 Django 版本、配置模块、应用注册状态已由第 01 讲实验确认。
- 待学习者验证：本讲 shell 观察、全局架构图与陌生 API 调查练习。
- 下一讲：[第 01 讲：从 manage.py 到 Django 应用初始化](01-management-startup.md)。
