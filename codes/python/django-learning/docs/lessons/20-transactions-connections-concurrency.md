# 第 20 讲：事务状态机、连接归属与并发边界

> 环境：Python 3.12.16、Django 5.2.19。阅读顺序是先连接与 autocommit，再 `Atomic`，最后锁与隔离。数据库内部的锁实现不能只靠 Python 源码推断。

## 1. 目标与边界

本讲回答：

1. ORM 的一次 `save()` 在 autocommit 下意味着什么，多个 `save()` 为什么不会自动成为一个事务？
2. `transaction.atomic()` 怎样修改 `DatabaseWrapper` 状态，嵌套时为何通常使用 savepoint？
3. `ATOMIC_REQUESTS` 在哪里包装视图，它能保证什么、不能保证什么？
4. `connections["default"]` 为何不是全进程共享一个连接，runserver 多线程带来什么边界？
5. `select_for_update()` 与数据库隔离级别、SQLite/PostgreSQL 的能力差在哪里？

本讲不修改 settings，不开启 `ATOMIC_REQUESTS`，不运行开发库竞争写入，不虚构项目现有保护。**当前 `config.settings.DATABASES["default"]` 只有 SQLite ENGINE/NAME；`ATOMIC_REQUESTS` 使用默认 False，`AUTOCOMMIT` 默认 True。当前前台 create/update/delete 视图没有显式 `transaction.atomic()`，也没有 `select_for_update()`。**

`Model.save()` 内部会处理单条保存所需的 SQL/标记，但不能据此声称多个业务步骤已原子化。Admin 自己的写视图存在事务包装，与前台无关。

## 2. 架构位置与项目入口

```text
request
  → BaseHandler._get_response
      → make_view_atomic(callback)     仅 ATOMIC_REQUESTS 开启时包事务
      → tasks.views.task_create/update/delete 或学习者扩展视图
          → Form / Model
          → QuerySet / Model.save/delete
          → SQL compiler + CursorWrapper
          → connections[alias]
              → DatabaseWrapper
                  connection / autocommit / in_atomic_block
                  savepoint_ids / atomic_blocks / needs_rollback
                  run_on_commit / close_at / _thread_ident
              → sqlite3 或其他 DB-API 驱动
```

项目当前 `task_create` 看似有多个步骤，实际业务写入边界值得细读：`form.save(commit=False)` 只构造/同步内存实例，`task.owner = request.user` 仍是 Python 赋值，`task.save()` 才持久化。当前这些步骤里只有最后一次真正写 Task；不能把“用了 commit=False”当成事务。项目目前没有需要两次业务 INSERT/UPDATE 的前台视图，所谓多步写入只能在后续扩展中设计和验证。

学习者将要设计的“创建 Project 再创建关联 Task”“更新任务同时写审计记录”才是多步写入示例。本讲只给实验规格，不在项目中添加模型或视图。

## 3. autocommit：每条 SQL 的提交语义与业务原子性

`django.db.utils.ConnectionHandler.configure_settings()` 为每个数据库补默认值：`ATOMIC_REQUESTS=False`、`AUTOCOMMIT=True`、`CONN_MAX_AGE=0`、`CONN_HEALTH_CHECKS=False` 等。当前项目未覆盖这些值。

Django 默认 autocommit 的意义是：没有显式事务时，每个独立的 INSERT/UPDATE/DELETE 由数据库自己的事务边界提交。它不等于“没有事务”，而是“事务不跨越整个业务代码块”。

```python
# 仅是反例，不是当前项目代码：
project.save()       # 第 1 次独立写入
task.project = project
task.save()          # 第 2 次独立写入；若这一步失败，project 可能已存在
```

如果第 2 次写入失败，Python 异常不会自动撤销第 1 次提交。反之，`with transaction.atomic():` 提供的是同一数据库连接上多条语句的共同提交/回滚；它不自动处理文件系统、邮件、第三方 HTTP、缓存等非数据库副作用。

还需区分：

- **异常回滚**：原子块内数据库写入可撤销。
- **业务校验**：表单无效若根本没写库，事务不是校验器。
- **并发正确性**：两个事务都可能“成功提交”，但最终结果仍可能丢失更新。
- **跨库原子性**：每个 `using` 有自己的连接与事务；两个数据库不自动获得分布式两阶段提交。

## 4. DatabaseWrapper：连接对象与事务状态是同一体

`django.db.backends.base.base.BaseDatabaseWrapper.__init__()` 初始化两层重要状态：

```text
连接生命周期：connection=None、close_at、closed_in_transaction、errors_occurred
事务状态：autocommit、in_atomic_block、savepoint_ids、atomic_blocks、
          commit_on_exit、needs_rollback、rollback_exc、run_on_commit
线程保护：_thread_ident、_thread_sharing_count、锁
```

`DatabaseWrapper` 是 Django 对驱动的包装；`wrapper.connection` 才是 sqlite3/psycopg 等 DB-API 连接。读取 `connections["default"]` 通常只创建 wrapper，并不立即连接数据库。

`BaseDatabaseWrapper._cursor()` 先检查健康状态，`ensure_connection()`，再创建并包装 cursor。`ensure_connection()` 在底层连接为 None 时调用 `connect()`。`connect()` 的顺序是：检查设置、重置旧事务状态、计算 `close_at`、`get_connection_params()`、`get_new_connection()`、`set_autocommit(settings_dict["AUTOCOMMIT"])`、初始化连接状态、发 `connection_created` 信号。

SQLite 后端的 `get_connection_params()` 形成 database、类型检测和 OPTIONS；`get_new_connection()` 调用 `sqlite3.connect`，注册函数并打开外键检查。底层 `check_same_thread=False` 只是允许驱动层共享，Django 上层 `_thread_ident` 仍负责阻止未经许可的跨线程使用。不要把这两个开关混为一谈。

## 5. transaction.atomic 与 Atomic 状态机

### 5.1 工厂与输入输出

`django.db.transaction.atomic(using=None, savepoint=True, durable=False)` 返回 `Atomic` 实例；若直接装饰可调用对象，则返回包装后的函数。`Atomic` 继承 `ContextDecorator`，可作 context manager 或 decorator。

`using` 是数据库别名，不是连接对象；`savepoint=False` 表示嵌套时不主动创建保存点；`durable=True` 要求成为最外层真实事务，避免外层后来回滚让“已提交”的假设失效。`TestCase` 创建的 atomic 标记 `_from_testcase`，会影响 durable 的检查规则；测试内部结构不能直接照搬为生产行为。

### 5.2 进入最外层

`Atomic.__enter__()` 先通过 `get_connection(using)` 选择 wrapper。若不在 atomic：

1. 设 `commit_on_exit=True`、`needs_rollback=False`。
2. 若 autocommit 已被外部关闭，记录这不是自己开启的最外层，后续不擅自提交。
3. 正常情况下 `set_autocommit(False, force_begin_transaction_with_broken_autocommit=True)`，然后 `in_atomic_block=True`。
4. 把自己压入 `atomic_blocks`。

SQLite 特殊点：基础 `set_autocommit()` 检查后端是否有 `_start_transaction_under_autocommit()`，SQLite 会显式执行 `BEGIN`，或按 OPTIONS 的 `transaction_mode` 执行 `BEGIN DEFERRED/IMMEDIATE/EXCLUSIVE`。这是为了绕过 Python sqlite3 保存点/隐式事务的历史问题；不要凭“关闭 autocommit 就一定立即 BEGIN”概括所有后端。

### 5.3 嵌套与保存点

若已在 atomic 中，且 `savepoint=True`、`needs_rollback=False`，调用 `connection.savepoint()`，把 ID 压入 `savepoint_ids`；否则压入 None。保存点 ID 含线程标识和递增计数。

退出时：

- 内层正常：释放保存点；最外层正常才 commit。
- 内层异常且有保存点：回滚到保存点并释放，外层有机会在捕获异常后继续。
- 内层异常但 `savepoint=False`：标 `needs_rollback=True`，让更外层处理，不能假装只撤销一小块。
- 最外层异常：rollback；最后恢复 autocommit。
- commit 自身失败：尝试 rollback，再抛原数据库异常。

这就是保存点的价值：局部失败可恢复到块入口，同时不提前提交整个外部事务。它不是嵌套出多个独立事务。

### 5.4 被捕获的数据库异常与 broken transaction

典型错误：

```python
# 反例：不要把已失败 SQL 当作可忽略的普通 Python 异常。
with transaction.atomic():
    obj.save()
    try:
        other.save()       # 假设触发数据库 IntegrityError
    except IntegrityError:
        pass
    More.objects.all()     # 当前事务可能需要整体回滚
```

`BaseDatabaseWrapper.validate_no_broken_transaction()` 在 `needs_rollback` 时抛 `TransactionManagementError`。若确需局部恢复，把 `try/except` 放在**内层 `with transaction.atomic()` 外**，让该块先回滚保存点：

```python
with transaction.atomic():
    obj.save()
    try:
        with transaction.atomic():
            other.save()
    except IntegrityError:
        handle_known_conflict()
```

即使如此，也只捕获明确可恢复的异常，不用 `except Exception` 隐藏编程错误。数据库约束延迟检查、连接断开和后端差异还可能让错误在 commit 时出现。

## 6. ATOMIC_REQUESTS：视图边界而非万能边界

`BaseHandler._get_response()` 在 URL 解析和 view middleware 后调用 `make_view_atomic(callback)`。后者遍历数据库配置，对开启 `ATOMIC_REQUESTS` 且未被 `non_atomic_requests` 排除的视图执行 `transaction.atomic(using=alias)(view)`。

由此可确定边界：视图函数主体在事务中；请求进入视图前的所有 middleware 不因此全部进入同一事务，响应中间件和流式响应发送也不应被默认为该原子块的一部分。视图正常返回通常提交，异常离开包装通常回滚。事务包住视图不代表 `on_commit` 回调在视图 return 语句之前执行。

当前 Django 源码对 async view 与 ATOMIC_REQUESTS 的组合直接抛 `RuntimeError`，因此不能把开关当作 ASGI 下任意异步视图的通用方案。

即使开启，仍有边界：

- 长事务、流式响应、慢外部调用会延长锁与连接占用。
- 多数据库各包一个事务，不等于全局分布式提交。
- 前端重试、客户端断开和超时不一定取消已完成数据库提交。
- 锁顺序、隔离级别、丢失更新仍需单独设计。

本项目应保持“未启用”的事实；学习者若做对照实验，应使用单独 settings 模块和测试库，不在本课程直接修改 settings.py。

## 7. 多步写入的推荐规格，而非项目现状

假设学习者以后写“创建 Project 与首个 Task”的视图，可先画不变量：

```text
输入通过表单校验
  → 同一 default 连接的 transaction.atomic()
      创建 Project
      创建 Task(project=project, owner=request.user)
      可选：同事务写审计记录
  → 只有全部成功才提交
  → 提交后发送通知：transaction.on_commit(...)
```

为什么把消息放在写库后仍不保证“只通知已提交”？消息 cookie/session 与任务可能涉及不同存储，重定向响应阶段还可能失败；它不是业务事务日志。对邮件、队列等副作用使用 `on_commit` 能减少回滚后误发，但回调执行失败、进程崩溃、任务重试仍需要幂等与运维设计。

事务应尽量短：先解析和验证输入，再进入 atomic；不要在锁内调用外部网络服务。多步任务还要写失败测试，例如让第二次保存触发已知约束并断言第一步不存在；测试若包在 TestCase 外层 atomic 中，应理解它验证的是回滚结果，不是完整生产并发。

## 8. 线程本地 connections：同一全局入口，不同线程对象

`django.db.connections` 是 `ConnectionHandler`。其基类 `BaseConnectionHandler.__init__()` 创建 `asgiref.local.Local(self.thread_critical)`；`ConnectionHandler.thread_critical=True`，因此连接是严格线程关键的本地状态。

`BaseConnectionHandler.__getitem__()` 的逻辑是：先取当前上下文的 alias 属性，不存在就 `create_connection(alias)` 并保存。`ConnectionHandler.create_connection()` 按 ENGINE 加载后端，返回 `DatabaseWrapper(settings_dict, alias)`。

所以：

```text
主线程 connections["default"]       → wrapper A → DB-API connection A
请求线程 1 connections["default"]   → wrapper B → DB-API connection B
请求线程 2 connections["default"]   → wrapper C → DB-API connection C
```

这类似游戏服务器的“每 worker/连接上下文状态”，不是全局可变单例。不要在线程池任务之间传递 ORM 连接、cursor 或依赖当前连接的未求值 QuerySet，不要假设新线程能直接看到主线程未提交写入。

`asgiref Local` 也能区分一些异步上下文，但 Django 的数据库操作仍有 async 安全限制；不能由此推出同步 ORM 可以在事件循环中随意并发。ASGI 同步视图经 `sync_to_async` 调度，具体线程归属和事务连接边界需实测。

## 9. runserver threading 与连接关闭

`runserver.Command` 提供 `--nothreading` 与 `--noreload`。`inner_run()` 把 `options["use_threading"]` 传给 `django.core.servers.basehttp.run()`；后者在线程模式下动态构造 `(socketserver.ThreadingMixIn, server_cls)` 的 server，并设 `daemon_threads=True`。`ThreadedWSGIServer` 还显式继承 ThreadingMixIn/WSGIServer。

因此默认 runserver 可并发处理请求；自动重载则涉及额外进程。调试用 `--noreload` 减少父子进程噪声，用 `--nothreading` 可做“无竞争”的对照，但不能据此证明线程模式正确。

请求开始/结束的信号会触发旧连接回收；`BaseDatabaseWrapper.close_if_unusable_or_obsolete()` 检查 autocommit 是否恢复、是否有不可恢复错误、是否超过 `close_at`。默认 `CONN_MAX_AGE=0` 使连接在请求结束时过期，持久连接可通过大于 0 的值减少建连成本，但必须考虑数据库连接总量。

`CONN_HEALTH_CHECKS=True` 时，请求间回收后下次使用前可检查可用性。数据库掉线、连接被服务端杀死、长事务中 close 都有专门状态；`close()` 在 atomic 内会标 `closed_in_transaction/needs_rollback`，不是让剩余 SQL 静默换连接并继续提交。

生产 worker 数 × 每 worker 线程/协程模型 × 每进程多数据库，会共同决定连接峰值。Django 默认不是通用连接池；具体第三方池、数据库代理和 server 参数必须另测。

## 10. select_for_update：行锁声明与编译检查

`QuerySet.select_for_update(nowait=False, skip_locked=False, of=(), no_key=False)` 克隆 QuerySet，设置 `_for_write=True` 和查询中的锁选项。`nowait` 与 `skip_locked` 同时使用会在 Python 层抛 `ValueError`。

`SQLCompiler.as_sql()` 只在后端 `features.has_select_for_update=True` 时进入锁编译分支并生成锁子句。在这个分支内，若后端支持事务且当前仍是 autocommit，会抛 `TransactionManagementError`，所以支持行锁的后端上的典型模式是：

```python
with transaction.atomic():
    task = Task.objects.select_for_update().get(pk=task_id)
    # 基于已锁定状态做短小的更新。
```

它适合保护“读取—判断—更新”之间的间隙，但并不能 magically 让以下操作都正确：

- 不经过同一行锁的写入路径。
- 先读、离开 atomic、再写的长流程。
- 锁不同行导致顺序相反的并发事务（可能死锁）。
- 不存在记录的范围/谓词锁需求；普通行锁不能锁住“尚不存在”。
- 跨数据库或外部服务的一致性。

`nowait/skip_locked/of/no_key` 的支持由后端能力决定。锁的范围和持有时间由数据库及隔离级别决定，不由 QuerySet 名字决定。

反过来说，在“不支持 select_for_update”的 SQLite 上，编译器的基础检查不会仅因 autocommit 就给这个查询抛锁外事务异常，而是静默不生成锁子句。这正是必须检查 `connection.features.has_select_for_update` 与 SQL 的原因，不能把“代码没报错”当作已经加锁。

## 11. SQLite 与生产数据库：不要跨后端证明锁

本机 `django.db.backends.sqlite3.features.DatabaseFeatures` 明确 `supports_transactions=True`、`can_rollback_ddl=True`、`can_release_savepoints=True`，但没有打开 `has_select_for_update`；基础 features 默认它为 False。SQLite 编译 `select_for_update()` 查询时不会生成 `FOR UPDATE`，不能把它解释为“SQLite 提供了等效行锁”。

SQLite 源码注释说明其隔离为 SERIALIZABLE，但实际写并发还受单写者、数据库级锁、journal 模式、BEGIN 时机和 busy timeout 等影响。SQLite 报 `database is locked` 是一种后端行为，不是 PostgreSQL 行锁竞争的可移植复现。

本机 PostgreSQL features 明确支持 `select_for_update`、NOWAIT、SKIP LOCKED 和 OF；但本课程没有 PostgreSQL 实例，也没有实测。PostgreSQL 常见的 READ COMMITTED 下，两次语句可能看到不同已提交快照；事务中的读取不必然锁住其他事务。MySQL、Oracle 又有自己的锁语法、隔离与约束行为。

**必须保留的边界：**

- 在 SQLite 测试通过原子回滚，只能证明当前后端的这部分行为。
- 迁移到生产数据库后重跑约束、锁、死锁、重试、跨连接可见性和 explain 测试。
- 测试数据库应与生产同种类、兼容版本和关键配置；否则只叫功能测试，不叫生产并发证明。
- 对锁超时、死锁可选择明确重试策略，但整个事务必须重来，且外部副作用要幂等；不能仅重试失败的那条 UPDATE。

## 12. 可重复实验（只用隔离测试库）

### 实验 A：autocommit 与最外层 atomic

在 VS Code 调试一个 `TestCase` 方法，断在 `BaseDatabaseWrapper.connect()`、`Atomic.__enter__()` 和 `__exit__()`。观察：

```python
connection.alias
connection.connection is None
connection.autocommit
connection.in_atomic_block
connection.savepoint_ids
connection.atomic_blocks
connection.needs_rollback
```

注意 TestCase 已经预先开启事务，所以“最外层”指你当前调试的代码块，不一定是数据库物理事务最外层。要观察无测试包装的相对状态，可用单独进程加显式 `DATABASES["default"]["TEST"]["NAME"]` 的测试 runner，不要直接 shell 写开发库。

### 实验 B：嵌套保存点回滚

在学习者自己的临时测试库中创建两条独立模型记录，内层 atomic 故意触发异常并回滚保存点，断言外层记录存在、内层写入不存在。再对比 `savepoint=False`，记录 `needs_rollback` 和后续查询异常。该实验适合 TestCase；若验证真实提交可见性才改用 TransactionTestCase。

### 实验 C：线程连接身份

只在测试进程内启动两个线程，分别读取 `id(connections["default"])`、wrapper `_thread_ident` 和底层 connection 身份；确保每线程自行关闭/回收自己的连接。不要从主线程把 wrapper 传给另一线程执行查询。记录“alias 相同但对象不同”，并说明 TestCase 未提交数据对其他连接是否可见。

### 实验 D：锁能力的负面对照

在当前 SQLite 测试库构造 `Task.objects.select_for_update()`，检查 `connection.features.has_select_for_update` 和实际 SQL。预期不能看到 `FOR UPDATE`。不要通过手工改 features 假装支持锁；真正的 NOWAIT/SKIP LOCKED、两个事务竞争与重试留到 PostgreSQL 临时环境。

## 13. VS Code 调试调用栈与变量

推荐一次只跟一个状态转换：

| 断点 | Step Into 目标 | 必看变量 |
| --- | --- | --- |
| `BaseHandler.make_view_atomic()` | 视图 wrapper | `connections.settings`、alias、`ATOMIC_REQUESTS=False` |
| `BaseDatabaseWrapper._cursor()` | `ensure_connection/connect` | 底层 `connection`、`settings_dict`、线程 ID |
| `Atomic.__enter__()` | `set_autocommit()`、SQLite BEGIN | autocommit、atomic_blocks、savepoint_ids |
| `Atomic.__exit__()` | commit/rollback/savepoint | `exc_type`、sid、needs_rollback |
| `BaseConnectionHandler.__getitem__()` | `create_connection()` | 当前线程的 `_connections`、alias |
| `SQLCompiler.as_sql()` 的 for-update 段 | 后端 features/ops | autocommit、`has_select_for_update`、锁选项 |

CALL STACK 看到 `Model.save()` 不等于整个视图有事务。应在栈里找 `Atomic.__enter__/__exit__` 对应业务块或 `make_view_atomic` 的 wrapper，并在 Variables 中验证连接状态。断在数据库驱动内部时不要修改源码，只读状态与调用关系。

## 14. 异常、常见误区与熟练使用清单

常见异常：

- `TransactionManagementError`：atomic 内手动 commit/rollback、事务已损坏仍查询、支持锁的后端在 autocommit 下执行 select_for_update 等。
- `IntegrityError`：约束失败；不要吞掉后继续不确定的事务。
- `OperationalError`：锁超时、连接或后端运行问题等，具体原因看 `__cause__` 与数据库日志。
- `NotSupportedError`：后端不支持请求的锁选项或 SQL 能力。
- `DatabaseError` 跨线程检查：复用了其他线程创建的 wrapper。
- durable 嵌套 `RuntimeError`：代码要求真实提交边界却位于其他 atomic 内。

误区清单：

- “多个 Model.save 默认一起回滚”——错。
- “atomic 嵌套就开启独立事务”——错，通常是 savepoint。
- “atomic 能防止所有并发异常”——错，原子性不是隔离性全部。
- “ATOMIC_REQUESTS 包含所有 middleware 与响应发送”——错。
- “所有请求共享一个数据库连接”——错。
- “select_for_update 是 Python 互斥锁”——错，是数据库查询能力。
- “SQLite 没 FOR UPDATE 就等于有行锁”——错。
- “CONN_MAX_AGE 越大越好”——错，需计算总连接和失效成本。
- “当前项目 Admin 有 atomic，所以前台也安全”——错。

熟练使用时应能：写出最短事务边界；为第二步失败写回滚断言；解释保存点与 needs_rollback；选择正确 using；把通知放到 on_commit 并考虑幂等；识别线程与连接归属；在目标数据库构造可控竞争；根据锁冲突重试整个事务；用 SQL/日志定位锁而不是靠 sleep 碰运气。

## 15. 自测、独立任务与待验证

### 自测

1. 当前项目 create 视图有没有业务级多步事务保护？为什么 Admin 的事务不能作为证据？
2. `Atomic.__enter__()` 在 autocommit、嵌套、外部已关闭 autocommit 三种情况下分别做什么？
3. 为什么内层捕获 IntegrityError 后继续查询可能失败？怎样用保存点正确划分？
4. `ATOMIC_REQUESTS` 包装调用栈的哪一层，为什么不是整个请求？
5. 为什么不同线程的 `connections["default"]` 可以得到不同 wrapper？
6. SQLite 与 PostgreSQL 的 `select_for_update` 有什么已读源码证据？
7. 为何锁冲突后的重试必须重跑整个事务？

### 独立任务

为“创建 Project + 首个 Task + 审计记录”的设计文档写事务边界、权限校验、约束、on_commit 通知和失败测试。再为“批量完成任务”写两个并发请求的时间线，分别分析无锁读取后更新、行锁方案、条件 UPDATE 方案。不要求现在实现；明确哪些结论需 PostgreSQL 环境，不把方案直接写成当前项目已有功能。

### 待学习者验证

- [ ] 用断点记录本机 TestCase 嵌套 atomic 的状态，而非假定无外层事务。
- [ ] 实测保存点正常释放、异常回滚、savepoint=False 的差异。
- [ ] 实测两个线程的 wrapper 身份及清理。
- [ ] 在独立 PostgreSQL 测试环境验证 FOR UPDATE、NOWAIT、死锁和隔离；当前未执行。
- [ ] 若评估持久连接，测量目标部署的请求结束关闭/健康检查与连接峰值。

## 16. 课程恢复点 / 后续

- 当前完成：静态读取 `transaction.Atomic`、连接基础类、ConnectionHandler/Local、runserver 多线程、锁编译与 SQLite/PostgreSQL features；未改配置、未写开发库、未运行生产数据库竞争。
- 下一动作：在隔离测试中先完成保存点状态实验，再学习生产数据库的隔离与锁实测。
- 后续第 21 讲：把这些边界放入结课项目规格，连同 SQL 预算、部署、安全、静态文件和排错流程一起验收。

## 下一讲

[第 21 讲：结课综合项目、系统排错与生产边界](21-capstone-production-boundaries.md)。
