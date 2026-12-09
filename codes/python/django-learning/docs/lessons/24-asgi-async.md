# 第 24 讲：ASGI 与异步视图——协议、线程桥接与能力边界

> 上一讲（课程顺序）：[第 23 讲：Redis 缓存与 Session](23-redis-cache-sessions.md)。本讲是可选专题，实际前置是下一条，不要求先读 MySQL/Redis。
> 前置：[第 03 讲请求生命周期](03-request-lifecycle.md)、[第 04 讲中间件](04-middleware-request-response.md)、[第 21 讲生产边界](21-capstone-production-boundaries.md)。
> 环境基准：Python 3.12.16、Django 5.2.19、asgiref 3.13.0。本机未安装 uvicorn/daphne/Channels。
> 本讲是可选专题课，不改变默认项目配置：项目继续以 SQLite + WSGI 为可重复基线；实验全部在进程内用 mock `scope/receive/send` 完成，不监听端口、不引入新依赖。

## 1. 目标与边界

本讲回答：

1. ASGI 与 WSGI 的边界在哪里？`scope/receive/send` 与 `environ/start_response` 分别表达什么？
2. `ASGIHandler` 怎样把一次 HTTP 请求变成 `HttpRequest`、走中间件、再写回消息？
3. 同步视图和异步视图在 ASGI 下分别怎样执行？`adapt_method_mode()` 做了什么？
4. ORM 的 `a*` 方法到底异步了什么？为什么它们不能带来数据库级并发？
5. 什么时候异步真有收益，什么时候只是把复杂度搬了个地方？

**不在本讲**：

- WebSocket、Channels、ASGI 服务器（uvicorn/daphne/hypercorn）的配置与调优；
- 用 asyncio 重写现有同步视图的迁移方案；
- 数据库驱动层的真正异步 I/O（Django 5.2 没有）；
- 压力测试与线上部署指标。

异步是优化手段，不是默认答案。本讲的价值在于让你**读懂** Django 的异步链和同步链之间的关系；是否使用异步，要由具体场景的证据决定。

## 2. 架构位置：两条入口，同一套 Django 层

第 21 讲已经画过总复盘。把 ASGI 分支展开：

```text
                    config/wsgi.py                    config/asgi.py
                    get_wsgi_application()            get_asgi_application()
                    → django.setup()                  → django.setup(set_prefix=False)
                      WSGIHandler                       ASGIHandler
                          │                                 │
   environ / start_response                      scope / receive / send
   （一次性字典 + 回调）                          （消息流 + 两个 callable）
                          │                                 │
                    WSGIRequest                        ASGIRequest
                          │                                 │
                          └──────► BaseHandler ◄────────────┘
                                  get_response / get_response_async
                                  中间件链（同步构造 / 异步构造）
                                  → resolve → view → response
```

两条路径共享 settings、App 注册表、URLconf、ORM、模板和信号；**分叉只发生在协议适配层和 handler 入口**。这正是第 00 讲中“协议层与框架层分工”的具体体现。

两个入口都刻意调用 `django.setup(set_prefix=False)`：脚本前缀不在 `setup()` 里设置，而留到每次请求中由各自的 handler 处理（WSGI 在 `WSGIHandler.__call__` 用 `get_script_name(environ)`，ASGI 在 `ASGIHandler.handle` 用 `get_script_prefix(scope)`）。

## 3. 协议层：`scope/receive/send` 与 `environ/start_response`

WSGI 把一次请求表达成：

- `environ`：一个字典，包含请求方法、路径、header、输入流等；
- `start_response(status, headers)`：应用调用它把状态行和 header 交给服务器；
- 应用 return 一个可迭代的 bytes 作为 body。

ASGI 把一次请求表达成**消息流**：

- `scope`：本次连接/请求的元数据字典（type、method、path、headers、client、server、scheme……）；
- `receive()`：异步 callable，服务器用它把事件推给应用，如 `http.request`（带 body）、`http.disconnect`；
- `send(message)`：异步 callable，应用用它把事件推回服务器，如 `http.response.start`、`http.response.body`。

关键差别不是字段多少，而是**生命周期模型**：

| 维度 | WSGI | ASGI |
| --- | --- | --- |
| 驱动方式 | 一次调用，同步返回 | async callable，await 消息 |
| 请求体 | `wsgi.input` 流，视图按需读 | `receive()` 逐块推送，handler 先全部缓冲 |
| 客户端断开 | 基本不可见 | `http.disconnect` 是明确事件，可取消视图 |
| 响应 | 状态 + header 经 `start_response`，body 迭代 | `http.response.start` + 若干 `http.response.body` 消息 |
| 连接类型 | 仅 HTTP | 协议由 `scope["type"]` 区分，但 Django 自带 handler 只处理 `http` |

C++ 类比：`environ` 像一次性传入的 C 结构体，`start_response` 是回调；`scope/receive/send` 像一个全双工消息通道，客户端断开是通道上的一种消息。

## 4. 入口：`get_asgi_application()` 与类型守卫

`django/core/asgi.py` 只有 13 行，核心是（asgi.py:5–13）：

```python
def get_asgi_application():
    django.setup(set_prefix=False)
    return ASGIHandler()
```

docstring 明确这是“ASGI 3 callable”的公共接口，刻意不把 `ASGIHandler` 做成公共 API，方便内部实现变动。项目 [config/asgi.py](../../config/asgi.py) 第 16 行 `application = get_asgi_application()` 暴露的就是这个 callable。

`ASGIHandler.__call__()` 第一件事是类型守卫（asgi.py:160–163）：

```python
if scope["type"] != "http":
    raise ValueError(
        "Django can only handle ASGI/HTTP connections, not %s." % scope["type"]
    )
```

源码在上一行还留着 `# FIXME: Allow to override this.`。**Django 自带的 ASGIHandler 不处理 WebSocket**；源码里那句 `ValueError` 就是边界。需要 WebSocket 时引入 Channels 一类的扩展，它替换的是这一层协议适配，不是 Django 的视图/ORM。

接下来整个请求被包进 `async with ThreadSensitiveContext():`（asgi.py:165），这是后面理解线程桥接的关键。

## 5. `ASGIRequest`：从 scope 构造请求对象

`ASGIRequest(HttpRequest)`（asgi.py:39–140）与第 03 讲的 `WSGIRequest` 是兄弟，职责相同、数据来源不同：

```python
self.path = scope["path"]
self.script_name = get_script_prefix(scope)          # FORCE_SCRIPT_NAME 或 scope["root_path"]
self.path_info = scope["path"].removeprefix(self.script_name)  # 有前缀时
self.method = self.scope["method"].upper()
```

几个必须准确的细节：

1. **header 映射**：`scope["headers"]` 里每个 `(name, value)` 都按 latin-1 解码；名字含下划线 `_` 的 header 被**直接丢弃**（防 HTTP/2 伪 header 与下划线/连字符归一化造成的欺骗）；`content-length`/`content-type` 映射为不带 `HTTP_` 的 CGI 变量，其余加 `HTTP_` 并把 `-` 换成 `_`；同名 header 用逗号连接（asgi.py:87–103）。
2. **META 是新建的字典**，不是 scope 本身；只伪造了 `wsgi.multithread=True` 和 `wsgi.multiprocess=True` 两个键，注释说“依赖 WSGI 的旧代码暂时还需要它们”（asgi.py:67–75）。
3. **请求体已经缓冲完毕**：`self._stream = body_file`，这个 `body_file` 是 `read_body()` 生成的 `SpooledTemporaryFile`，不是活的 receive 通道（asgi.py:107）。
4. **scheme 来自 scope**：`_get_scheme()` 返回 `scope.get("scheme") or super()._get_scheme()`（asgi.py:115–116）；但 `HttpRequest.scheme` 属性会先检查 `SECURE_PROXY_SSL_HEADER`，所以代理头设置可以覆盖 scope 的 scheme。
5. **类属性 `body_receive_timeout = 60`（asgi.py:47）在本版本是死代码**：全文件没有引用它。不要告诉学生“请求体读取有 60 秒超时”。

与 `WSGIRequest` 对照：后者从 `environ` 取数据，输入流是 `LimitedStream(environ["wsgi.input"], CONTENT_LENGTH)`，延迟且按长度限制；`META` 就是 environ 本身；路径解析有 `get_script_name`/`get_path_info` 的规范化。这些差异说明**协议适配层做了真实工作**，不是简单换个字典名。

## 6. `ASGIHandler.handle()`：一次请求的完整消息链

这是本讲的主链（asgi.py:168–235）。把它和 [第 03 讲](03-request-lifecycle.md) 的 WSGI 链逐段对照：

```text
ASGIHandler.__call__(scope, receive, send)
  → async with ThreadSensitiveContext()
  → handle(scope, receive, send)
      1. body_file = await read_body(receive)
         → SpooledTemporaryFile，逐块收 http.request，遇 http.disconnect 抛 RequestAborted
      2. set_script_prefix(get_script_prefix(scope))
      3. await signals.request_started.asend(sender=ASGIHandler, scope=scope)
      4. request, error_response = create_request(scope, body_file)
         → UnicodeDecodeError → 400；RequestDataTooBig → 413（见正文说明）
      5. asyncio.create_task(listen_for_disconnect(receive))
         asyncio.create_task(process_request(request, send))
         await asyncio.wait(tasks, return_when=FIRST_COMPLETED)
  → process_request:
      response = await run_get_response(request)
        → await get_response_async(request)   # 异步中间件链
        → response._handler_class = ASGIHandler
      await send_response(response, send)
  → send_response:
      await send({"type": "http.response.start", "status": ..., "headers": ...})
      for chunk in chunk_bytes(response.content):
          await send({"type": "http.response.body", "body": chunk, "more_body": ...})
      流式响应末尾发一条无 body 的 http.response.body 作为结束标记
  → 收尾：
      若客户端断开导致响应任务被取消 → await request_finished.asend(...)
      否则 → await sync_to_async(response.close)()
      body_file.close()
```

几个只有读懂源码才知道的点：

- **`listen_for_disconnect` 是一次性哨兵**（asgi.py:237–243）：`read_body()` 收完 body 后，客户端下一条合法消息只能是 `http.disconnect`；若收到别的（如又一个 `http.request`），源码直接 `assert False`。这不是循环监听，而是“一个任务盯着断连，另一个任务生成响应，谁先完成谁说了算”。
- **`FIRST_COMPLETED` 之后会取消另一个任务**（asgi.py:209–226），并吞掉预期的 `CancelledError`。注释说这是为了让视图有机会处理取消。
- **响应关闭与 `request_finished` 的关系**：正常路径里 `response.close()` 先执行 `response._resource_closers`（其中注册了 `request.close`，见第 04 讲），随后由 `HttpResponseBase.close()` 自己发出 `request_finished`（`http/response.py:342`）；`HttpRequest.close()` 只关闭 `_files`，不发信号。如果客户端断开导致响应任务被取消，`close()` 没机会跑，handler 就用 `await signals.request_finished.asend(...)` 补发（asgi.py:228–233）。
- **`get_response_async` 是独立的异步路径**（base.py:152–172），docstring 解释原因：把所有东西（包括 WSGI）都塞进单条 async 路径会因上下文切换而变慢。同步链走 `get_response`，异步链走 `get_response_async`，两者都执行 `set_urlconf(ROOT_URLCONF)`、都把 `request.close` 放进 `_resource_closers`。
- **`send_response` 的 header 编码**（asgi.py:310–320）刻意保留大小写：name 用 ascii、value 用 latin-1 编码；cookie 单独以 `b"Set-Cookie"` 追加。
- **`chunk_size = 2**16 = 65536`**（asgi.py:148）；`FileResponse` 在 `run_get_response()` 里会把 `block_size` 设成这个值。

一个精度提醒：`create_request()` 里的 400 只来自 `UnicodeDecodeError`（asgi.py:284–290）；实验中看到的“非法 Host → 400”是 `HttpRequest.get_host()` 抛 `DisallowedHost`（`SuspiciousOperation` 子类），由 `django/core/handlers/exception.py` 转成 400，不是 `create_request()` 直接给的。413 分支在 `create_request()` 中虽然存在，但 `RequestDataTooBig` 通常是在视图访问 `.body`/`POST` 时才抛出，走的是异常转换路径；不要把这个分支说成“超大请求必然在这里被拦截”。

## 7. 同步视图、异步视图与适配层

### 7.1 `load_middleware(is_async=True)` 与 `adapt_method_mode()`

ASGIHandler 构造时调用 `self.load_middleware(is_async=True)`（asgi.py:152）。`BaseHandler.load_middleware()`（base.py:26–102）做两件事：

1. 选择最内层 handler：`get_response = self._get_response_async if is_async else self._get_response`；
2. 倒序遍历 `settings.MIDDLEWARE`，对每个中间件按 `sync_capable`（默认 True）/ `async_capable`（默认 False）决定运行模式，再用 `adapt_method_mode()` 把上下游包装到同一模式。

`adapt_method_mode()`（base.py:104–134）的规则很简洁：

- 目标 async + 同步方法 → `sync_to_async(method, thread_sensitive=True)`
- 目标 sync + 异步方法 → `async_to_sync(method)`
- 模式一致 → 原样返回

一个有用的例外：`get_response_async()` 里记录 ≥400 日志时用 `sync_to_async(log_response, thread_sensitive=False)`（base.py:165）——日志是无状态 I/O，故意不占用受保护的线程。这是全文件唯一的 `thread_sensitive=False`。

`MiddlewareMixin`（deprecation.py:86–142）同时声明 `sync_capable=True`、`async_capable=True`；`__init__` 根据 `get_response` 是否 coroutine 决定 `async_mode`，并用 `markcoroutinefunction(self)` 打标记让上游识别。异步模式下 `__acall__()` 用 `sync_to_async(..., thread_sensitive=True)` 调同步的 `process_request/process_response`。短路条件是 `response = response or await self.get_response(request)`——**靠 `or` 的真值语义**，不是 `is not None`。

### 7.2 同步视图在 ASGI 下

`_get_response_async()`（base.py:228–298）发现视图不是 coroutine 时：

```python
if not iscoroutinefunction(wrapped_callback):
    wrapped_callback = sync_to_async(wrapped_callback, thread_sensitive=True)
response = await wrapped_callback(request, *args, **kwargs)
```

也就是说**整个同步视图被丢到一个线程敏感的单线程上执行**，视图内的同步 ORM 调用因此和视图在同一个受保护线程上，是安全的。这是现有项目（全是同步视图）直接挂到 ASGI 服务器就能跑的原因。

### 7.3 异步视图与 `SynchronousOnlyOperation`

`async def` 视图不包装，直接在事件循环线程 await。此时若直接调用同步 ORM（如 `Task.objects.count()`），会触发保护：

```python
# django/utils/asyncio.py:8–39 的 @async_unsafe 装饰器
try:
    get_running_loop()
except RuntimeError:
    pass
else:
    if not os.environ.get("DJANGO_ALLOW_ASYNC_UNSAFE"):
        raise SynchronousOnlyOperation(message)
```

异常类定义在 `django/core/exceptions.py:252–255`，不在 `django/db/utils.py`。默认消息：“You cannot call this from an async context - use a thread or sync_to_async.”

`DJANGO_ALLOW_ASYNC_UNSAFE` 是唯一逃逸开关，但它会关闭保护，可能在事件循环里阻塞、跨线程串用连接——**不要在生产使用**。正确写法是把同步调用放进 `sync_to_async`，或用下面第 8 节的 `a*` API。

两个额外的硬约束：

- `ATOMIC_REQUESTS=True` 时 `make_view_atomic()` 对 coroutine 视图抛 `RuntimeError("You cannot use ATOMIC_REQUESTS with async views.")`（base.py:349–352）。
- 视图返回 `None` 或返回未 await 的 coroutine，`check_response()` 抛 `ValueError`（base.py:331–341）；异步主路径末尾还有 `RuntimeError("Response is still a coroutine.")` 兜底（base.py:295–297）。

反向场景也成立：WSGI 下若视图是 `async def`，`_get_response()` 用 `async_to_sync` 把 async view 降到同步线程（base.py:194–195）。`asgiref` 明确禁止在运行中的事件循环线程里调用 `AsyncToSync`（sync.py:284–287），这条规则由框架内部保证，业务代码不要自己混用两个方向。

## 8. `thread_sensitive` 到底是什么

这是最容易误解的概念，单独讲清楚。

`asgiref` 的 `sync_to_async(func, *, thread_sensitive=True, ...)` 默认把同步函数丢到线程执行器。关键在 `thread_sensitive=True` 的语义（asgiref/sync.py）：

- 进程级有一个 `single_thread_executor = ThreadPoolExecutor(max_workers=1)`（sync.py:453）；
- `ThreadSensitiveContext()` 会为当前上下文建立一个**自己的** `max_workers=1` 执行器（sync.py:531）；`ASGIHandler.__call__` 正好给每个请求开了这样一个上下文；
- `deadlock_context` 防止同一个单线程执行器被自己等待（sync.py:536–539），会抛 `"Single thread executor already being used, would deadlock"`。

所以：

> **`thread_sensitive=True` 不是“开一个线程并发跑同步代码”，而是“把这些调用串行化到同一个线程，按序执行”。**

它保护的是 SQLite 连接、ORM 状态这类非线程安全资源。docstring 的原话是同步代码会 “one after the other” 执行。`thread_sensitive=False` 才使用事件循环默认的线程池，允许并发；它适合无状态、线程安全的调用（如那个 `log_response`）。

`ThreadSensitiveContext` 的一个后果：同一请求内多次 `sync_to_async(thread_sensitive=True)`（同步视图整体、ORM 调用、`response.close()`、中间件的同步 hook）落在同一个线程上顺序执行——这正是 Django 能在不改造同步生态的前提下提供异步入口的代价。

## 9. ORM 的 `a*` 方法：异步兼容，不是数据库并发

`QuerySet` 上一共有 19 个 `async def a*` 方法：`aiterator`(531)、`aaggregate`(592)、`acount`(608)、`aget`(646)、`acreate`(670)、`abulk_create`(849)、`abulk_update`(929)、`aget_or_create`(965)、`aupdate_or_create`(1021)、`aearliest`(1084)、`alatest`(1096)、`afirst`(1109)、`alast`(1122)、`ain_bulk`(1171)、`adelete`(1210)、`aupdate`(1269)、`aexists`(1301)、`acontains`(1325)、`aexplain`(1340)，行号基于本机 5.2.19。

绝大多数只有一行，例如：

```python
async def acount(self):
    return await sync_to_async(self.count)()          # query.py:608-609

async def aget(self, *args, **kwargs):
    return await sync_to_async(self.get)(*args, **kwargs)  # query.py:646-647
```

注意源码**没有显式写 `thread_sensitive=True`**，靠的是 asgiref 默认值 `True`。`aiterator`（query.py:531–565）是唯一复杂的：它是原生 async generator，但底层 `BaseIterable._async_generator()`（query.py:56–70）同样用 `sync_to_async(next_slice)` 逐块取数据，源码注释自己承认大量数据会有“跨同步屏障的性能惩罚”。

几个边界事实：

- **Manager 没有单独写异步方法**。`Manager = BaseManager.from_queryset(QuerySet)`（manager.py:176），`_get_queryset_methods()` 动态生成同名代理；`Model.objects.acount()` 最终调用的就是上面的 QuerySet 包装。
- **关联对象没有可 await 的惰性属性**：不能 `await obj.project`。但关系管理器有 `aadd/acreate/aget_or_create/aupdate_or_create/aremove/aclear/aset`（related_descriptors.py:846–981、1274–1415），同样是 `sync_to_async` 包装。
- **没有 `aprefetch_related()`**，只有模块级 `aprefetch_related_objects()`（query.py:2461–2465），`aiterator` 在按块预取时用它。
- **Django 5.2.19 没有 `transaction.aatomic`，`Atomic` 也没有 `__aenter__`**。要在异步代码里做事务，把整段同步事务函数用 `sync_to_async` 包起来。
- 关系型驱动（sqlite3/psycopg/mysqlclient/cx_Oracle）都是同步的；连接生命周期方法标了 `@async_unsafe`。

**结论**：`aget/acount` 的价值是让异步视图不阻塞事件循环、避免 `SynchronousOnlyOperation`，不是让数据库查询变成非阻塞 I/O，也不提供查询级并发。同一请求内的多次 `acount()` 串行在同一个单线程执行器上；不同请求各自持有独立的 `ThreadSensitiveContext` 执行器（`asgi.py:165`），所以**请求之间可以并行**，只有脱离请求上下文时才共用进程级 `single_thread_executor`。

## 10. 可复现实验（进程内，无服务器）

以下实验都在项目根目录、django52 环境执行；不装新包、不监听端口。共用脚手架：

```python
import os, asyncio
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.core.asgi import get_asgi_application
app = get_asgi_application()

scope = {
    "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
    "method": "GET", "scheme": "http", "path": "/", "raw_path": b"/",
    "query_string": b"", "root_path": "",
    "headers": [(b"host", b"127.0.0.1")],            # DEBUG=True 时合法
    "client": ["127.0.0.1", 12345], "server": ["127.0.0.1", 8000],
}
sent, body_sent = [], False
async def receive():
    global body_sent
    if not body_sent:
        body_sent = True
        return {"type": "http.request", "body": b"", "more_body": False}
    await asyncio.sleep(10)                          # 客户端未断开：挂起
async def send(message):
    sent.append(message)
asyncio.run(app(scope, receive, send))
```

### 实验 A：应用身份与正常响应

```python
from django.core.handlers.asgi import ASGIHandler
print(type(app).__name__, isinstance(app, ASGIHandler))     # ASGIHandler True
print(app.request_class.__name__, ASGIHandler.chunk_size)   # ASGIRequest 65536
print(sent[0]["status"])                                   # 200
print(sent[0]["headers"])                                  # Content-Type/Length/安全头
print(sent[1]["body"])                                     # '你好，Django！' 的 UTF-8 bytes
```

编写时已执行：得到 `ASGIHandler`、`ASGIRequest`、`65536`、`200` 与 `b'\xe4\xbd\xa0\xe5\xa5\xbd\xef\xbc\x8cDjango\xef\xbc\x81'`。

### 实验 B：类型守卫与分块

```python
async def guard():
    try:
        await app({"type": "websocket"}, receive, send)
    except ValueError as e:
        print(e)
asyncio.run(guard())
# Django can only handle ASGI/HTTP connections, not websocket.

list(ASGIHandler.chunk_bytes(b"a" * (2**16) + b"b"))
# [(b'a'*65536, False), (b'b', True)]
list(ASGIHandler.chunk_bytes(b""))
# [(b'', True)]
```

### 实验 C：scope → ASGIRequest 的映射

```python
from django.core.handlers.asgi import ASGIRequest
import io
s = {
    "type": "http", "method": "GET", "path": "/prefix/foo/", "root_path": "/prefix",
    "query_string": "a=1".encode(), "scheme": "https",
    "headers": [(b"x-dup", b"a"), (b"x-dup", b"b"), (b"x_bad", b"v")],
    "client": ("1.2.3.4", 5555), "server": ("127.0.0.1", 8000),
}
r = ASGIRequest(s, io.BytesIO(b""))
print(r.path, r.path_info, r.script_name)   # /prefix/foo/  /foo/  /prefix
print(r.scheme, r.is_secure())              # https True
print(r.META["HTTP_X_DUP"])                 # a,b（同名 header 逗号连接）
print("HTTP_X_BAD" in r.META)               # False（含下划线的 header 被丢弃）
```

### 实验 D：客户端断开竞赛

把 `receive()` 改成第一次返回 body、第二次立刻返回 `http.disconnect`，并注册 `request_finished` 的同步与异步接收器：

```python
from django.core import signals
import threading
events = []
def sync_finished(sender, **kw):
    events.append(("sync", threading.current_thread().name))
async def async_finished(sender, **kw):
    events.append(("async", threading.current_thread().name))
signals.request_finished.connect(sync_finished)
signals.request_finished.connect(async_finished)

calls = 0
async def receive_disconnect():
    global calls
    calls += 1
    if calls == 1:
        return {"type": "http.request", "body": b"", "more_body": False}
    return {"type": "http.disconnect"}

sent.clear()
asyncio.run(app(scope, receive_disconnect, send))
print(sent)     # []
print(events)   # [('async', 'MainThread'), ('sync', 'ThreadPoolExecutor-1_0')]
```

编写时已执行：响应任务被取消，没有发送任何响应消息；`request_finished` 的异步接收器在事件循环线程执行，同步接收器由 `Signal.asend()` 放进线程池执行——这正是 asgi.py:228–233 补发信号的效果。

### 实验 E：异步上下文中的同步 ORM 保护

```python
from django.core.exceptions import SynchronousOnlyOperation
from django.db import connection
async def probe():
    try:
        connection.cursor()
    except SynchronousOnlyOperation as e:
        print(type(e).__name__, str(e))
asyncio.run(probe())
# SynchronousOnlyOperation: You cannot call this from an async context - use a thread or sync_to_async.
```

### 实验 F：`a*` 方法与事务边界（源码事实核对）

```python
import inspect
from django.db.models import QuerySet
from django.db import transaction
print(inspect.getsource(QuerySet.acount))
# async def acount(self):
#     return await sync_to_async(self.count)()
print(hasattr(transaction, "aatomic"))                 # False
print(hasattr(transaction.Atomic, "__aenter__"))       # False
```

### 实验 G（环境依赖，当前不可做）

启动真实 ASGI 服务器（uvicorn/daphne）后，用 `config.asgi:application` 监听端口，观察访问日志、并发行为与断连。本机未安装这些服务器，本讲不声称已运行；输出属于**学习者待验证**。

## 11. 常见误区

1. **“ASGIHandler 支持 WebSocket。”** 错。`scope["type"] != "http"` 直接 `ValueError`（asgi.py:160–163）；需要 Channels。
2. **“`aget/acount` 是真正的异步数据库查询。”** 错。它们是 `sync_to_async` 包装，避免阻塞事件循环，不提供数据库级并发；驱动仍是同步的。
3. **“`thread_sensitive=True` 让同步代码并发跑。”** 错。它是单线程串行，用来保护非线程安全资源；`False` 才走可并发的默认线程池。
4. **“异步视图里直接写 ORM 只是慢一点。”** 错。会抛 `SynchronousOnlyOperation`（除非危险地设置 `DJANGO_ALLOW_ASYNC_UNSAFE`）。
5. **“项目有 `config/asgi.py` 就算部署在 ASGI 上了。”** 错。入口存在只说明可引用；是否由 ASGI 服务器运行是部署事实。
6. **“`body_receive_timeout=60` 限制了请求体读取时间。”** 错。5.2.19 里它是死代码，没有引用。
7. **“400 都是 ASGIHandler 的 `create_request()` 给的。”** 错。那里只直接给 `UnicodeDecodeError` 的 400；非法 Host 的 400 来自 `DisallowedHost` 的异常转换。
8. **“把视图改成 `async def` 就能提升性能。”** 不一定。没有并发 I/O 可重叠时，线程桥接的开销可能让异步版更慢；先测量。

## 12. 熟练使用清单

- [ ] 能画出 WSGI/ASGI 两条入口到 `BaseHandler` 的分叉与汇合图。
- [ ] 能说明 `scope/receive/send` 与 `environ/start_response` 的生命周期差异。
- [ ] 能从源码复述 `ASGIHandler.handle()` 的断连竞赛与 `request_finished` 补发。
- [ ] 能解释 `adapt_method_mode()` 在同步链/异步链两个方向上的包装规则。
- [ ] 能用 `thread_sensitive` 的语义解释“为什么 ORM 调用被串行化”。
- [ ] 能说明 `a*` 方法的能力边界与 `SynchronousOnlyOperation` 的触发条件。
- [ ] 知道什么场景才值得引入 ASGI/Channels：大量并发连接、长连接、可重叠的 I/O。

## 13. 自测与独立任务

1. 为什么 `get_asgi_application()` 用 `django.setup(set_prefix=False)`，脚本前缀在哪里设置？
2. `listen_for_disconnect()` 为什么要和响应任务并发跑？它拿到 `http.request` 而非 `http.disconnect` 时会怎样？
3. 正常路径里 `request_finished` 是谁触发的？客户端断开时又靠什么保证它仍被发送？
4. `MiddlewareMixin` 的短路条件用 `or` 判断，而不是 `is not None`，语义差别在哪？
5. 为什么 `sync_to_async(thread_sensitive=True)` 是“反并发”的？它对SQLite 连接意味着什么？
6. 现有项目的同步视图为何能直接挂在 ASGI 上？视图里的 `Task.objects.count()` 由谁负责线程安全？
7. 如果要把一个高频外部 HTTP 调用接口改异步，应改哪些层？为什么数据库查询本身不需要改？

独立任务：在进程内为 `config.asgi.application` 写一个临时实验脚本（不提交），用 mock `receive/send` 驱动一次带查询串的 GET，并用 `unittest.mock.patch` 给 `ASGIHandler.handle` 打点，记录 `request_started/request_finished`、`get_response_async`、`response.close()` 的调用线程 ID；把观察结果写成一段验证记录，严格区分“源码证明”和“本机运行证明”。

## 14. 验证记录、待验证与下一讲

### 编写时已执行

- 静态读取：`django/core/asgi.py`、`django/core/handlers/asgi.py`、`django/core/handlers/base.py`、`django/utils/deprecation.py`、`django/utils/asyncio.py`、`django/core/exceptions.py`、`django/db/models/query.py`、`django/db/models/manager.py`、`django/db/models/fields/related_descriptors.py`、`django/db/transaction.py`、asgiref `sync.py`，以及项目 `config/asgi.py`、`config/settings.py`、`config/urls.py`、`tasks/views.py`。
- 进程内运行核对：实验 A–F 全部执行，结果与文中一致：`ASGIHandler`/`ASGIRequest`/`chunk_size=65536`、200 与 UTF-8 中文 body、WebSocket 类型守卫的 `ValueError`、`chunk_bytes` 边界、scope→META 映射（下划线 header 丢弃、同名 header 逗号连接）、断连竞赛下零响应消息与 `request_finished` 双接收器、`SynchronousOnlyOperation`、`acount` 的 `sync_to_async` 包装、`aatomic` 不存在。
- 未安装 uvicorn/daphne/Channels，未监听任何端口，未修改项目配置或数据库。

### 待验证

- [ ] 在真实 ASGI 服务器下用 `config.asgi:application` 启动并访问 `/`；
- [ ] 真实客户端断开时视图的取消行为（本讲用 mock 消息验证）；
- [ ] 并发请求下 thread-sensitive 执行器的排队现象与延迟数据；
- [ ] 若引入 Channels：WebSocket 握手与 `AsyncWebsocketConsumer` 路径。

## 下一讲

课程的可选专题到此结束。继续回到[第 00 讲架构图](00-architecture-map.md)，用本讲示范的方法选择下一个源码专题：DRF 的请求/响应适配、缓存后端、或数据库连接的生命周期，都是同一套“入口—协议—对象—分派—副作用—返回”调查法的练习场。
