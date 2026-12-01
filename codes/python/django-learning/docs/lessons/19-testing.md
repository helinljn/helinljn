# 第 19 讲：测试运行器、事务隔离与进程内 Client

> 环境：Python 3.12.16、Django 5.2.19。本讲符号来自本机源码；实验必须使用测试数据库，不把 `manage.py shell` 中的演示数据写入开发库。

## 1. 目标与边界

本讲要能从一次 `python manage.py test tasks accounts --noinput` 追踪到：

1. `DiscoverRunner` 如何发现 14 项测试、建立和销毁测试数据库。
2. `TestCase` 如何用事务与保存点隔离类级、方法级数据。
3. `TransactionTestCase` 何时必要，以及 `serialized_rollback` 的实际用途和代价。
4. `Client.request()` 如何构造 WSGI 环境并执行 middleware、URL、视图，却不创建真实 socket。
5. `login()`、`client.session`、`response.context/templates` 的真实数据来源。

不展开 Selenium 浏览器、覆盖率工具、pytest 插件或 Django 自身完整测试套件。事务竞争留到第 20 讲；当前项目的测试缺口只陈述事实，不替你修改业务或测试文件。

## 2. 本机已验证的基线

实际执行：

```text
python manage.py test tasks accounts --noinput --verbosity 2
```

结果：发现 14 项，`Ran 14 tests`，全部 `OK`；创建并销毁 `default` 的 SQLite 内存测试库 `file:memorydb_default?mode=memory&cache=shared`。迁移覆盖 admin/auth/contenttypes/sessions/tasks，系统检查无问题。这个测试过程不会把任务写入项目的 `db.sqlite3`。

**已验证只表示上述版本、配置和运行时刻。** 后续新增测试、修改 settings、改换数据库或启用并行后，需要重新验证。

## 3. 从管理命令到 DiscoverRunner

入口链：

```text
manage.py
  → execute_from_command_line
  → django.core.management.commands.test.Command.handle
  → get_runner(settings, options["testrunner"])
  → DiscoverRunner(**options).run_tests(test_labels)
       setup_test_environment()
       build_suite(labels)
       get_databases(suite)
       setup_databases(aliases, serialized_aliases)
       run_checks(databases)
       run_suite(suite)
       finally: teardown_databases(old_config) + teardown_test_environment()
```

`test.Command` 在生成参数解析器时就查询 runner 类，使自定义 runner 能添加参数；`handle()` 再实例化它，失败数非零时退出码为 1。

`DiscoverRunner` 的默认组件是 `unittest.defaultTestLoader`、`unittest.TestSuite` 和 `unittest.TextTestRunner`。`build_suite()` 接受点分模块/类/方法标签与**目录**路径，默认发现模式为 `test*.py`；**文件路径标签不支持**，5.2 会直接抛 `RuntimeError`（`test/runner.py:894-901`），提示改用点分模块名或目录；再按 tag、名称模式、反向或 shuffle 规则组织测试。调试时先单线程运行，避免 `--parallel` 多进程打乱断点和日志。

`run_tests()` 的顺序很重要：先发现 suite，再从每个测试的 `databases` 属性收集实际使用的数据库别名。`databases="__all__"` 表示所有别名；这样未用的数据库不必建立。`_get_databases()` 同时收集 `serialized_rollback` 需求。

## 4. setup_databases 与 teardown_databases

`DiscoverRunner.setup_databases()` 是薄封装，委托 `django.test.utils.setup_databases()`；后者为每个非镜像别名调用后端 creation 对象的 `create_test_db()`。`BaseDatabaseCreation` 的公共步骤包括：

1. 确定测试库名，创建或复用测试库。
2. 关闭旧连接，修改 `settings.DATABASES[alias]["NAME"]` 和 `connection.settings_dict["NAME"]`，让当前进程指向测试库。
3. 对测试库运行 migrate；按需要序列化迁移后的初始数据。
4. 确保连接已建立，返回保存原配置的结构。

SQLite 的 `DatabaseCreation._get_test_db_name()` 在未设置 `TEST["NAME"]` 时选择 `:memory:`，再变为按 alias 命名的共享内存 URI。因此当前项目不是默认创建 `test_db.sqlite3` 文件，也不是把开发库复制一份。`--keepdb` 可以保留测试库，但当前内存后端、并行方式和设置变化都需要单独确认，不把它当作开发数据的备份机制。

`teardown_databases()` 调用 `_teardown_databases()` 和具体后端的 `destroy_test_db()`；后者关闭连接、销毁或保留测试库，并恢复旧数据库名。`DiscoverRunner.run_tests()` 把清理放在 finally 中，避免普通失败阻止清理。异常发生在 setup 阶段或进程被强制结束时，仍应检查残留资源，而不是盲信 finally 能覆盖进程崩溃。

`setup_test_environment()` 还加入 `testserver` 到 ALLOWED_HOSTS、设置测试 DEBUG、替换为内存邮件后端，并安装插桩模板渲染函数。runner 默认 `debug_mode=False`，所以运行测试时 DEBUG 被设为 False，尽管项目 settings 当前为 True；`--debug-mode` 才显式设为 True。`teardown_test_environment()` 恢复这些全局状态。

## 5. TestCase：类级事务与方法级回滚

当前 14 项全部继承 `django.test.TestCase`。它继承 `TransactionTestCase`，但覆盖了 fixture setup/teardown 策略。

### 5.1 两层原子块

`TestCase.setUpClass()` 在数据库支持事务和保存点时调用 `_enter_atomics()`，结果存到 `cls.cls_atomics`；然后加载类 fixture、执行 `setUpTestData()`。`tearDownClass()` 调用 `_rollback_atomics(cls.cls_atomics)`，回滚类级原子块。

每个测试方法的 `_fixture_setup()` 再执行 `_enter_atomics()`，存到 `cls.atomics`。测试结束后的 `_fixture_teardown()` 检查必要的约束并回滚这层原子块。

`_enter_atomics()` 对允许的数据库逐个创建 `transaction.atomic(using=db_name)`，标记 `atomic._from_testcase=True`，手动 `__enter__()`。`_rollback_atomics()` 以逆序处理数据库，先 `transaction.set_rollback(True, using=db_name)`，再 `atomic.__exit__(None, None, None)`。传空异常不代表提交，因为 rollback 标志已强制设为 True。

可以用状态图理解：

```text
测试库迁移完成
  → 类级 atomic（setUpTestData / fixtures）
      → 方法级 atomic / savepoint
          setUp → test_* → tearDown
      → set_rollback(True)，退出方法级 atomic，数据回到类级状态
  → 所有方法结束，类级 rollback，数据回到类开始前
```

若后端不支持事务，`TestCase` 退回 `TransactionTestCase` 行为；若只缺保存点，类级和实例级处理会有所调整。因此“每个 TestCase 都固定生成两条完全相同的 SQL”不是跨后端事实。

### 5.2 setUp、setUpTestData 与对象身份

当前 `TaskViewTests.setUp()` 每个方法都会创建用户；六个视图测试互不影响，因为方法级回滚。类级共享数据应优先考虑 `setUpTestData()`，避免每个方法重复插入。

`setUpClass()` 会把执行 `setUpTestData()` 后变化的类属性包成 `TestData`，让不同测试取得隔离副本，而不是无条件共享同一个可变 Python 对象。仍然要遵守：查询数据库得到新实例、修改后 `refresh_from_db()`，不要假设另一个测试或另一连接能看到未提交对象。

### 5.3 使用边界

- TestCase 外层事务使真实提交、其他连接的可见性、`on_commit()` 和部分锁行为不能直接按生产理解。默认 `on_commit()` 回调不会在外层测试事务尚未真正提交时运行；它注册到连接上的提交回调队列。
- 不要在 TestCase 里随意 `transaction.commit()`；连接处于 atomic 时会抛 `TransactionManagementError`。
- `captureOnCommitCallbacks(execute=True)` 可测试回调注册和执行，但它不等价于多线程提交后通知。
- `databases` 默认只有 `default`；多库测试必须显式声明，防止未隔离的数据库访问。
- 测试通过只证明在事务包装下断言成立，不证明生产并发无丢失更新。

## 6. TransactionTestCase 与 serialized_rollback：够用即可

`TransactionTestCase` 不用每方法 atomic 回滚。`_fixture_setup()` 可重置序列、恢复快照、加载 fixtures；`_fixture_teardown()` 调用 `flush`，`_post_teardown()` 还可关闭连接。它能测试真实 commit/rollback 和跨连接行为，但通常更慢，也更容易受数据顺序、外键和序列重置影响。

`reset_sequences=True` 是 TransactionTestCase 的能力；在支持事务的 TestCase 上设置会抛 `TypeError`。不要靠主键等于 1 来表达业务正确性。

`serialized_rollback=True` 让 runner 在测试库初始化时保存序列化内容。TransactionTestCase 的 teardown 先 flush；下一次 `_fixture_setup()` 若发现 `_test_serialized_contents`，会反序列化恢复迁移后的初始数据。它主要解决不支持事务的数据库或 flush 后需要初始数据等场景；序列化/反序列化整个初始数据可能很慢，也可能暴露自定义序列化问题。当前项目没有理由默认打开它。

选择顺序：普通模型/表单/请求测试用 `TestCase`；必须验证真实提交、连接之间可见性或某些事务错误时才用 `TransactionTestCase`；真正生产数据库的锁与隔离仍要在该数据库的临时环境验证。

## 7. Client.request：进程内 WSGI，不是 HTTP 客户端

`django.test.Client` 继承 `ClientMixin` 与 `RequestFactory`。每个实例保存 cookies，所以有状态；测试基类的 `self.client` 提供隔离入口。

调用链：

```text
client.get/post/generic(...)
  → RequestFactory 编码 query/body/header
  → Client.request(**request)
       environ = self._base_environ(**request)
       连接 template_rendered / got_request_exception 信号
       response = self.handler(environ)
            ClientHandler.__call__
              load_middleware（首次）
              request_started 信号
              WSGIRequest(environ)
              BaseHandler.get_response(request)
                中间件 → URL resolver → view → 模板
              response.wsgi_request = request
              非流式响应 response.close() → request_finished
       断开信号；必要时重抛视图异常
       附加 client/request/templates/context/resolver_match
       self.cookies.update(response.cookies)
```

`_base_environ()` 创建包含 `PATH_INFO`、请求方法、`testserver`、80 端口、`wsgi.input` 等的字典。没有 DNS、TCP accept、HTTP 字节流解析或网卡；因此它不会验证真实反向代理、服务器超时、chunked 编码、TLS、header 大小限制和某些部署行为。

它与直接调用视图不同：会经过项目 middleware、认证、消息、URL 分发和异常处理。`RequestFactory` 则只创建请求对象，适合直接调用单个视图；不要混淆二者。

默认 `Client(enforce_csrf_checks=False)`，ClientHandler 给请求设置 `_dont_enforce_csrf_checks=True`，CsrfViewMiddleware 在接受前走测试旁路。这不是生产也关闭 CSRF。安全测试应显式使用 `Client(enforce_csrf_checks=True)`，先 GET 表单并提交真实 token；必要时还要设置正确 Origin/Referer。

## 8. login、session 与 cookies

`ClientMixin.login(**credentials)` 调用 `authenticate()`，成功后 `_login(user)`，失败返回 False。当前测试多次调用 `self.client.login(...)` 却没有断言返回值；如果用户名或密码错误，后续受保护请求可能只是重定向，让失败原因变隐蔽。更稳的测试应 `self.assertTrue(self.client.login(...))`，不依赖当前鉴权逻辑偶然报错。

`_login()` 创建一个假的 HttpRequest，取得 session，调用 `django.contrib.auth.login()`，显式 `request.session.save()`，再把 session key 写入 Client cookies。它验证认证后端和 session 写入，但没有向登录视图发 POST，因此不覆盖登录模板的表单渲染、CSRF 和重定向。`force_login()` 可绕过凭证验证，适合测试“已登录后的业务”，不适合测试密码正确性。

`client.session` 根据 session cookie 打开对应 SessionStore；没有 cookie 时创建并保存新 session，再设置 cookie。对 session 字典直接赋值后仍需按后端语义保存；测试结束由 TestCase 数据隔离负责数据库 session 记录，而不是每个 Client 自动清库。

响应 cookie 在 `Client.request()` 末尾并回 Client；下一次 `_base_environ()` 再把 cookies 编为 `HTTP_COOKIE`。这与浏览器的部分状态行为相似，但不是完整浏览器实现。

## 9. response.context 与 templates 的信号来源

测试环境的 `instrumented_test_render()` 在模板实际渲染时发送 `template_rendered` 信号。`Client.request()` 临时连接 `store_rendered_templates()`：后者追加 template，并复制当时的 context。finally 中断开信号，避免接收器泄漏到后续请求。

于是 `response.templates` 是模板对象列表，`response.context` 是一个或多个 Context 的包装；只有一个 context 时被展平。当前测试使用：

- `response.context["tasks"]` 检查筛选和分页。
- `response.context["projects"].get(...)` 检查 annotation。

这是 Django 模板插桩数据，不是 HTTP 标准响应字段，也不会从 HTML 反解析出来。多个模板、继承、include 和 context processor 都会影响其结构。若视图直接 `HttpResponse`、没有实际渲染模板、重定向但未 follow，或者异常中断，不能假设总有相同 context。要验证浏览器实际内容，还需 `assertContains`、`assertTemplateUsed`，或浏览器级测试。

`got_request_exception` 让 Client 保存异常信息，默认 `raise_request_exception=True` 会重新抛出，便于调试；若只检查 500 响应可配置该行为，但不能把“拿到 500”当作业务异常已修复。

## 10. 当前 14 项覆盖了什么

| 测试类 | 数量 | 已覆盖的可见行为 |
| --- | ---: | --- |
| `TaskModelTests` | 1 | 新 Task 默认未完成 |
| `TaskViewTests` | 6 | 创建页匿名重定向；登录创建并绑定 owner；他人任务更新 404；本人更新及持久化；删除只用 POST；mine 过滤 |
| `TaskFormTests` | 2 | 标题不足 3 字报错；恰好 3 字有效 |
| `TaskListTests` | 2 | 每页 2 条的两页长度；done 状态筛选 |
| `ProjectViewTests` | 2 | 项目任务计数；项目详情不含他项目任务 |
| `RegistrationTests` | 1 | 注册、密码哈希校验、登录 session 用户 ID |

这些断言能防止一批回归，但并非完整规格。至少还有以下缺口：

- 非法页码、0、负数、越界和空列表；分页排序稳定性与 SQL 数量。
- 消息 PRG 的“出现一次后消失”；创建失败不产生成功消息。
- 他人任务删除、task_detail 的访问策略、todo/mine/status 组合、GET 创建/更新表单、无效 POST 不改库。
- 注册弱密码/两次密码不一致/重复用户名；登录失败、logout 必须 POST；`login()` 返回值未断言。
- Admin 注册、搜索、筛选、list_select_related 与权限矩阵。
- 显式 CSRF、Host 校验、安全 headers；真实 WSGI/ASGI 部署行为。
- 多步写入失败回滚、跨连接可见性、锁、隔离级别、死锁与重试。
- Project.name 等模型边界、数据库约束与并发唯一性（当前未声明唯一约束，不能假设存在）。

缺口不等于每个都必须在本课程补齐；应依据风险、业务不变量和维护成本排序。

## 11. VS Code 调试与可重复实验

### 11.1 断点路线

项目已有 `.vscode/launch.json`，但其中只有名为 "Django Server" 的 runserver 配置，并没有测试专用配置。若要在 VS Code 中调试测试，可自行新增一个调试配置（非项目现状）：选择项目解释器，设置 `justMyCode: false`，程序参数为 `manage.py test tasks.tests.TaskListTests --noinput --verbosity 2 --parallel=1`。测试标签是点分模块/类路径；`tasks` 表示应用目录发现（本机 13 项），`tasks accounts` 合起来是 14 项。不要把 `tasks/tests.py` 当文件路径标签传入；不要首先运行全部并行测试。

| 顺序 | 模块与符号 | 观察重点 |
| --- | --- | --- |
| 1 | `test.Command.handle()` | runner 类、test_labels、options |
| 2 | `DiscoverRunner.run_tests()` | suite、databases、serialized_aliases、finally |
| 3 | `BaseDatabaseCreation.create_test_db()` | 测试 NAME 切换、迁移、旧配置 |
| 4 | `TestCase.setUpClass()` | `cls_atomics`、setUpTestData |
| 5 | `TestCase._fixture_setup/_fixture_teardown()` | 方法级 atomic、强制 rollback |
| 6 | `Client.request()` | environ、信号连接/断开、response 附加字段 |
| 7 | `ClientHandler.__call__()` | WSGIRequest、完整 middleware、无 socket |
| 8 | `ClientMixin.login/_login()` | authenticate 返回值、session.save、cookie |
| 9 | `store_rendered_templates()` | template 与复制后的 context |

在 CALL STACK 中先辨认三层：管理/runner 层、unittest 生命周期层、应用请求层。Step Into `response = self.handler(environ)` 才进入请求；Step Over 只能看到响应摘要。观察 `connection.in_atomic_block`、`savepoint_ids`、测试方法名和 SQL 日志，别在循环里无差别打印所有请求数据。

### 11.2 四个学习者实验

1. **隔离性：** 在两个测试里创建同标题任务，分别查看计数；断点确认测试库 NAME 与 `cls.atomics`。再运行 `--shuffle` 多次，检查是否错误依赖执行顺序。
2. **Client 边界：** 对同一 URL 分别使用 RequestFactory 直接调用与 Client.get，记录 middleware、resolver、session 和 response.context 的差别。用 `assertNumQueries` 区分认证与业务 SQL。
3. **模板信号：** 请求 `task_list`，查看 `response.context` 和 `response.templates`；再请求 `health`（直接 HttpResponse），解释差异。
4. **CSRF：** 对同一受保护 POST 使用默认 Client 与 `Client(enforce_csrf_checks=True)`；后者先 GET 并提取 token。实验只在测试库运行，不为通过测试而关闭生产 CSRF。

可选使用 `--debug-sql` 查看失败用例 SQL，`--durations 5` 找慢测试，`--failfast` 缩小失败范围。SQL 日志可能包含测试数据，不要在公开报告里泄露真实凭据。

## 12. 常见误区与熟练使用清单

- “Django 测试直接用开发库”——错误；runner 切换到测试库，但自定义脚本、外部进程和 TEST 配置必须审查。
- “测试结束自动删除开发库”——错误且危险；销毁目标是测试库，仍须避免把生产 NAME 错配为 TEST NAME。
- “TestCase 就是 TransactionTestCase 的别名”——错误；前者主要回滚，后者 flush。
- “测试事务可以证明生产事务”——错误；外层 atomic 改变可见性和提交语义。
- “Client 是简化浏览器/真实 HTTP 请求”——错误；它是进程内 WSGI 驱动器，保留 cookie 但不执行 JS。
- “默认 Client POST 通过证明 CSRF 正确”——错误；默认不强制 CSRF。
- “client.login 覆盖登录页”——错误；它 authenticate 后直接写 session。
- “response.context 永远可用”——错误；它依赖测试插桩与实际模板渲染。

熟练使用标准：能只运行一个测试方法；能解释测试库全生命周期；能选用 TestCase 而非惯性使用 TransactionTestCase；能断言状态码、数据库副作用、context、模板与消息；能验证登录成功而不是忽略返回值；能为 CSRF 和真实部署另建测试层；能用 SQL 预算表达性能回归，而非只测响应码。

## 13. 自测、独立任务与待验证

### 自测

1. 为什么 runner 先 build_suite，再 setup_databases？
2. SQLite 当前为何使用共享内存 URI，旧数据库 NAME 在哪里恢复？
3. `_rollback_atomics()` 既然传 `(None, None, None)`，为何仍回滚？
4. 为什么 TestCase 不适合直接测试其他连接看到已提交数据？
5. `serialized_rollback` 与“每个测试必开”是什么关系？
6. Client 请求经过了哪些真实 Django 组件，又跳过了哪些网络组件？
7. `response.context["tasks"]` 与 HTML 中任务列表的证据强度有何差别？

### 独立任务

不修改现有业务，设计一组新增测试规格：非法分页、消息一次性、登录失败、无效创建 POST、他人删除、严格 CSRF。每条写清 Arrange/Act/Assert、数据库前置、预期 SQL 预算和是否可在 TestCase 中成立。任选两条由学习者自行实现并运行，提交前后查询日志；不要用降低安全性的方式让测试通过。

### 待学习者验证

- [ ] 在 setUpClass 与方法结束断点看到两层 atomic 的实际状态。
- [ ] 捕获 `response.context` 的单/多模板差异。
- [ ] 验证默认与严格 CSRF Client 的不同结果。
- [ ] 比较 shuffle/reverse 下测试是否独立。
- [ ] 若启用并行，确认 Windows spawn 与测试库克隆行为，而非沿用本讲单进程结论。

## 14. 课程恢复点 / 后续

- 当前完成：静态读取 runner、测试库 creation、TestCase/TransactionTestCase、ClientHandler/Client 与模板信号；14 项测试真实通过。
- 下一动作：先调试一个 `TaskListTests` 方法，从 runner 走到 ClientHandler，再观察一次回滚。
- 后续第 20 讲：进入 `Atomic` 状态机、连接生命周期、runserver 线程与数据库锁，明确当前项目没有声明的多步事务保护。

## 下一讲

[第 20 讲：事务状态机、连接归属与并发边界](20-transactions-connections-concurrency.md)。
