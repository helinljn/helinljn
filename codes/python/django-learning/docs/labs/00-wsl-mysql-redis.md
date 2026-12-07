# 实验前置：WSL 中的 MySQL 与 Redis

> 适用课程：[第 22 讲 MySQL](../lessons/22-mysql-backend.md)、[第 23 讲 Redis](../lessons/23-redis-cache-sessions.md)。
> 本机基准：Python 3.12.16、Django 5.2.19、PyMySQL 1.2.4（经 `install_as_MySQLdb` 适配；mysqlclient 2.3.2 为可选替代）、django-redis 7.0.0、redis-py 7.0.1；WSL MySQL 8.0.45、Redis Server 7.0.15。
> 快照 2026-12-07：本机 WSL 的 MySQL 与 Redis 已启动，3306/6379 从 Windows 可达；动态实验记录见第 8 节与第 22/23 讲验证章。服务状态会变化，以当次复测为准。

## 1. 为什么单列一个前置文档

MySQL 和 Redis 都是**可选外部服务**，不属于 Django 项目默认的 SQLite 主链。它们共享以下环境问题：

- WSL 服务是否启动；
- Windows 与 WSL 的 localhost 转发；
- MySQL 用户、数据库和测试库权限；
- Redis DB 编号、前缀和清理边界；
- 密码与端口不能写进仓库。

把这些问题集中在实验前置，避免在源码章节里反复粘贴环境命令。

### 依赖安装

默认项目只依赖 Django；MySQL/Redis 实验的第三方包不进入默认环境。确认当前解释器后按需安装：

```bash
# 当前环境使用 PyMySQL 作为 MySQLdb 适配层
python -m pip install "PyMySQL==1.2.4" django-redis==7.0.0 redis==7.0.1
# 可选：mysqlclient==2.3.2（Windows 上可能需要本机 MySQL 客户端库和编译工具）
```

当前项目的 `config/settings_mysql.py` 已内置 PyMySQL 适配，因此优先安装 PyMySQL；如果选择 mysqlclient，Windows 上可能需要本机 MySQL 客户端库和编译工具，安装失败时先修复构建环境，不要把连接失败误判为 Django 配置问题。安装后用 `python -c "import pymysql, django_redis, redis; print('labs deps ok')"` 验证。

## 2. 启动服务

在 WSL 终端执行（服务名可能因发行版不同）：

```bash
# 使用 systemd 的发行版
sudo systemctl start mysql
sudo systemctl start redis-server

# 没有 systemd 时，可能是：
sudo service mysql start
sudo service redis-server start
```

检查：

```bash
systemctl is-active mysql
systemctl is-active redis-server
ss -ltnp | grep -E ':(3306|6379)'
```

注意：

- 本课程不替你启动服务，也不修改 WSL 的 `bind-address` 或 Redis 配置；
- 服务名可能是 `mariadb`、`redis`，以实际发行版为准；
- MySQL 绑定 `127.0.0.1` 时，Windows 的 localhost 转发通常仍可访问；若不可达，先检查 WSL 网络模式和 Windows 防火墙，不要直接把数据库暴露到公网。

## 3. 从 Windows 验证端口

在 Windows PowerShell：

```powershell
Test-NetConnection 127.0.0.1 -Port 3306
Test-NetConnection 127.0.0.1 -Port 6379
```

或使用 Python：

```powershell
python -c "import socket; s=socket.create_connection(('127.0.0.1', 3306), 2); print('mysql open'); s.close()"
python -c "import socket; s=socket.create_connection(('127.0.0.1', 6379), 2); print('redis open'); s.close()"
```

**端口通、但 Python 连 MySQL 报 `(1045, <NULL>)` 而 `mysql` 命令行能连上（mysqlclient/MySQLdb 路线）**：服务端认证插件是 `caching_sha2_password`（MySQL 8 默认），而 Windows 上 pip 安装的 mysqlclient 常链接 MariaDB Connector/C——用 `MySQLdb._mysql.get_client_info()` 查看，返回 `3.x` 就是这个组合，握手阶段会失败且报错信息为空。两种处理：

```sql
-- 教学环境权宜；MySQL 8.4+ 默认禁用该插件
ALTER USER 'django_lab'@'127.0.0.1' IDENTIFIED WITH mysql_native_password BY '<你的密码>';
FLUSH PRIVILEGES;
```

本项目当前采用纯 Python 路线：PyMySQL 1.2.4 + cryptography 51.0.0，适配代码在 `config/settings_mysql.py`，导入设置时会执行 `pymysql.install_as_MySQLdb()`。先记录实际驱动再判断，不要误当成密码错误。

预期两项都成功后再进行对应章节实验。**端口关闭时应停止动态实验**，不要把连接失败写成“代码有问题”。

Redis 可用：

```bash
redis-cli ping
# PONG
```

MySQL 可用：

```bash
mysqladmin ping -h 127.0.0.1 -u django_lab -p
```

## 4. MySQL 专用数据库和最小权限

以 MySQL 管理员账号登录后执行，密码使用你自己的值，不要复制示例密码：

```sql
-- MySQL 8.0.11+ 可用 utf8mb4_0900_ai_ci；
-- MariaDB 10.5 不识别 0900 collation，改用 utf8mb4_unicode_ci。
CREATE DATABASE django_learning_lab
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE test_django_learning_lab
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE USER 'django_lab'@'127.0.0.1' IDENTIFIED BY 'django_lab';
GRANT ALL PRIVILEGES ON django_learning_lab.* TO 'django_lab'@'127.0.0.1';
GRANT ALL PRIVILEGES ON test_django_learning_lab.* TO 'django_lab'@'127.0.0.1';
FLUSH PRIVILEGES;
```

边界：

- **不要让 Django 使用 root**；
- 只授予实验库和测试库，不使用 `*.*`；
- `test_django_learning_lab` 是 Django 测试运行器使用的专用库，测试 runner 会创建/清理它；
- 如果 Django 的测试库名与这里不同，以 `MYSQL_TEST_DATABASE` 为准；
- MySQL 账号的 Host 可能是 `localhost`、`127.0.0.1` 或 WSL 转发地址，出现 `Access denied` 时用 `SELECT USER(), CURRENT_USER();` 查实际匹配，不要盲目授 `%`；
- MySQL 8.0.11+ 或 MariaDB 10.5+；先记录版本，不能把 SQLite 的行为直接外推。

查看版本：

```sql
SELECT VERSION(), @@sql_mode, @@default_storage_engine,
       @@lower_case_table_names;
```

## 5. Redis 专用 DB 与清理边界

默认使用：

| 用途 | Redis DB | Key 前缀 |
| --- | ---: | --- |
| 普通缓存 | 0 | `django-learning:cache` |
| 缓存 Session | 0 | `django-learning:sessions` |
| 测试缓存 | 0 | `django-learning:test:cache` |
| 测试 Session | 0 | `django-learning:test:sessions` |

**为什么不用编号 DB**：Redis Cluster 只有 DB 0；很多托管服务与部分发行版默认 `databases 1`，此时 `SELECT 1` 直接报 `DB index is out of range`。编号隔离只在"你能改 `redis.conf` 且确认 `databases >= 16`"时可用，本实验统一改用 DB 0 + key 前缀。

查看而不清理：

```bash
redis-cli CONFIG GET databases
redis-cli DBSIZE
redis-cli --scan --pattern 'django-learning:*'
redis-cli --scan --pattern 'django-learning:test:*'
```

**只允许按前缀精确清理：**

```bash
# 先看清楚会删掉什么
redis-cli --scan --pattern 'django-learning:test:*'
# 确认都是本课程测试数据后再删
redis-cli --scan --pattern 'django-learning:test:*' | xargs -r redis-cli DEL
```

不要执行 `redis-cli FLUSHALL` 或 `FLUSHDB`，也不要在共享 Redis 上使用 `cache.clear()` 作为清理手段——`django-redis` 的 `clear()` 清的是**整个 DB**，在单 DB 实例上等于清掉所有业务缓存。

## 6. 环境变量

不要把密码写进 `settings_*.py`、教程或 Git。每个实验会话显式设置：

```powershell
$env:MYSQL_DATABASE = 'django_learning_lab'
$env:MYSQL_TEST_DATABASE = 'test_django_learning_lab'
$env:MYSQL_USER = 'django_lab'
$env:MYSQL_PASSWORD = 'your-local-password'
$env:MYSQL_HOST = '127.0.0.1'
$env:MYSQL_PORT = '3306'

$env:REDIS_CACHE_URL = 'redis://127.0.0.1:6379/0'
$env:REDIS_SESSION_URL = 'redis://127.0.0.1:6379/0'
```

Bash/WSL 中对应使用 `export NAME=value`。密码、Redis URL 中的认证信息都不应出现在截图、日志或提交中。

## 7. 实验隔离原则

1. 默认 `python manage.py test` 继续使用 SQLite，不依赖外部服务。
2. MySQL 实验使用 `--settings=config.settings_mysql`，测试库由 `TEST["NAME"]` 隔离。
3. Redis 普通实验使用 `--settings=config.settings_redis`，DB 0 + `django-learning:*` 前缀。
4. Redis 测试使用 `--settings=config.settings_redis_test`，DB 0 + `django-learning:test:*` 前缀。
5. 不把 SQLite 的 `db.sqlite3` 复制为 MySQL 数据库；使用迁移建立 schema。
6. 不在开发库执行 MySQL 测试或 Redis 清库实验。

## 8. 就绪检查与记录

在进入第 22/23 讲前，记录：

```text
WSL 发行版：
服务是否启动：
Windows -> 3306：
Windows -> 6379：
MySQL 版本：
Redis 版本：
MySQL 实验库/测试库：
Redis DB 编号：
```

任何一项不满足时，课程只能阅读源码和配置文件，不能声称动态实验已完成。服务启动后再补记录。
