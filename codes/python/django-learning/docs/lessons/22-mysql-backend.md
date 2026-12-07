# 第 22 讲：MySQL 后端、迁移、SQL 与锁边界

> 前置：[WSL MySQL/Redis 实验准备](../labs/00-wsl-mysql-redis.md)  
> 环境基准：Python 3.12.16、Django 5.2.19、PyMySQL 1.2.4（经 `install_as_MySQLdb` 适配；mysqlclient 2.3.2 为可选替代）。  
> 本讲是可选实验课。默认项目仍是 SQLite；只有显式使用 `--settings=config.settings_mysql` 才连接 MySQL。

## 1. 目标与边界

本讲回答：

1. 把 `ENGINE` 从 SQLite 改成 MySQL，究竟改变了哪些层？
2. Django 的 MySQL backend 怎样建立连接、检查版本、创建测试库、生成 DDL？
3. 当前四个迁移在 MySQL 上会生成什么 schema？
4. 为什么不能在不知道存储引擎、字符集、sql_mode 和事务能力时声称“已经迁移成功”？
5. `select_for_update`、`EXPLAIN`、测试库和连接配置在 MySQL 上有什么不同？
6. 哪些结论必须由本机 MySQL 版本和真实执行证明？

范围是 Django 的 MySQL backend、现有迁移和测试运行。**不在本讲**：

- 复制 SQLite 数据到 MySQL；
- 修改项目默认数据库；
- 生产 MySQL 高可用、主从复制、备份恢复；
- 所有 MySQL/MariaDB 版本兼容矩阵；
- 把 SQLite 的并发经验直接外推到 MySQL。

本讲动态实验要求本机 WSL MySQL 已启动；若 3306 从 Windows 不可达，只能静态阅读源码和配置，不能声称动态实验通过。本机验证状态与补测记录见第 11 节。

## 2. 架构位置：同一个 ORM，不同 backend

```text
Task.objects.filter(...)
  → QuerySet / Query
  → SQLCompiler
  → connection.ops.compiler(...)
  → django.db.backends.mysql.compiler / operations
  → MySQLdb API（mysqlclient，或 PyMySQL.install_as_MySQLdb()）
  → MySQL Server
  → cursor rows
  → converters / ModelIterable / Model.from_db
```

ORM 的业务 API 不变，但以下部分会变：

- 连接参数和驱动；
- 字段类型、表选项、字符集/排序规则；
- SQL 方言和 `EXPLAIN` 前缀；
- 事务和 DDL 能力；
- 锁语法和隔离级别；
- 测试数据库创建方式；
- 错误码到 Django 异常的映射。

因此，“能查到同样的 Task”不等于“SQLite 与 MySQL 的语义相同”。

## 3. 前置条件与配置

### 3.1 版本和驱动

当前 Django 5.2.19 的 MySQL backend：

- 要求 MySQLdb API 1.4.3 或更新；本机实测 PyMySQL 1.2.4 经 `install_as_MySQLdb()` 适配，mysqlclient 2.3.2 是可选的官方驱动；
- MySQL 最低版本为 **8.0.11**；
- MariaDB 最低版本为 **10.5**。

这些条件来自本机：

```text
django/db/backends/mysql/base.py      MySQLdb 版本检查（mysqlclient 或 PyMySQL shim）
django/db/backends/mysql/features.py  minimum_database_version
```

先记录真实版本，不要以“我安装了 MySQL”代替：

```sql
SELECT VERSION();
```

### 3.2 专用库和最小权限

按[实验前置](../labs/00-wsl-mysql-redis.md)创建：

```text
django_learning_lab
test_django_learning_lab
django_lab@...
```

不要让 Django 用 root；测试库需要独立授权。MySQL 的账号 Host 匹配、数据库字符集和测试库权限都可能让“能登录”与“能运行测试”成为不同问题。

### 3.3 `config/settings_mysql.py`

本课程新增的配置只覆盖 `DATABASES`：

```python
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("MYSQL_DATABASE", "django_learning_lab"),
        "USER": os.environ.get("MYSQL_USER", "django_lab"),
        "PASSWORD": os.environ.get("MYSQL_PASSWORD", ""),
        "HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "PORT": os.environ.get("MYSQL_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4"},
        "TEST": {
            "NAME": os.environ.get(
                "MYSQL_TEST_DATABASE",
                "test_django_learning_lab",
            ),
        },
    }
}
```

设计取舍：

- **默认 SQLite 不变**：主教程和 14 项测试不依赖 WSL；
- **密码只从环境变量读取**：不把密码写进 settings 或 Git；
- **测试库名显式**：避免误用开发库；
- **不设置 `CONN_MAX_AGE`**：先观察默认连接生命周期，再讨论持久连接；
- **不强行修改 sql_mode**：先读取服务器默认值，再判断是否需要严格模式；生产配置不能靠隐藏客户端行为。

Windows PowerShell 示例：

```powershell
$env:MYSQL_DATABASE = 'django_learning_lab'
$env:MYSQL_TEST_DATABASE = 'test_django_learning_lab'
$env:MYSQL_USER = 'django_lab'
$env:MYSQL_PASSWORD = 'your-local-password'
$env:MYSQL_HOST = '127.0.0.1'
$env:MYSQL_PORT = '3306'
```

## 4. 先检查，不先迁移

```powershell
python manage.py check --settings=config.settings_mysql
```

这一步可能不会执行完整业务查询，但会导入 settings、应用注册表和 backend。通过后，先观察连接和版本：

```powershell
python manage.py shell --settings=config.settings_mysql
```

```python
from django.db import connection

print(connection.vendor)
print(connection.display_name)
print(connection.mysql_version)
print(connection.mysql_is_mariadb)
print(connection.features.minimum_database_version)
print(connection.settings_dict["NAME"])
```

### 4.1 backend 的初始化观察

`django/db/backends/mysql/base.py` 的 `DatabaseWrapper` 在连接建立时会读取：

- `VERSION()`；
- `@@sql_mode`；
- `@@default_storage_engine`；
- `@@sql_auto_is_null`；
- `@@lower_case_table_names`；
- `CONVERT_TZ(...) IS NOT NULL`，用于判断时区表是否可用。

这些值不是装饰信息：

- `sql_mode` 影响严格校验、零日期和截断行为；
- `default_storage_engine` 决定事务能力；
- `lower_case_table_names` 影响表名大小写；
- 时区表影响某些时间转换。

调试时观察 `connection.mysql_server_data`，不要只打印“连接成功”。

### 4.2 错误码不是普通异常

`mysql/base.py` 的 `CursorWrapper` 会把部分 MySQL `OperationalError` 映射为 Django `IntegrityError`，例如：

- 1048：列不能为 NULL；
- 1690：BIGINT UNSIGNED 越界；
- 3819/4025：CHECK 约束失败。

因此捕获异常时要看 Django 异常层和底层 error code，不要假设所有数据库约束错误都长成同一种异常。

## 5. 迁移：在空库重建，不复制 SQLite 文件

### 5.1 正确顺序

```powershell
python manage.py check --settings=config.settings_mysql
python manage.py migrate --settings=config.settings_mysql --plan
python manage.py migrate --settings=config.settings_mysql
python manage.py showmigrations tasks --settings=config.settings_mysql
```

`migrate --plan` 先观察计划，再执行。MySQL 实验库是新库，不把 `db.sqlite3` 复制过去；迁移从 `tasks/migrations/0001` 到 `0004` 重建 schema。

### 5.2 四个迁移在 MySQL 上的观察点

| 迁移 | MySQL 层面要观察 |
| --- | --- |
| `0001_initial` | `BigAutoField` 变 `bigint AUTO_INCREMENT`，布尔列、字符集、表选项 |
| `0002_project` | 新表字符集/排序规则，外键和索引 |
| `0003_task_project` | `AddField` 生成列、外键、索引；注意 MySQL 不能像 SQLite 一样假定简单重建表 |
| `0004_task_owner` | `auth` 依赖、`owner_id` 类型、索引、可空外键 |

查看 SQL：

```powershell
python manage.py sqlmigrate tasks 0001_initial --settings=config.settings_mysql
python manage.py sqlmigrate tasks 0004_task_owner --settings=config.settings_mysql
```

不要用 SQLite 的 `sqlmigrate` 输出推断 MySQL；两者 backend 的 `DatabaseOperations`/`DatabaseSchemaEditor` 不同。

### 5.3 迁移原子性与 DDL

MySQL 的事务能力和 DDL 事务能力是不同问题：

- InnoDB 支持事务，但 InnoDB 下大多数 DDL 会隐式提交，不能像普通 DML 那样回滚（具体语句与 MySQL 版本有例外）；
- Django migration 的 `atomic` 标志不等于“所有 DDL 都可回滚”；
- 迁移中途失败后，不能假设数据库自动回到迁移前；
- 生产变更要备份、先演练、拆分高风险步骤，不能只依赖 `migrate`。

MySQL backend 的 `supports_transactions` 根据存储引擎判断；MyISAM 不是 InnoDB 的替代品。先确认：

```sql
SELECT @@default_storage_engine;
SHOW TABLE STATUS WHERE Name IN ('tasks_task', 'tasks_project');
```

## 6. MySQL 的实际 SQL 差异

### 6.1 布尔、自增和字符串

在 MySQL 中常见差异：

- `BooleanField` 通常不是独立布尔存储类型；
- `BigAutoField` 使用 `AUTO_INCREMENT`；
- 字符串列受字符集/排序规则影响；
- Django 为 `contains/startswith/endswith` 生成 `LIKE BINARY`（`mysql/base.py:163-174`），**恒大小写敏感**；`icontains/iexact/istartswith/iendswith` 才用普通 `LIKE`、受 collation 影响，不能直接沿用 SQLite 的行为；
- `TEXT` 字段和索引长度、前缀索引有额外规则。

用真实 SQL 观察：

```python
from django.db import connection
from django.test.utils import CaptureQueriesContext
from tasks.models import Task

with CaptureQueriesContext(connection) as ctx:
    list(Task.objects.filter(title__icontains="task").order_by("-id")[:2])

for query in ctx:
    print(query["sql"])
```

报告必须带数据库、版本、字符集和实际数据；只贴一条 SQL 不能说明 ORM 在所有 MySQL 上行为相同。

### 6.2 `EXPLAIN`

Django 的 `QuerySet.explain()` 委托 backend：

```python
print(Task.objects.filter(is_done=False).order_by("-id").explain())
```

MySQL backend 的 `explain_query_prefix()`：

- 有支持时默认使用 `TREE`；
- 支持 `analyze` 时可能生成 `EXPLAIN ANALYZE`；
- MariaDB 的 `ANALYZE` 形式与 MySQL 不同。

`EXPLAIN` 是观察入口，不是自动调优器。索引选择必须结合数据量、选择性和实际执行计划；开发库的几十行数据不能代表生产。

### 6.3 `select_for_update`

MySQL backend 的 features 表明支持 `select_for_update`、`nowait`，是否支持 `skip_locked` 取决于 MySQL/MariaDB 版本；不能把 SQLite 的行为当成 MySQL 行锁。

在**双连接、显式事务**的实验里观察：

```python
from django.db import connection, transaction
from tasks.models import Task

with transaction.atomic():
    task = Task.objects.select_for_update().get(pk=1)
    print(connection.vendor, task.pk)
    # 在另一个独立连接/线程尝试 UPDATE 同一行，观察等待、超时或 NOWAIT。
```

边界：

- 行锁只在支持它的数据库和事务上下文中才有意义；
- `select_for_update` 不是 Python 互斥锁；
- 事务外的锁语义、隔离级别和死锁重试需要单独设计；
- 不在开发库做破坏性竞争实验，只在一次性 MySQL 测试库做。

## 7. 测试：使用专用 MySQL 测试库

### 7.1 运行

```powershell
python manage.py test tasks accounts --settings=config.settings_mysql --verbosity 2
```

预期 Django 创建/使用 `test_django_learning_lab`，运行现有 14 项测试，然后销毁/保留该测试库（依 `--keepdb` 和 runner 配置）。

这不是默认 SQLite 测试的等价证明。要观察：

- 测试库是否成功创建；
- 迁移是否在测试库执行；
- 字符集/排序规则是否导致大小写或唯一性断言差异；
- `TestCase` 回滚是否正常；
- 失败时是否留下测试库。

`--keepdb` 可用于排查，但保留库会增加“上次残留数据”的风险；实验结束应明确清理或重建。

### 7.2 测试前的最小检查

```powershell
python manage.py check --settings=config.settings_mysql
python manage.py migrate --settings=config.settings_mysql --plan
python manage.py test tasks accounts --settings=config.settings_mysql
```

如果测试数据库创建失败，先检查：

1. `MYSQL_TEST_DATABASE` 是否与授权的数据库名一致；
2. 用户是否有创建/删除测试库的权限；
3. 测试库是否已存在且被其他连接占用；
4. MySQL 账号 Host 是否匹配；
5. 迁移日志是否指向其他数据库。

不要把失败简单归因于 Django ORM。

## 8. 事务、连接和并发边界

### 8.1 连接不是“全局一个”

Django 的 `connections` 是线程/异步上下文相关的连接处理器；`CONN_MAX_AGE`、`CONN_HEALTH_CHECKS`、`close_old_connections()` 共同影响连接复用和关闭。MySQL 连接数、`wait_timeout`、代理连接池和 WSL 转发延迟都要单独观察。

### 8.2 多步写入

当前前台 create/update/delete 没有显式业务事务；一次 `save()` 的提交语义不等于多个业务步骤原子。MySQL 上要显式设计：

```python
from django.db import transaction

with transaction.atomic():
    project = Project.objects.create(name="...")
    Task.objects.create(title="...", project=project)
```

并验证第二步失败时第一步是否回滚。注意：

- 事务不能自动包含外部 HTTP、文件或 Redis 操作；
- 通知/缓存失效应使用 `transaction.on_commit()`，而不是在事务中立即执行；
- 行锁冲突、死锁和重试需要目标数据库测试，不能只用 SQLite 模拟。

## 9. 失败模式速查

| 症状 | 优先检查 |
| --- | --- |
| `Can't connect to MySQL server` | 服务、端口、Host、WSL 转发、防火墙 |
| `Access denied` | 用户、Host 匹配、密码、授权库 |
| `Unknown database` | `MYSQL_DATABASE`、是否创建实验库 |
| 测试库创建失败 | `TEST["NAME"]`、CREATE/DROP 权限、大小写 |
| 迁移后表字符集不对 | 数据库/表/连接字符集，`utf8mb4` |
| 大小写查询行为不同 | collation、`lower_case_table_names`、实际 SQL |
| 时间字段异常 | `USE_TZ`、MySQL 时区表、连接时区 |
| 锁等待/死锁 | 事务边界、索引、隔离级别、锁顺序 |
| `EXPLAIN` 与预期不同 | 数据量、统计信息、索引、存储引擎 |

## 10. 生产边界

本讲只建立可重复的本地实验，不等于生产就绪。生产还需要：

- 独立的最小权限账号和密钥管理；
- 备份、恢复演练和迁移回滚方案；
- 连接池/代理与 `CONN_MAX_AGE` 的容量验证；
- MySQL 版本升级和安全补丁；
- 慢查询、锁等待、死锁和复制延迟监控；
- 目标数据库上的真实数据量 `EXPLAIN`；
- 不把 3306 暴露给不受信网络；
- 对字符集、排序规则和时区做部署前验证。

## 11. 本机验证状态

### 已确认（源码与静态）

- Django 5.2.19、PyMySQL 1.2.4（经 `install_as_MySQLdb` 适配；mysqlclient 2.3.2 可选）；
- MySQL backend 源码中的最低版本检查、错误码映射、server data 查询、features 和 `EXPLAIN` 入口；
- 项目现有迁移和模型结构；
- `config.settings_mysql` 的 `check --database default` 通过（本机以 PyMySQL 1.2.4 适配层连接 MySQL 8.0.45；未触发 `mysql.W002` 严格模式警告）。

### 已补测（2026-12-01；MySQL 8.0.45 / Ubuntu 24.04）

- [x] Windows → 3306 连接成功。`@@transaction_isolation` 为 **READ-COMMITTED**：MySQL 服务器默认 REPEATABLE-READ，是 Django 在 `django/db/backends/mysql/base.py:238` 把会话改掉的，观察锁行为前必须先确认这一点；
- [x] `migrate` 建出 12 张表；`migrate --plan` 与 `sqlmigrate` 的只读采集正常；
- [x] 四个迁移的实际 DDL：`bigint AUTO_INCREMENT`、`varchar(200)`、`bool → tinyint(1)`、FK 约束名带哈希后缀、`ENGINE=InnoDB`、`COLLATE=utf8mb4_unicode_ci`；
- [x] 14 项测试在 MySQL 测试库通过：`Ran 14 tests in 6.039s ... OK`；
- [x] 两个连接的 `select_for_update`：一方持锁时，另一方 `NOWAIT` 抛 `OperationalError (3572, ...)`，`SKIP LOCKED` 返回空集；ORM 的 `select_for_update(nowait=True)` 同样抛 3572，释放后正常返回 1 行；
- [x] `EXPLAIN` 返回 **TREE 格式**：`-> Filter: (tasks_task.is_done = 0)` / `-> Index scan on tasks_task using PRIMARY (reverse)`；
- [x] 环境值：`utf8mb4` / `utf8mb4_unicode_ci` / `time_zone=+08:00` / `lower_case_table_names=0` / `default_storage_engine=InnoDB` / 严格模式开启；
- [x] 测试库用 `--keepdb` 检查字符集后已 DROP；开发库 12 张表、0 条业务数据，无残留。
- [x] 2026-12-07 复测（PyMySQL 1.2.4 适配层）：`Ran 14 tests in 6.241s ... OK`；测试库 `utf8mb4_unicode_ci`、12 张表，检查后已 DROP。

### 环境坑（本机实测）

Windows 上 pip 安装的 mysqlclient 链接的是 MariaDB Connector/C（`MySQLdb._mysql.get_client_info()` 返回 `3.x`），连接使用 `caching_sha2_password` 的 MySQL 8 会在握手阶段失败，报 `(1045, <NULL>)`。此时**密码是对的**，先把账号改成 `mysql_native_password` 或换纯 Python 驱动，不要当成密码错误。本项目当前环境使用 PyMySQL 路线，上述问题仅在选择 mysqlclient 时适用；详见实验文档的排错段。

### 待验证

- [ ] MySQL 8 的原子 DDL 例外语句（`ALTER TABLE ... ADD COLUMN` 等）对迁移回滚边界的实际影响；
- [ ] 生产规模下的连接池与 `CONN_MAX_AGE` 组合。

## 12. 自测与独立任务

1. 为什么“能连接 MySQL”不能证明 migration 可安全执行？
2. MySQL backend 的 `mysql_server_data` 读取哪些服务器变量？各影响什么？
3. 为什么不能把 SQLite 的 `sqlmigrate` 输出照搬到 MySQL？
4. MySQL 的 DDL 事务边界与普通 DML 有什么不同？
5. 为什么测试库名和用户 Host 匹配会影响 `manage.py test`？
6. `select_for_update` 为什么不是 Python 锁？
7. 你会在生产前补哪些证据，才敢说 MySQL 迁移可回滚/可恢复？

独立任务：在专用 MySQL 测试库中运行现有 14 项测试，记录字符集、排序规则、版本和测试库名；对 `Task.objects.filter(is_done=False).order_by("-id")` 捕获 SQL 并执行 `EXPLAIN`。不使用开发 SQLite 库，不复制 `db.sqlite3`，不把密码写入任何文件。

## 下一讲

[第 23 讲：Redis 缓存与 Session](23-redis-cache-sessions.md)。在 MySQL 之外引入第二个外部服务，重点区分缓存失效、Session 持久性、Redis 故障和数据库事务边界。
