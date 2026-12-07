# 第 23 讲：Redis 缓存、失效策略与 Session

> 前置：[WSL MySQL/Redis 实验准备](../labs/00-wsl-mysql-redis.md)  
> 环境基准：Python 3.12.16、Django 5.2.19、django-redis 7.0.0、redis-py 7.0.1；WSL Redis Server 7.0.15。  
> 本讲是可选实验课。默认项目仍是 SQLite + 数据库 Session；只有显式使用 `--settings=config.settings_redis` 才启用 Redis。

## 1. 目标与边界

本讲回答：

1. Django 的 cache API 与 Redis 是什么关系？`django-redis` 是框架核心还是第三方 backend？
2. `cache.set/get/add/get_or_set` 的语义和 Redis 的连接、序列化、TTL 有什么联系？
3. 缓存与数据库如何保持一致？为什么 `on_commit` 不能消除所有竞态？
4. Redis 如何承载 Django Session？缓存丢失时会发生什么？
5. 如何隔离缓存、Session 和测试数据，避免一条 `FLUSHDB` 清掉共享数据？
6. Redis 故障时应该抛错、降级，还是让用户登出？

范围是 Django cache/Session 主线与 django-redis 的本地实验。**不在本讲**：

- Redis Cluster、Sentinel、主从复制和高可用；
- Celery、消息队列、分布式任务；
- 生产 Redis 的容量规划和全量运维；
- 把 Redis 当数据库或唯一真实数据源；
- 用 Redis 锁替代数据库约束/事务。

本讲动态实验要求本机 WSL Redis 已启动并能返回 `PONG`；若 6379 从 Windows 不可达，只能静态阅读源码和配置，不能声称缓存实验通过。本机验证状态与补测记录见第 11 节。

## 2. 先分清三个对象

```text
Django cache API       django.core.cache.cache / caches
    │
    ├─ 默认 backend     locmem、数据库、文件等
    └─ 第三方 backend   django_redis.cache.RedisCache
                              │
                              └─ redis-py 客户端 → Redis Server

Django Session          SessionStore（可配置 database/cache/cached_db 等）
    │
    └─ cache session → CACHES[SESSION_CACHE_ALIAS]
```

三个重要结论：

- Redis 不是 Django 内置数据库；
- `django-redis` 是 Django cache backend 的第三方实现，不是 Django core；
- “用 Redis 做 Session”是 Django 的 `SESSION_ENGINE` 指向 cache backend，不是把用户对象直接塞进 Redis 就结束。

当前安装的 `django-redis 7.0.0` 没有可导入的 `django_redis.session` 模块；本课程使用 Django 标准：

```python
SESSION_ENGINE = "django.contrib.sessions.backends.cache"
SESSION_CACHE_ALIAS = "sessions"
```

不要照抄已经不存在的 `django_redis.session` 导入路径。

## 3. WSL 与配置

### 3.1 服务就绪

在 WSL：

```bash
redis-cli ping
# PONG
redis-cli -n 1 DBSIZE
redis-cli -n 2 DBSIZE
```

在 Windows：

```powershell
Test-NetConnection 127.0.0.1 -Port 6379
```

若 Windows 不通，先查 WSL 网络模式、转发和 Redis `bind`/`protected-mode`；不要把 Redis 直接暴露到公网。默认本实验不设置密码，仅限本机转发；生产必须认证/TLS/网络隔离。

### 3.2 DB 与 Key 前缀

| 用途 | DB | 前缀 |
| --- | ---: | --- |
| 普通缓存 | 1 | `django-learning:cache` |
| Session | 2 | `django-learning:sessions` |
| 测试缓存 | 14 | `django-learning:test:cache` |
| 测试 Session | 15 | `django-learning:test:sessions` |

为什么分成两套 DB：Session 的清理和缓存实验不应互相影响；测试 DB 与开发 DB 也不能共用。Redis DB 编号不是安全边界，最终仍需独立实例/权限/密码来隔离不受信租户。

### 3.3 `config/settings_redis.py`

核心配置：

```python
import os

_redis_ignore_exceptions = (
    os.environ.get("REDIS_IGNORE_EXCEPTIONS", "0") == "1"
)

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.environ.get(
            "REDIS_CACHE_URL", "redis://127.0.0.1:6379/0"
        ),
        "KEY_PREFIX": "django-learning:cache",
        "TIMEOUT": 300,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SOCKET_CONNECT_TIMEOUT": 1,
            "SOCKET_TIMEOUT": 1,
            "IGNORE_EXCEPTIONS": _redis_ignore_exceptions,
        },
    },
    "sessions": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.environ.get(
            "REDIS_SESSION_URL", "redis://127.0.0.1:6379/0"
        ),
        "KEY_PREFIX": "django-learning:sessions",
        "TIMEOUT": 60 * 60 * 24 * 14,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SOCKET_CONNECT_TIMEOUT": 1,
            "SOCKET_TIMEOUT": 1,
            "IGNORE_EXCEPTIONS": _redis_ignore_exceptions,
        },
    },
}

SESSION_ENGINE = "django.contrib.sessions.backends.cache"
SESSION_CACHE_ALIAS = "sessions"
```

配置取舍：

- **默认 `IGNORE_EXCEPTIONS=False`**：实验时让 Redis 故障暴露出来，不静默返回“缓存未命中”；
- **短 socket 超时**：本机实验快速失败，避免请求长时间挂起；
- **cache/session 分前缀（同一 DB 0）**：清理边界靠前缀而不是 DB 编号，Redis Cluster 与托管实例同样可用；
- **密码不写死**：生产由环境/密钥管理提供；
- **不把 Redis 作为默认 settings**：默认 14 项测试不依赖外部服务。

`config/settings_redis_test.py` 把测试缓存和 Session 换成 `django-learning:test:` 前缀（仍在 DB 0）。清理只按前缀精确删除，不要 `FLUSHDB`：

```bash
redis-cli --scan --pattern 'django-learning:test:*'
redis-cli --scan --pattern 'django-learning:test:*' | xargs -r redis-cli DEL
```

执行前先看一眼 `--scan` 列出的 key，确认都是本课程测试数据；永远不要 `FLUSHALL`，也不要在共享实例上 `FLUSHDB`。

## 4. Django cache API 的源码边界

### 4.1 `caches` 与 `cache`

`django.core.cache` 维护别名到 backend 的映射；`cache` 是默认别名的代理。读取配置时 backend 初始化，但 Redis 连接通常是惰性的：

```text
settings.CACHES
  → CacheHandler
  → RedisCache(server, params)
  → DefaultClient
  → ConnectionFactory / ConnectionPool
  → redis-py client
```

因此“实例化 RedisCache”不等于“已经连上 Redis”。第一次实际调用 `get/set` 才会触发连接。

### 4.2 公共 BaseCache 语义

`django/core/cache/backends/base.py` 定义：

- `DEFAULT_TIMEOUT` 与 `timeout=0` 的特殊语义；
- `make_key(key, version)`：`KEY_PREFIX` + version + key；
- `add()`：仅当键不存在时写入；
- `get_or_set()`：先 get，未命中再 add，随后再 get，以缓解并发写入竞态；
- `incr()/decr()`：键不存在时抛 `ValueError`；
- `delete_many()`、`clear()`：清空范围和后端有关。

`timeout=None` 通常表示永久，`timeout=0` 是“立即过期”的特殊路径；不同 backend 的实现要按源码确认，不要只凭直觉。

### 4.3 `django-redis` 的实现

`django_redis.cache.RedisCache` 把操作委托给 `DefaultClient`：

- 默认序列化器是 `PickleSerializer`；
- 默认压缩器是 `IdentityCompressor`；
- `DefaultClient` 维护连接池和客户端索引；
- `RedisCache` 可以用 `IGNORE_EXCEPTIONS` 抑制连接异常，并可选记录日志；
- `lock()` 是 django-redis 提供的能力，但锁的正确性依赖 Redis 命令、超时和业务重试；
- `delete_pattern()`/`clear()` 是后端扩展，**不是**跨 Redis 实例的通用事务。

`IGNORE_EXCEPTIONS=True` 的价值与代价：

- 价值：缓存故障时不把整页请求打挂；
- 代价：故障可能伪装成“缓存未命中”，产生更多数据库流量，且难以发现。

Session 使用同一个 backend 时，静默降级可能导致用户登录态丢失。是否启用必须按业务决定，并监控日志。

## 5. 缓存实验

在 Redis 可用的前提下：

```powershell
python manage.py shell --settings=config.settings_redis
```

```python
from django.core.cache import cache, caches

key = "lab:project:1"
cache.set(key, {"count": 1}, timeout=60)
print(cache.get(key))
print(cache.ttl(key))
print(cache.add(key, {"count": 2}, timeout=60))  # 已有键，通常 False
print(cache.get_or_set("lab:new-key", lambda: {"count": 3}, timeout=60))
```

观察：

1. `cache.get` 未命中返回 `None`，不是抛 `KeyError`；
2. `add` 不覆盖已有键；
3. `get_or_set` 仍可能在并发下执行两次默认值函数，它不是一个全局互斥锁；
4. `ttl` 是 Redis 扩展语义，跨 backend 不一定存在；
5. `cache.clear()` 只应用于专用 DB/测试环境，生产不要用整个 Redis DB 的 clear 代替精确失效。

### 5.1 cache-aside 示例

```python
from django.core.cache import cache

def project_task_count(project_id):
    key = f"lab:project:{project_id}:task-count"
    value = cache.get(key)
    if value is None:
        from tasks.models import Task
        value = Task.objects.filter(project_id=project_id).count()
        cache.set(key, value, timeout=60)
    return value
```

关键不是这段代码本身，而是：

- 谁拥有数据；
- 缓存 key 包含哪些维度；
- 数据库更新后谁失效；
- 失效失败时能容忍多久的旧值；
- 高并发未命中是否会打穿数据库。

### 5.2 缓存失效和事务

常见错误：

```python
# 反例：数据库还未提交就删缓存，另一个请求可能回填旧值
with transaction.atomic():
    task.save()
    cache.delete(f"task:{task.pk}")
```

更稳健的方向：

```python
from django.db import transaction

with transaction.atomic():
    task.save()
    transaction.on_commit(lambda: cache.delete(f"task:{task.pk}"))
```

但 `on_commit` 只保证回调在提交后执行，不能消除：

- 删除前已经发生的并发送读；
- 事务提交与缓存删除之间的窗口；
- 删除后其他请求回填旧数据；
- 缓存和数据库不在同一事务中；
- Redis 故障导致失效丢失。

生产常用缓解手段包括短 TTL、版本号、延迟双删、写后读校验、事件驱动失效和监控。它们都不是“绝对一致”的魔法。

### 5.3 缓存穿透、击穿、雪崩

- **穿透**：查询不存在的数据，缓存永远不命中；可考虑短 TTL 的负缓存，但不要无限缓存。
- **击穿**：热点 key 过期瞬间大量请求同时回源；可考虑互斥回源、逻辑过期、预热。
- **雪崩**：大量 key 同时过期或 Redis 整体故障；TTL 加随机抖动、分级缓存、限流和降级。
- **私有数据泄露**：用户/租户维度的数据必须进入 key 或使用独立缓存，不能只按 URL。
- **序列化安全**：默认 Pickle 适合可信进程间数据，不适合不可信输入；不要缓存任意用户可控的 pickle 对象。

### 5.4 `cache_page` 与整页缓存边界

Django 的 `cache_page` 装饰器和 `CacheMiddleware` 缓存**整个响应**，不是单个 ORM 查询。使用前必须确认：

- 页面是否只包含公共数据，或缓存 key 是否包含用户/租户；
- 是否受 Cookie、Session、CSRF、消息和权限影响；
- 是否设置正确的 `Vary` 头；
- 未登录/已登录页面是否会互相串用；
- 失效策略是否覆盖写入路径；
- 缓存故障时是否可降级。

当前项目的任务列表、详情和表单涉及用户权限/CSRF，不能直接加一个无区分的 `@cache_page` 就宣称优化。正确做法是先从公共只读端点或明确按用户隔离的缓存开始，再测量命中率和权限隔离。

## 6. Redis Session

### 6.1 调用链

```text
请求 Cookie sessionid
  → SessionMiddleware.process_request
  → SessionStore(session_key)（cache backend）
  → caches["sessions"]
  → RedisCache / django-redis
  → session data

登录后
  → SessionStore.save()
  → cache.add（must_create）或 cache.set
  → Redis KEY_PREFIX django-learning:sessions（DB 0）
  → SessionMiddleware.process_response 写 Set-Cookie
```

`django.contrib.sessions.backends.cache.SessionStore`：

- `load()` 从 `caches[SESSION_CACHE_ALIAS]` 读取；读取异常会被吞掉并当作空 session；
- `create()` 用 `add(must_create=True)` 生成新键；
- `save()` 已有 session 用 `set`，新 session 用 `add`；若已有 key 但缓存记录已被淘汰，可能抛 `UpdateError`，SessionMiddleware 会将其转成 `SessionInterrupted`；
- `delete()` 删除缓存键。

这意味着：

- Redis 清空/淘汰可能导致所有用户登出；
- Redis 故障时 `load()` 可能表现为匿名用户，而非统一 500；
- 写入失败可能与读取失败表现不同，必须分别测试；
- cache-only session 不具备数据库 session 的持久性。

### 6.2 登录与 Session 实验

启动 Redis 后：

```powershell
python manage.py test tasks accounts --settings=config.settings_redis_test --verbosity 2
```

现有测试会使用测试库登录、写 Session，因此会覆盖 Redis Session 路径。测试后只按前缀清理：

```bash
redis-cli --scan --pattern 'django-learning:test:*' | xargs -r redis-cli DEL
redis-cli --scan --pattern 'django-learning:test:*'   # 复查应为空
```

若要手工观察，使用测试 Client 而不是开发库：

```python
from django.test import Client
client = Client()
# 在 TestCase 中创建用户并登录，然后检查 response 与 session 存储。
```

不要在 shell 中直接把真实用户密码写入 Redis 或日志；不要打印 session cookie、CSRF secret 和密码。

### 6.3 cache-only Session 的可用性取舍

| 方案 | 优点 | 风险 |
| --- | --- | --- |
| 数据库 Session | 持久、可查询、默认可靠 | 每个请求可能查询数据库 |
| cache-only Session | 快、适合短会话 | Redis 清空/淘汰即登出；不持久 |
| cached-db Session | 双写：读缓存未命中回落数据库，写先落库再回写缓存 |
| signed-cookie Session | 不依赖服务端存储 | 大小限制、密钥/轮换、不能轻易撤销 |

如果登录态必须跨 Redis 重启保持，cache-only 不是合适选择。不要因为“Redis 很快”就牺牲会话持久性。

## 7. 故障与安全

### 7.1 Redis 停机

在实验环境停止 Redis（由你决定，不在主项目自动执行），观察：

- `IGNORE_EXCEPTIONS=False`：`cache.get/set` 抛底层 redis-py 异常（`ConnectionError`/`TimeoutError`）；`ConnectionInterrupted` 只是 django-redis 内部包装，不由调用者捕获；
- `IGNORE_EXCEPTIONS=True`：读可能变成默认值，写可能静默丢弃；
- Session 读取异常会被 cache session backend 吞掉，表现为匿名；
- Session 写入可能失败，取决于调用路径；
- 页面可能继续返回 200，但登录态、缓存命中和性能已改变。

不要把“页面没报错”当作“Redis 正常”。

### 7.2 安全边界

- Redis 默认本地 `protected-mode`/绑定地址必须确认；不要暴露 6379；
- 生产使用密码、ACL、TLS 或网络隔离，至少不能是公网裸端口；
- 缓存可能保存用户数据，必须考虑隐私、日志脱敏和租户隔离；
- 默认 Pickle 序列化不适合处理不可信数据；
- 缓存 key 不可预测不等于访问控制；
- Redis 锁不能替代数据库唯一约束和事务；
- 不要把 `FLUSHALL`、无条件 `cache.clear()` 写进运维脚本。

## 8. 测试隔离与清理

### 8.1 测试配置

`config/settings_redis_test.py`：

- 缓存与 Session 都在 DB 0，靠前缀区分：`django-learning:test:cache` / `django-learning:test:sessions`；
- key 前缀是唯一隔离边界，因此清理必须按前缀；
- 不依赖 `databases >= 16`（Redis Cluster 只有 DB 0）；
- 不改变默认 settings。

运行：

```powershell
python manage.py check --settings=config.settings_redis_test
python manage.py test tasks accounts --settings=config.settings_redis_test
```

测试完成后：

```bash
redis-cli --scan --pattern 'django-learning:test:*'
```

确认列出的都是本课程测试数据后再删除：

```bash
redis-cli --scan --pattern 'django-learning:test:*' | xargs -r redis-cli DEL
```

如果测试并行执行，多个 worker 共享同一个 DB 0，必须靠前缀串行或唯一化清理；`--parallel` 与缓存清理的组合要单独验证。

### 8.2 不清空开发缓存

开发缓存（`django-learning:cache`）和 Session（`django-learning:sessions`）都不应使用 `FLUSHDB` 清理。按前缀精确删除实验 key，或为实验使用独立 Redis 实例。Session 清了会让用户登出；缓存清了通常只是性能下降，但两者不能混着处理。

## 9. 失败模式速查

| 症状 | 可能原因 |
| --- | --- |
| `redis.exceptions.ConnectionError` / `TimeoutError` | Redis 未启动、端口/URL/网络错误；django-redis 内部包装为 `ConnectionInterrupted` |
| 缓存永远 miss | key 前缀/DB/序列化/错误被忽略 |
| 登录后立刻匿名 | Session DB/别名不一致、Redis 清空、超时 |
| 多人之间会话串扰 | 共享 Redis DB/前缀，或错误 key 隔离 |
| 页面返回旧数据 | 失效未执行、`on_commit` 未触发、TTL 过长 |
| 缓存命中率低 | key 粒度、TTL、版本、实例隔离 |
| 测试污染开发缓存 | 未使用 `settings_redis_test` 或清理了错误 DB |

## 10. 生产边界

### 10.1 生产边界清单

Redis 进入生产前还需要：

- 独立实例/DB、认证、ACL、TLS、网络访问控制；
- 连接池、超时、重连、熔断和容量监控；
- 命中率、延迟、内存、淘汰、错误率和 Session 登录失败监控；
- 缓存失效事件的可观测性；
- Redis 故障的降级和恢复演练；
- 敏感数据/租户隔离；
- 不把缓存一致性建立在“通常很快”上。

本讲的 `django-redis` 是第三方组件；升级时要同时检查 Django、redis-py、序列化器和连接池兼容性。

### 10.2 同时使用 MySQL 与 Redis（可选）

两个实验配置是独立的：`settings_mysql` 只改数据库，`settings_redis` 只改 cache/Session。若要把两者组合，在单独的实验模块中显式继承 MySQL 配置，再加入 Redis 配置，例如：

```python
# config/settings_mysql_redis_lab.py（仅在需要组合实验时创建）
from .settings_mysql import *  # noqa: F401,F403
from .settings_redis import (  # 只取 cache/session 相关配置
    CACHES,
    SESSION_CACHE_ALIAS,
    SESSION_ENGINE,
)
```

注意：从 `settings_redis` 只导入配置名，不导入它的 `DATABASES`，否则 SQLite 会覆盖 MySQL。组合配置必须单独测试：

- MySQL 是业务数据源，Redis 是缓存/会话层；
- Redis 丢失不影响数据库记录，但可能让用户登出或让缓存 miss；
- 多步数据库写入仍由 MySQL 事务保证，Redis 失效回调用 `on_commit` 且允许失败；
- 不要让 Redis 成为唯一数据源，也不要把 MySQL 事务和 Redis 写入当成一个分布式事务。

本课程没有默认创建这个组合模块，避免两个外部服务同时阻塞基础实验；组合配置应由你在确认两个独立实验都通过后再加。

## 11. 本机验证状态

### 已确认

- Python 3.12.16、Django 5.2.19、django-redis 7.0.0、redis-py 7.0.1；
- `RedisCache`/`DefaultClient` 和 Django `BaseCache`、cache session backend 的真实源码路径；
- 当前安装没有 `django_redis.session` 模块；
- 默认项目仍是 SQLite + 数据库 Session。

### 已补测（2026-12-01；WSL Redis 7.0.15 / redis-py 7.0.1 / django-redis 7.0.0）

- [x] Windows → 6379 连通，`PING` 返回 `PONG`；
- [x] cache `set/get/add/get_or_set/TTL/incr/get_many/set_many`：`add` 对已存在 key 返回 False、新 key 返回 True，`ttl=30`，`incr` 递增正确；
- [x] 1 秒 TTL 到期后 `get()` 返回 `None`；
- [x] Session：`create()` 得到 32 位 key，下一请求用 `session_key` 恢复出 `uid`，`delete()` 后为 `None`；
- [x] `IGNORE_EXCEPTIONS=True` 时连接失败返回 `None`；`False` 时抛 `TimeoutError`；
- [x] 前缀隔离下按 `SCAN MATCH` 精确清理，DB 0 恢复原始 key 数；
- [x] 在 `settings_redis_test` 下运行 14 项测试：`Ran 14 tests in 5.922s ... OK`。测试会写入 6 个 `django-learning:test:sessions:*` 键，跑完必须按前缀清理（本机已实测 9 → 15 → 9）。

### 待验证

- [ ] `on_commit` 与缓存失效的时序；
- [ ] `--parallel` 与缓存清理的组合。

## 12. 自测与独立任务

1. Django cache 与 Redis 是什么关系？`django-redis` 替换了哪一层？
2. `add()` 与 `set()` 对并发初始化的语义差异是什么？
3. `get_or_set()` 为什么不是锁？
4. 为什么 `transaction.on_commit()` 仍不能保证强一致？
5. cache-only Session 在 Redis 清空/淘汰时会发生什么？
6. 为什么本课程用前缀而不是 DB 编号做隔离？共享实例上为什么不能 `FLUSHDB`？
7. `IGNORE_EXCEPTIONS=True` 在缓存和 Session 上分别有什么风险？

独立任务：在测试前缀（`django-learning:test:*`）下实现一个项目任务数缓存，记录命中与未命中；修改任务后在 `on_commit` 删除缓存，构造并发读窗口并说明仍可能读到旧值的条件。不要用 `FLUSHDB` 清理共享实例。

## 下一讲

[第 24 讲：ASGI 与异步视图——协议、线程桥接与能力边界](24-asgi-async.md) 是可选的 ASGI 专题；若只走主线，可回到[第 00 讲架构图](00-architecture-map.md)选择下一步。课程主线仍以 SQLite 为可重复基线；MySQL/Redis 是可选扩展，不把外部服务实验混入默认测试。
