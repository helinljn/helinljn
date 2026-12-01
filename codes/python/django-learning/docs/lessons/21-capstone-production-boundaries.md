# 第 21 讲：结课综合项目、系统排错与生产边界

> 环境：Python 3.12.16、Django 5.2.19，Windows 本地源码。本讲是设计与验收课，不替学习者修改业务、数据库或部署配置。所谓“生产就绪”必须由目标平台证据支撑，不能由 runserver 可打开页面推出。

## 1. 目标与边界

完成本讲后，你应能：

1. 从 WSGI/ASGI 入口复述到响应的完整主线，并在 ORM、认证、表单、模板处分叉定位。
2. 独立扩展“项目前台创建 + 归属权限”或“任务批量完成”，包含表单、事务、权限、测试和 SQL 预算。
3. 按证据排查 400/403/404/405/500、查询过慢、消息异常、事务异常和部署差异。
4. 说明 WSGI、ASGI、Gunicorn、Windows、静态文件和安全配置各自负责什么。
5. 用核心源码地图继续读 DRF、异步、缓存，而不是把框架边界混成一层。

本讲不给出业务实现，不启动生产服务器，不修改根 README、Django 源码、settings 或开发数据库。需要新代码的任务都交给学习者在自己分支完成。

## 2. 本机事实与已验证范围

已读取项目 `config/settings.py`、`config/wsgi.py`、`config/asgi.py`、URL、任务/账号视图、表单、模型、Admin、测试和相关模板。当前事实：

- `config.wsgi.application` 与 `config.asgi.application` 都存在，settings 只显式声明 `WSGI_APPLICATION`，但 ASGI 入口本身可被 ASGI 服务器直接引用。
- 默认数据库是 SQLite 文件 `db.sqlite3`；测试 runner 使用独立内存测试库。
- 当前 `DEBUG=True`、`ALLOWED_HOSTS=[]`，SECRET_KEY 为开发用硬编码值；不能按现状部署公网。
- SecurityMiddleware、SessionMiddleware、CsrfViewMiddleware、AuthenticationMiddleware、MessageMiddleware、XFrameOptionsMiddleware 已安装。
- 当前有 `STATIC_URL="static/"`，未配置 `STATIC_ROOT`；14 项现有测试已实际通过。
- 本机环境没有安装 Gunicorn，课程未运行它，也未运行真实 PostgreSQL、HTTPS 代理或压力测试。

已实际执行 `python manage.py check --deploy`，命令正常结束并报告 7 项警告：`security.W004/W008/W009/W012/W016/W018/W020`。它们是当前开发配置的风险提示，不是需要在本讲直接消掉的“错误”，也不能仅通过隐藏警告完成安全验收。

## 3. 课程总复盘：从请求到响应

```text
客户端
  │ 真实 socket / HTTP（测试 Client 没有这一层）
  ▼
WSGI server 或 ASGI server
  ├─ WSGI: config.wsgi.application
  │    get_wsgi_application → django.setup → WSGIHandler
  │    WSGIHandler.__call__(environ, start_response) → WSGIRequest
  └─ ASGI: config.asgi.application
       get_asgi_application → django.setup → ASGIHandler
       ASGIHandler.__call__(scope, receive, send) → ASGIRequest
  ▼
request_started 信号 → BaseHandler.get_response / get_response_async
  ▼
中间件链（洋葱模型）
  Security → Session → Common → CSRF → Authentication → Messages → Clickjacking
  ▼
URL resolver：config.urls / include / path 参数转换
  ▼
BaseHandler.make_view_atomic（仅 ATOMIC_REQUESTS 开启时）
  ▼
业务视图
  ├─ 认证/权限分支：request.user、login_required、owner 条件、AdminSite/ModelAdmin
  ├─ 输入分支：GET/POST → Form/ModelForm.bind → clean → is_valid → cleaned_data
  ├─ ORM 分支：Manager → QuerySet 克隆 → Query → SQLCompiler → Cursor → 连接
  │    ├─ 读：filter/annotate/select_related/prefetch_related/Paginator/explain
  │    └─ 写：save/delete/update → autocommit 或 Atomic/savepoint → 数据库约束/锁
  ├─ 业务输出：HttpResponse / redirect / render / messages.success
  └─ 异常：Http404 → 404；PermissionDenied → 403；模型 DoesNotExist 只有经 get_object_or_404() 才转成 404，裸 .get() 未捕获时是 500
  ▼
模板分支：Loader → Template → Context + context processors → Node 渲染
  │    tasks.base.html 负责消息，具体模板负责 form/list/detail
  ▼
响应中间件（逆向外层）：MessageMiddleware.update、Session 保存、安全 headers
  ▼
WSGIHandler.__call__：构造状态/headers 并调用 start_response；返回响应 iterable
  （ASGI 路径则把响应头和 body 作为 send 消息发送）
  ▼
服务器迭代响应并写入 socket / 发送 messages
  ▼
response.close → request_finished → 连接回收
```

`start_response()` 表示把状态和响应头交给服务器，不等于所有响应体已经写回客户端；响应迭代和最终 `close()` 发生在它之后。测试 Client 使用自身 handler，不经过真实 socket，但仍会走 Django 请求/响应与 close 路径。

三条必须能复述的因果链：

- **QuerySet 惰性**：构造查询通常不执行；count、迭代、索引等消费点才推动编译和读取。
- **认证与授权分离**：AuthenticationMiddleware 提供用户；login_required 只解决登录门槛；owner 过滤、模型 permission、Admin staff 检查解决不同授权问题。
- **表单与事务分离**：`is_valid()` 负责输入/模型校验；`atomic()` 负责已选数据库语句的共同提交；两者都不能替代权限和并发设计。

## 4. 核心源码地图

以下按 Django 5.2.19 本机模块整理，符号优先，行号不固化。把它作为“从哪里继续”而非背诵清单。

| 领域 | 模块：类/函数 | 需要回答的问题 |
| --- | --- | --- |
| 启动 | `django.core.management.ManagementUtility.execute`；`django.setup`；`Apps.populate` | settings 何时加载，应用 ready 为何在模型导入后 |
| 管理命令 | `BaseCommand.run_from_argv/execute`；`runserver.Command.inner_run` | 参数、系统检查、命令扩展和重载在哪里 |
| WSGI | `django.core.wsgi.get_wsgi_application`；`handlers.wsgi.WSGIHandler.__call__` | environ 怎样变 request，start_response 在哪 |
| ASGI | `django.core.asgi.get_asgi_application`；`handlers.asgi.ASGIHandler.__call__/handle` | scope/receive/send 与断连任务如何处理 |
| 请求主循环 | `core.handlers.base.BaseHandler.load_middleware/_get_response/_get_response_async` | middleware、resolver、view、异常、TemplateResponse 的顺序 |
| 请求/响应 | `http.request.HttpRequest`；`handlers.wsgi.WSGIRequest`；`http.response.HttpResponseBase` | Host、GET/POST、headers/cookies/status 的来源 |
| URL | `urls.resolvers.URLResolver/URLPattern/ResolverMatch` | include、converter、resolver_match 如何形成 |
| 模型 | `db.models.base.ModelBase/Model.save`；`db.models.manager.Manager` | 类注册、实例状态、保存与默认管理器 |
| ORM 查询 | `db.models.query.QuerySet._chain/__iter__/__getitem__/count`；`sql.query.Query` | 惰性、缓存、切片、过滤与写路由 |
| SQL | `sql.compiler.SQLCompiler.as_sql`；`db.backends.*.operations` | JOIN/ORDER/LIMIT/锁/EXPLAIN 如何由后端生成 |
| 认证 | `contrib.auth.middleware.AuthenticationMiddleware`；`auth.authenticate/login`；`backends.ModelBackend` | 用户如何从 session 恢复，密码与 backend 如何协作 |
| 表单 | `forms.forms.BaseForm.full_clean/is_valid`；`forms.models.ModelForm` | bound data、cleaned_data、errors、save(commit=False) |
| 模板 | `template.engine.Engine`；`template.base.Template/Node`；`backends.django.DjangoTemplates` | loader、context、Node 和自动转义在哪 |
| 分页 | `core.paginator.Paginator/Page` | count 缓存、切片、非法页与稳定排序 |
| 消息 | `contrib.messages.api.add_message`；`MessageMiddleware`；`BaseStorage/FallbackStorage` | 队列、used、响应存储、Cookie→Session 退路 |
| Admin | `AdminConfig.ready`；`AdminSite.register/get_urls/admin_view`；`ModelAdmin`；`ChangeList`；`helpers.AdminForm` | 注册、URL、权限、筛选搜索、表单展示如何分层 |
| 测试 | `test.runner.DiscoverRunner`；`test.testcases.TestCase/TransactionTestCase`；`test.client.Client/ClientHandler` | 测试库、回滚、进程内请求、信号 context |
| 事务/连接 | `db.transaction.Atomic`；`db.backends.base.base.BaseDatabaseWrapper`；`db.utils.ConnectionHandler` | 状态机、保存点、线程本地、连接回收 |
| 静态文件 | `staticfiles.finders`；`collectstatic.Command.collect`；`StaticFilesHandler` | 开发 finder/serve 与生产 collect/web server 的差别 |
| 安全 | `http.request.HttpRequest.get_host`；`middleware.csrf.CsrfViewMiddleware`；`middleware.security.SecurityMiddleware`；`core.checks.security` | Host、Origin/token、HTTPS 与部署警告 |
| 性能入口 | `QuerySet.explain`；`BaseDatabaseWrapper.queries_log`；`test.TestCase.assertNumQueries` | SQL 条数、真实计划与回归预算如何获得 |

补充路线：调试一个陌生问题时，先找“项目入口符号 → 公共基类 → 后端差异”，不要从全库 grep 一个错误字符串就开始改配置。

## 5. 结课项目 A：项目前台创建 + 归属权限

这是**规格，不是现有功能**。当前 `Project` 只有 name，`Task.owner` 已存在，但 Project 没有 owner；必须先由学习者设计迁移和权限语义。

### 5.1 必须实现的行为

1. 匿名访问创建页重定向到登录，并保留安全 next。
2. 登录用户 GET 创建页得到 ProjectForm；POST 有效 name 时创建项目并写入归属。为了强制覆盖多步写入，本规格要求同时创建首条任务：表单额外提供非空首任务标题，Project 与 Task 在同一个明确事务内创建；若选择不做首任务，则需另加审计记录作为第二项写入，不能拿一次 INSERT 冒充多步事务验收。
3. Project 增加不可由普通表单任意改写的 owner；保存时以 `request.user` 为归属，而不是信任 POST 的 owner_id。
4. 只有归属者能查看私有详情、编辑和删除；他人访问选择一致的 404 或 403 策略，并解释是否泄露资源存在性。列表只显示当前用户有权看的项目。
5. 无效 POST 不写库、不发成功消息；成功 POST 重定向到详情并显示一次消息；删除只允许 POST。
6. “项目 + 首任务（或审计记录）”任一步失败必须全部回滚。事务只覆盖同一数据库的写操作，通知放 on_commit 并考虑重试幂等。
7. CSRF token、模板错误、空列表、归属为空的历史数据、删除用户后的 `SET_NULL` 行为都要明确规格。

### 5.2 必须提交的测试

- 表单边界：空、首尾空白、长度上限、是否唯一；唯一性必须有数据库约束配合，不能只靠 `clean()`。
- 匿名/本人/他人/已删除 owner 四类权限；GET 与 POST 都测试，不能只测隐藏链接。
- 成功数据库状态、无效输入零副作用、第二步失败回滚、消息一次性。
- 严格 CSRF Client 的 403 与合法 token 成功。
- 项目列表/详情的归属过滤和关联查询 SQL 预算。
- 测试所有权语义，不用 superuser 代替普通用户验证全部路径。

### 5.3 SQL 预算示例

预算是学习者基于基线测量后锁定的上限，不是凭空写的通用常数。建议：

| 场景 | 初始预算 | 目标与说明 |
| --- | ---: | --- |
| 本人项目列表，N 个项目及任务计数 | 业务读 ≤ 2 | 项目/聚合一到两条；认证/session 另列并固定测试上下文 |
| 项目详情 + 前 20 个任务 | 业务读 ≤ 3 | 项目、任务 COUNT、本页 SELECT；避免每任务访问 owner/project 的 N+1 |
| 创建项目（含首任务） | 初始上限：2 次业务 INSERT；审计另计 | 预算项可含 SELECT/INSERT/UPDATE/DELETE；BEGIN/COMMIT/SAVEPOINT/RELEASE 单独记录，实测后再锁定上限 |
| 他人详情 | 业务读 ≤ 2，写 0 | 权限拒绝不得更新；认证成本单独报告 |

测试用 `assertNumQueries` 固定上下文，调试用 `CaptureQueriesContext` 打印完整 SQL。计数包含事务包装还是只包含业务 SQL 必须写清；不能让“通过低预算”靠漏测模板关系访问实现。

## 6. 结课项目 B：任务批量完成

可替代项目 A，但仍要有完整规格：

1. 表单接收选中 task IDs，限制数量和请求体大小；登录用户只能操作自己的任务。
2. POST + CSRF；空选择、重复 ID、非整数、他人 ID、已删除 ID 的行为明确。不要让“忽略他人 ID”悄悄变成越权成功。
3. 在一个事务内锁定/读取/更新需要保护的记录，或使用条件 UPDATE；写清“全部成功、部分成功、全部拒绝”中的哪一种，不能由实现碰巧决定。
4. 给出并发时间线：两个请求同时勾选同一任务、同时修改标题或删除任务时，允许的最终状态是什么。
5. `select_for_update` 只在支持它的数据库验证；SQLite 的无 FOR UPDATE 现象不能作为生产锁测试。若采用条件 UPDATE，分析受影响行数和重复通知。
6. 测试覆盖空/非法输入、越权、事务回滚、消息、重复提交、真实生产数据库锁竞争；外部通知必须可幂等。

SQL 预算可从“权限查询 + 选中记录读取/锁定 + 批量更新 + 审计写入”起步，避免逐 ID `.save()` 的 N 次 UPDATE；若确实需要模型 save 信号或逐行业务校验，预算和一致性要求必须重新说明。

## 7. 系统化排错手册

### 7.1 通用六步

1. **固定现场**：记录 commit、Python/Django 版本、settings 模块、命令、完整 traceback、请求方法/路径/Host、数据库后端。
2. **缩小边界**：单元调用、RequestFactory、测试 Client、真实 socket、代理逐层对照；一次只改变一个变量。
3. **读状态**：请求 user/session、form.errors、QuerySet.query、连接事务状态、response.status/template/context。
4. **读源码调用栈**：找项目入口和最近公共基类；Step Into，不在第三方源码里打补丁。
5. **建立可重复实验**：隔离库、固定数据、最小输入、可控并发顺序；记录期望与实际。
6. **写回归证据**：测试失败后再修；测 SQL 和副作用；说明哪些环境仍未覆盖。

### 7.2 症状到入口

| 症状 | 首要检查 | 源码/工具入口 |
| --- | --- | --- |
| 400 Bad Host | 实际 Host、DEBUG/ALLOWED_HOSTS、代理转发信任 | `HttpRequest.get_host/_get_raw_host`；`validate_host` |
| 403 CSRF | token cookie 与表单/header、Origin/Referer、是否默认 Client 漏测 | `CsrfViewMiddleware.process_view/_check_token`；严格 Client |
| 登录后仍匿名 | session cookie、Middleware 顺序、backend、login 返回值 | `AuthenticationMiddleware`；`ClientMixin.login/session` |
| 404/越权争议 | URL kwargs、get_object_or_404 的过滤是否含 owner | resolver_match；视图查询；404/403 策略 |
| 表单始终无效 | 是否 bound、字段名、cleaned_data、errors、模型约束 | `BaseForm.full_clean`；`ModelForm._post_clean` |
| 页面无消息 | middleware/context processor、是否迭代、重定向、容量 | `BaseStorage.used/update`；`FallbackStorage` |
| 数据半写入 | 每条 SQL 提交边界、atomic 是否包全步骤、捕获异常位置 | `Atomic.__enter__/__exit__`；`needs_rollback` |
| 查询数量爆炸 | 模板关系访问、count、分页、Admin filter/search | SQL 日志；`select_related/prefetch_related`；`ChangeList` |
| 偶发丢失更新 | 读取与更新间窗口、锁、隔离、事务重试 | `select_for_update`；目标数据库锁/死锁日志 |
| 测试过但部署失败 | DEBUG、ALLOWED_HOSTS、数据库、静态文件、代理、真实网络 | `check --deploy`；真实 WSGI/ASGI；浏览器/集成测试 |
| Windows 启动命令不存在 | 可执行文件是否支持该平台、进程模型 | 平台官方支持矩阵；不要在 cmd/PowerShell/Bash 间盲目混用 |

排错时不要用 `except Exception` 消除症状，不要关闭 CSRF/权限来“验证业务”，不要把 `DEBUG=True` 当公网日志方案，不要在生产库直接跑破坏性实验。

## 8. 性能分析与 explain 入口

### 8.1 先测量，再优化

- 在视图边界记录请求总耗时、SQL 数、各 SQL 耗时、模板渲染与外部调用；开发环境可使用适当 profiling 工具，但工具开销和 DEBUG 会改变结果。
- `connection.queries` 依赖查询日志条件，生产不要盲目开启全量 SQL 记录；SQL 可能含敏感参数。
- `assertNumQueries` 防语句数回归，不等同于执行时间预算；少量慢查询也可能比多条快查询更糟。
- 对 `Task.objects.filter(...).order_by("-id")` 用 `print(queryset.explain())` 获取当前数据库计划；`QuerySet.explain()` 委托 `Query.explain()`，编译器调用后端 `ops.explain_query_prefix()`。
- SQLite 前缀是 `EXPLAIN QUERY PLAN`，能看扫描/索引线索，不提供与 PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` 相同的证据。
- PostgreSQL 的 ANALYZE 会实际执行语句，写查询或锁查询要格外谨慎；先用只读、有限结果、临时环境，确认超时和权限。

优化顺序：减少不必要查询和列 → 选择 select_related/prefetch_related → 稳定排序与分页 → 根据真实计划加索引 → 验证写入成本与约束 → 在生产同型数据量复测。OFFSET 很大时数据库仍可能扫描/排序大量记录；需要时考虑基于唯一排序键的游标分页，而不是只提高每页条数。

`project_list` 当前用 `Count("tasks")` 聚合，需留意 GROUP BY、无任务项目和任务量增长。`TaskAdmin` 的 `project__name` 搜索有 JOIN 与大小写模糊匹配成本；不要不加测量地给所有字段加 `icontains`。

## 9. WSGI / ASGI / Gunicorn / Windows 平台边界

### 9.1 两种入口不是两种 ORM

`get_wsgi_application()` 和 `get_asgi_application()` 都先 `django.setup(set_prefix=False)`，分别返回 WSGIHandler 与 ASGIHandler。WSGI 接收 environ/start_response；ASGI 接收 scope/receive/send，且当前 ASGIHandler 只处理 HTTP scope，不因此获得 WebSocket 能力。

ASGI 不会让同步 ORM 自动异步、安全或更快。同步视图会经 `sync_to_async` 到线程；异步视图的数据库访问需要 Django 支持的异步接口及明确的事务边界。第 20 讲源码显示 ATOMIC_REQUESTS 对 async view 不支持，不能把同步部署配置原样搬来。

### 9.2 Gunicorn 的职责和未验证部分

Gunicorn 是 Python WSGI HTTP server/进程管理器的一种选择，不是 Django 中间件，也不是反向代理、数据库池或静态文件服务。典型概念配置是 `gunicorn config.wsgi:application --bind ... --workers ...`，但**本机没有安装或运行它，不能声称命令已验证**。Gunicorn 的官方支持主要面向 UNIX/POSIX，Windows 本地不作为其生产运行结论；在 Windows 上学习可继续做 runserver/接口测试，生产应选择受支持的 Linux 容器/主机，或选用明确支持 Windows 的服务器并查其文档。

需要按平台验证：worker 类型和数量、线程、超时、graceful reload、stdout/stderr 日志、文件描述符、环境变量、健康检查、代理头、数据库建连时机、进程启动/关闭时的连接清理。不要照抄 worker 公式作为容量结论；用负载、内存、连接峰值和尾延迟测试。

反向代理还要统一 Host、scheme、client IP 的信任策略。只有确实由可信代理剥除/设置转发头时才配置 `SECURE_PROXY_SSL_HEADER`；若客户端能伪造它，HTTPS 判断和安全重定向可能失真。

## 10. 静态文件：开发便利与生产收集

`STATIC_URL` 是 URL 前缀，不是目录路径；`STATIC_ROOT` 是 `collectstatic` 的目标目录。当前只有前者，后者为默认 None，所以尚未具备完整的收集部署配置。

默认 finder 是 `FileSystemFinder`（STATICFILES_DIRS）和 `AppDirectoriesFinder`（各应用 static 目录）。`collectstatic.Command.collect()` 遍历 finder，按目标相对路径选择先发现的文件并复制/链接到 storage，再可调用 storage 的 `post_process()`。同名冲突会忽略后出现的文件，因此需要检查日志，不是文件越多越好。

开发 runserver 因安装了 staticfiles，在 DEBUG 或 `--insecure` 条件下用 `StaticFilesHandler` 拦截 STATIC_URL 路径；这不是生产能力。生产通常由 CDN/反向代理/Web 服务器提供收集后的文件，或使用专门的静态资源中间件/对象存储，并配置缓存、压缩和 MIME。

缓存 busting 可评估 `STORAGES["staticfiles"]["BACKEND"]` 为 `ManifestStaticFilesStorage`，它基于内容哈希和 manifest；模板必须使用 `{% static %}` 获取映射后的 URL。收集目标目录要专用，谨慎使用 `--clear`；先 dry-run/审查，避免把用户上传或无关文件当静态文件清理。媒体文件 MEDIA_ROOT/MEDIA_URL 与静态文件是不同信任边界。

## 11. 安全与配置边界

### 11.1 当前七项警告的解释

- W004：未设置 HSTS 秒数。全站 HTTPS 后才逐步评估；HSTS 尤其 includeSubDomains/preload 有持续影响。
- W008：未启用应用层 HTTPS 重定向；也可由可信代理统一处理，但需防重定向循环和错误 scheme。
- W009：当前开发 SECRET_KEY 带不安全前缀。生产用高熵独立密钥，由环境/密钥管理注入，不写入课程、日志或公开仓库；轮换要评估签名 session、密码重置等既有数据。
- W012/W016：HTTPS 下设置 session/CSRF cookie Secure；本地纯 HTTP 测试不能靠强行 Secure 假装 HTTPS 完成。
- W018：生产关闭 DEBUG，避免详细错误页暴露设置与路径；用受控日志、错误聚合和监控代替。
- W020：配置真实域名/IP 的 ALLOWED_HOSTS；`HttpRequest.get_host()` 校验 Host，DEBUG 且空列表只允许本地变体，不是生产规则。

普通 `manage.py check` 与 `check --deploy` 目的不同；检查无警告也不代表渗透测试通过。还需 SECRET_KEY 访问权限、依赖漏洞、最小数据库权限、上传校验、管理员账号、日志脱敏、备份恢复与补丁流程。

### 11.2 CSRF 与表单

项目的创建、更新、删除、logout 模板都含 `{% csrf_token %}`。CsrfViewMiddleware 对 GET/HEAD/OPTIONS/TRACE 接受，对其他方法检查 Origin；HTTPS 无 Origin 时还有 Referer 检查；最后从 POST 或 header 取 token 并与 secret 比较。

`CSRF_TRUSTED_ORIGINS` 只配置确需跨源提交的受信 scheme + host（必要时端口），不等于关闭 CSRF，也不是 CORS 白名单。AJAX 要处理 cookie 与 header，默认测试 Client 不强制检查，因此安全验收必须使用严格 Client 和浏览器/真实请求层。

## 12. 后续学习：DRF、异步、缓存的边界

### Django REST framework

DRF 是独立第三方包，不在本机 Django 核心源码中。学习时把 `APIView/ViewSet → authentication/permission → serializer → validation → ORM → Response/renderer` 与 Django 的 `view → form → template` 对照。serializer 不是 ModelForm 的别名，DRF 权限不自动替代模型/owner 校验；API 的 CSRF、认证、限流、内容协商、分页和异常需要重新验证。

### 异步与 WebSocket

先读 ASGIHandler 的 HTTP 生命周期、asgiref 的 sync/async 桥接、连接线程归属；再评估 async view、异步 ORM 方法和外部 I/O。WebSocket 不属于当前 ASGIHandler 的 HTTP-only 处理范围，常见扩展是 Channels 等独立组件。不要为少量同步 CRUD 盲改 async，也不要在事件循环中直接运行阻塞 ORM。

### 缓存

缓存是易失效、可共享、可能跨进程的数据层。先定义数据所有者、key、TTL、失效事件、并发回源和隐私隔离，再谈 locmem/Redis/Memcached。不要缓存私有列表却只按 URL 忽略用户；不要让 on_commit 前失效导致其他请求回源到旧数据；不要用缓存代替数据库唯一约束或事务。

其他后续方向：Celery/任务队列的至少一次投递与幂等，连接池/PgBouncer 的事务归属，数据库复制与读写一致性，OpenTelemetry/指标/trace，迁移的在线 DDL 和回滚兼容性。

## 13. VS Code 结课联合调试

不一次设置几十个断点。选择一个结课用例，用 `justMyCode: false` 和隔离测试库完成三轮：

| 轮次 | 断点与 Step Into | 必须保存的观察 |
| --- | --- | --- |
| 请求入口 | `config/wsgi.py` 或 `config/asgi.py` 的 application 创建；`WSGIHandler.__call__` / `ASGIHandler.handle`；`BaseHandler` 响应入口 | 实际 handler、request 类、CALL STACK 中 middleware 与 resolver 的次序 |
| 业务闭环 | `login_required`、结课视图、`ProjectForm.is_valid()`、`ModelForm.save()`、自定义 `Atomic.__enter__/__exit__()` | user/owner、form.errors、task/project ID、数据库别名、事务状态；越权请求不得有写 SQL |
| 输出与验证 | 模板渲染、`BaseStorage.update()`、`Client.request()` 收尾、测试 `_fixture_teardown()` | response.status/context/templates、消息 used、cookies、SQL 数、回滚后的计数 |

在每轮 CALL STACK 里回答“当前处于哪个库、哪个对象、哪个事务边界”；Step Over 用于越过已知细节，Step Into 用于验证一次真实跳转。变量观察不要复制 SECRET_KEY、密码或真实 session 内容。学习者应把断点截图或文字栈、查询日志与测试输出绑定到同一用例，而不是三个互不相关的演示。

## 14. 结课验收清单

### A. 源码理解

- [ ] 不看笔记画出第 3 节请求主线，并标出 WSGI/ASGI 差异。
- [ ] 从任一 ORM 调用走到 QuerySet、SQLCompiler、Cursor 与 DatabaseWrapper。
- [ ] 说明 QuerySet 缓存、分页 count/LIMIT/OFFSET、N+1 的证据。
- [ ] 说明 session 用户恢复、login_required、owner/ModelAdmin 权限的层次。
- [ ] 说明 Form 校验、ModelForm 保存与 AdminForm 展示的差异。
- [ ] 说明模板 context、自动转义、消息迭代清理。
- [ ] 说明 Atomic、savepoint、needs_rollback、on_commit 与线程本地连接。
- [ ] 说明测试库、TestCase 回滚、Client 无 socket 与严格 CSRF。

### B. 独立项目

- [ ] 选择项目 A 或 B，提交明确规格、URL、表单字段、权限矩阵和失败语义。
- [ ] 数据模型迁移可重复，约束与权限不是只存在于模板。
- [ ] 多步写入有实测回滚，外部副作用考虑提交后执行与幂等。
- [ ] 测试覆盖匿名、本人、他人、无效输入、成功副作用、CSRF 和消息。
- [ ] SQL 预算有基线、有断言、有 explain；说明测试与生产数据库差别。
- [ ] 若使用锁/并发，目标生产数据库上有可重复竞争实验；否则明确未验收。
- [ ] 代码 diff 只含预期项目改动，无 Django 源码补丁，无开发库演示垃圾。

### C. 部署准备

- [ ] 使用独立生产 settings/环境密钥；DEBUG=False、ALLOWED_HOSTS 明确。
- [ ] 运行并记录 `check --deploy`，逐项处理而非隐藏警告。
- [ ] HTTPS、可信代理、Secure cookies、HSTS 和 CSRF trusted origins 有平台证据。
- [ ] 选择支持目标平台的 WSGI/ASGI 服务器，验证 worker、超时、日志和优雅退出。
- [ ] 设置 STATIC_ROOT 并实测 collectstatic；静态/媒体分离，缓存与权限明确。
- [ ] 生产同型数据库验证迁移、备份恢复、连接上限、锁与慢查询。
- [ ] 健康检查、错误监控、日志脱敏、回滚和依赖更新流程可执行。
- [ ] Windows 本地学习与生产平台差异写入报告，不声称 Gunicorn 本课已验证。

### D. 最终口头答辩

随机抽一条请求：例如“用户 A 创建项目并收到消息”“用户 B 尝试批量完成 A 的任务”“第 999 页搜索为空”。要求从 URL 到数据库和模板逐步说明，指出权限、事务、SQL 数、异常与测试证据；无法验证的部分必须明确标成待验证。

## 15. 自测与独立任务

### 自测

1. 为什么测试 Client 通过不能证明代理 Host、HTTPS 和真实 HTTP 行为？
2. 为什么 `form.is_valid()` 成功仍可能无权限或产生并发错误？
3. `select_related`、`prefetch_related`、Paginator、explain 各解决或暴露什么？
4. 为什么事务中的邮件不能简单视为原子操作，on_commit 又还剩哪些风险？
5. WSGI 和 ASGI 的公共初始化是什么，同步 ORM 会不会因 ASGI 自动非阻塞？
6. `STATIC_URL`、`STATIC_ROOT`、finder、collectstatic、ManifestStaticFilesStorage 如何协作？
7. 当前七项 deploy 警告分别需要哪种部署上下文，而不是机械改 True？
8. 为什么 SQL 预算必须包含上下文，并配合真实计划与耗时？

### 独立任务

在私人分支完成 A 或 B，提交：需求文档、权限矩阵、迁移说明、测试输出、SQL 基线/explain、失败回滚证据和部署差距清单。再选一个陌生 bug，按第 7 节六步记录“假设—实验—证据—修复—回归”，禁止只贴最终代码。

## 16. 待验证与课程恢复点

### 待学习者/目标平台验证

- [ ] 独立项目尚未由本课程实现；其表单、权限、事务、测试和 SQL 预算均待完成。
- [ ] PostgreSQL/MySQL 的锁、隔离、explain 与生产数据规模未实测。
- [ ] Gunicorn 本机未安装，Windows 不据此作生产支持承诺；目标 Linux/容器环境未部署。
- [ ] HTTPS 代理、真实 Host/Origin、静态文件收集/CDN 和浏览器行为未实测。
- [ ] DRF、Channels、缓存与任务队列属于后续独立依赖，不在当前 14 项测试覆盖内。

### 恢复点

- **源码主线完成**：第 18～21 讲已把分页/消息/Admin、测试、事务/连接/并发、部署/安全/静态文件连到同一请求模型。
- **当前项目基线**：14 项测试通过；`check --deploy` 报 7 项开发配置警告；没有修改业务、Django 源码或开发数据库。
- **下一动作**：先选结课项目规格并写失败测试，再实现最小权限/事务闭环；每次只沿一条调用链调试。
- **长期恢复方式**：从第 4 节源码地图选模块，记录版本、入口、对象状态、输入输出、实验证据和未验证边界，避免以记忆替代当前源码。

## 下一讲

[第 22 讲：MySQL 后端、迁移、SQL 与锁边界](22-mysql-backend.md)。
