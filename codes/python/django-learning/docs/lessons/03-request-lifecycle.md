# 第 03 讲：一次 HTTP 请求的完整 WSGI 生命周期

## 目标与边界

本讲从浏览器请求 `GET / HTTP/1.1` 开始，跟踪到字节写回 socket、响应关闭和数据库连接收尾，并把 `/` 精确落到项目的 `tasks.views.home`。

- 环境：Python 3.12.16、Django 5.2.19；源码以本机安装为准。
- 主线：Django 自带同步 WSGI 开发服；中间件、URL 算法、快捷函数分别在第 04～06 讲展开。
- **已执行**：静态读取 Django 与 Python 标准库对应源码，以及项目入口、URL 和视图。
- **未执行**：没有发浏览器请求、运行服务器或进行 VS Code 调试；调用栈均为待验证的预期。
- **已运行核对**：用 Test Client 只读请求 `/`，得到 200、`tasks.views.home` 与中文 UTF-8 bytes；这覆盖 Django 测试 handler，不覆盖 wsgiref/socket。
- Test Client 可以覆盖 Django handler 主链，但不能冒充 socket/wsgiref 的网络验证。

## 一、架构位置：一次请求跨越四层

```text
TCP/HTTP 层       WSGIServer + WSGIRequestHandler
                  接受连接、读请求行与 header、构造 environ
WSGI 适配层       ServerHandler.run/finish_response
                  调 application(environ, start_response)，迭代 bytes
Django handler    WSGIHandler.__call__ + WSGIRequest + BaseHandler
                  建请求对象、走中间件/路由/视图、登记资源关闭器
项目应用层        config.urls → tasks.views.home
                  返回 HttpResponse('你好，Django！')
```

C++ 对照：`environ` 类似连接上下文的一次性格式化输入，`WSGIRequest` 是框架请求对象，`HttpResponse` 是可迭代输出消息；`start_response` 不是“已发包”的确认，而是先把状态和 header 交给服务器保存。

## 二、项目入口与 `/` 的正常路径

### 2.1 启动期已有对象

第 02 讲结束时，`basehttp.run()` 已执行：

```text
httpd.set_app(wsgi_handler)
httpd.serve_forever()
```

当前默认开发配置下，最外层 callable 通常是 `StaticFilesHandler`，其中保存原始 `WSGIHandler` 为 `self.application`。对 `/`：

- `StaticFilesHandler.__call__()` 判断路径不属于 `STATIC_URL`；
- 执行 `return self.application(environ, start_response)`；
- 因而进入原始 `WSGIHandler.__call__()`。

若使用 `--nostatic` 或 staticfiles 包装条件不成立，则直接进入后者，业务主链不变。

### 2.2 `/` 的路由和视图

项目 `config/urls.py` 有：

```python
path("", views.home)
```

`tasks/views.py` 有：

```python
def home(request: HttpRequest):
    return HttpResponse("你好，Django！")
```

它没有 `name=`，因此正常请求可按路径匹配，但不要写 `reverse('home')` 或 `redirect('home')`。本讲只看路由结果；`RoutePattern` 如何匹配空路由留到第 05 讲。

视图输入是 `WSGIRequest`，输出是 `HttpResponse`。视图没有接触 socket，也没有调用 `start_response`；这种分离让同一视图能在 Test Client、其他 WSGI 服务器和测试环境复用。

## 三、正常调用链全景

```text
socketserver.BaseServer.serve_forever()
  → _handle_request_noblock()
  → process_request()                    默认可创建请求线程
  → finish_request()
  → WSGIRequestHandler 实例化并 handle()
      → handle_one_request()             HTTP/1.1 可循环处理多个请求
          → 读取 raw_requestline、parse_request()
          → get_environ()
          → ServerHandler(rfile, wfile, stderr, environ)
          → handler.run(httpd.get_app())
              [wsgiref.handlers.BaseHandler.run]
              → setup_environ()
              → self.result = application(environ, self.start_response)
                  [StaticFilesHandler.__call__] 非 static 路径转发
                  [django.core.handlers.wsgi.WSGIHandler.__call__]
                  → set_script_prefix(get_script_name(environ))
                  → signals.request_started.send(...)
                  → request = WSGIRequest(environ)
                  → response = self.get_response(request)
                      [BaseHandler.get_response]
                      → set_urlconf(settings.ROOT_URLCONF)
                      → response = self._middleware_chain(request)
                          → _get_response()
                              → resolve_request(request)
                              → URLResolver.resolve('/')
                              → request.resolver_match = ResolverMatch
                              → callback(request, *args, **kwargs)
                              → tasks.views.home(request)
                              → HttpResponse('你好，Django！')
                      → response._resource_closers.append(request.close)
                      → 错误状态记录日志；本例 200 不进入
                  → response._handler_class = self.__class__
                  → 组合状态行与 headers（含 cookies）
                  → start_response(status, response_headers)
                  → return response
              → self.result 保存为 response
              → finish_response()
                  → for data in response: write(data)
                  → finish_content()
                  → close()
                      → response.close()
                      → request.close()
                      → signals.request_finished.send(...)
                      → close_old_connections()
              → WSGI handler 清理本次 result/status/headers/environ
  → shutdown_request()/连接收尾
```

这是“正常 200”链。异常在第五节单独说明。

## 四、关键源码机制精读

### 4.1 从监听循环到 HTTP 请求处理器

模块：Python 标准库 `socketserver`、`django.core.servers.basehttp`。

`BaseServer.serve_forever()` 使用 selector 等监听 socket 可读，`_handle_request_noblock()` 接受连接。`ThreadingMixIn.process_request()` 为连接启动线程，`finish_request()` 实例化 `WSGIRequestHandler`。

Django 的 `WSGIRequestHandler`：

- `protocol_version='HTTP/1.1'`；
- `handle()` 先设 `close_connection=True`，调用一次 `handle_one_request()`，再按 `close_connection` 循环，支持持久连接；
- 最后尝试 `connection.shutdown(socket.SHUT_WR)`，忽略属性或 OS 错误；
- `address_string()` 直接取客户端 IP，避免父类 `socket.getfqdn` 的 DNS 查询成本。

**对象状态**：`self.rfile/self.wfile` 是连接读写流，`self.headers` 是 HTTP header；`self.close_connection` 决定 TCP 连接是否还能承载下一请求。不要把它与 Django 数据库 `connection` 混淆。

### 4.2 `handle_one_request()`：WSGI 的输入在哪里形成

【逐行精读】核心动作：

1. `self.rfile.readline(65537)` 读请求行；超过 65536 字节时发送 414，并清空相关状态。
2. `parse_request()` 失败时直接返回，错误响应已由 HTTP 层处理。
3. 用 `self.get_environ()` 构造 CGI/WSGI 风格字典。
4. 创建 Django 自定义 `ServerHandler`，保存反向指针 `request_handler` 供日志和连接关闭使用。
5. `handler.run(self.server.get_app())`，把监听时保存的 WSGI callable 与本次连接结合。

`get_environ()` 先删除带下划线的原始 header，再让 `wsgiref.simple_server.WSGIRequestHandler.get_environ()` 规范化，防止下划线/连字符归一化造成 Host 等 header 欺骗歧义。

标准库父类从 URL 分离 path/query：

```text
PATH_INFO      URL 解码后、按 WSGI Latin-1 规则承载的路径
QUERY_STRING   '?' 后原始查询串
REQUEST_METHOD GET/POST/...
CONTENT_TYPE   少数不加 HTTP_ 前缀的 CGI 变量
HTTP_*         其他请求头
wsgi.input     后续由 ServerHandler.setup_environ 放入
```

这里没有 ORM、session、user，也没有 `QueryDict`；它们属于 Django 层。

### 4.3 `ServerHandler`：Django 对 wsgiref 的必要修补

模块：`django.core.servers.basehttp.ServerHandler`，继承标准库 `simple_server.ServerHandler`，后者继承 `wsgiref.handlers.SimpleHandler`。

关键状态与行为：

- `http_version='1.1'`；
- 构造时按 `CONTENT_LENGTH` 用 `LimitedStream(stdin, content_length)` 限制输入；
- `cleanup_headers()` 对 HEAD、缺失 Content-Length、非线程服务器等情况设置连接关闭策略；
- 若 header 指示 `Connection: close`，同步设置 `request_handler.close_connection=True`；
- `close()` 先 `self.get_stdin().read()`，消费本次请求未读体，再调用父类清理；这是开发服持久连接下避免残留 body 污染下一请求的适配。

设计启示：框架不只是“业务路由器”，还要修补通用协议实现在具体 HTTP 语义上的边角。此处逻辑属于开发服，不应假定所有生产 WSGI 服务器都共享这一实现。

### 4.4 `wsgiref.handlers.BaseHandler.run()`：应用与网络发送的分界

【理解职责】`run(application)`：

```python
self.setup_environ()
self.result = application(self.environ, self.start_response)
self.finish_response()
```

`setup_environ()` 合并 OS/CGI 环境，并加入 `wsgi.input`、`wsgi.errors`、`wsgi.version`、`wsgi.url_scheme`、多线程/多进程标志等。

`start_response(status, headers, exc_info=None)` 的源码很重要：

- 保存 `self.status` 与 `self.headers`；
- 校验状态、header 字符串和 hop-by-hop header；
- 返回 `self.write`，但 Django 的 `WSGIHandler` 不使用这个 write callable；
- 普通重复设置 header 会触发 `AssertionError`；
- **尚未向 socket 写出**。真正发送发生在后续 `write(data)` 首次触发 `send_headers()`。

因此“视图已经 return”“`start_response` 已调用”“客户端已收到 header”是三个不同时间点。

### 4.5 `WSGIRequest(environ)`：保留原输入，并建立受限视图

模块：`django.core.handlers.wsgi.WSGIRequest`。

【逐行精读】构造状态：

- `script_name = get_script_name(environ)`；`path_info = get_path_info(environ) or '/'`；
- `self.environ = environ`，`self.META = environ`，两者指向同一字典，不是拷贝；
- `self.path_info` 是供路由使用的部署前缀之后路径；`self.path` 则包含 script prefix；
- 回写规范化后的 `PATH_INFO/SCRIPT_NAME` 到 `META`；
- `self.method = environ['REQUEST_METHOD'].upper()`；
- `_set_content_type_params()` 设置 `content_type/content_params/encoding`；
- `CONTENT_LENGTH` 非法或缺失按 0；`_stream = LimitedStream(environ['wsgi.input'], content_length)`；
- `_read_started=False`，`resolver_match=None`。

**注意**：`WSGIRequest.__init__()` 没有调用 `HttpRequest.__init__()`，父类源码也明确提醒新增状态要两边同步。这是有意的独立构造路径，不要把它当普通初始化继承示例。

路径与查询分开：请求 `/tasks/?status=done` 的 `path_info` 是 `/tasks/`，查询串留在 `QUERY_STRING`；路由不匹配 query。

### 4.6 请求对象上的懒解析

`GET` 是 `cached_property`：首次读取时从 WSGI 的 `QUERY_STRING` 恢复 bytes，创建 `QueryDict(raw_query_string, encoding=self._encoding)`；以后复用。`COOKIES` 同样首次访问才 `parse_cookie()`。

`POST` 与 `FILES` 通过 `_load_post_and_files()` 懒解析：

- 非 POST 给空 `QueryDict` 和 `MultiValueDict`；
- `application/x-www-form-urlencoded` 读取 `body` 后建 `QueryDict`；
- `multipart/form-data` 进入上传处理器与 multipart parser；
- 其他 content type 不自动变成表单字典。

`HttpRequest.body` 也有状态约束：若流已读且没有缓存 `_body`，再访问可抛 `RawPostDataException`；读取后会把 `_stream` 替换为 `BytesIO(self._body)`。因此中间件提前读流可能改变视图行为。第 04 讲再聚焦这些数据结构。

### 4.7 `WSGIHandler.__call__()`：Django 的 WSGI 协议实现

【逐行精读】可拆成五组：

1. **请求上下文**：`set_script_prefix(get_script_name(environ))`，让 reverse 等在当前上下文使用正确前缀。
2. **开始信号**：`signals.request_started.send(sender=self.__class__, environ=environ)`。
3. **构造请求、取得响应**：`request_class(environ)` 后 `get_response(request)`。
4. **协议元数据**：设置 `response._handler_class`，生成 `'<code> <reason>'`，合并普通 headers 与每个 cookie 的 `Set-Cookie`。
5. **返回可迭代体**：调用 `start_response()`；文件包装是可选优化，否则直接返回 `response`。

文件边界：若 `response.file_to_stream` 存在且服务器提供 `wsgi.file_wrapper`，会将 wrapper 的 close 接到 `response.close`，保证文件与请求资源最终一起释放。普通 `HttpResponse` 不走这一分支。

### 4.8 `BaseHandler.get_response()`：中间件之外、视图之外的收尾

模块：`django.core.handlers.base.BaseHandler`。

- `set_urlconf(settings.ROOT_URLCONF)` 设置当前执行上下文的 URLconf；本例为 `config.urls`。
- 执行启动时构造好的 `_middleware_chain(request)`，不是每请求重新加载中间件。
- `response._resource_closers.append(request.close)` 把请求资源清理挂到响应生命周期。
- `status_code >= 400` 时经 `log_response()` 记录；这是日志，不是额外生成错误页。
- 返回 response 给 WSGI 层。

`resolve_request()` 使用 `request.urlconf`（若存在）或默认 resolver，调用 `resolver.resolve(request.path_info)`，并把 `ResolverMatch` 回写 `request.resolver_match`，最后以可解包三元组交给 `_get_response()`。因此进入 `home()` 时，它不只是收到 request 形参；request 上已有路由元数据。

### 4.9 `HttpResponse`：内存体、迭代与关闭是不同机制

模块：`django.http.response`。

`HttpResponse.__init__()` 把内容赋给 `self.content`：

- str 按 response charset 编码成 bytes；
- 普通内容进入 `self._container=[content]`；
- 若传入可迭代对象，setter 会立即消费并拼成 bytes，再关闭原迭代器（若支持），从而允许重复迭代。

本例中文按默认 UTF-8 编成 bytes。`__iter__()` 返回 `iter(self._container)`，所以一次通常产生一个 bytes chunk；`response.content` 是 join 容器后的完整 bytes。

`HttpResponseBase.close()`：

1. 逐个调用 `_resource_closers`，单个 closer 抛异常会被忽略；
2. 清空 closer 列表；
3. `closed=True`；
4. 发送 `request_finished`，sender 是之前保存的 handler class。

**close 不是 return 的别名，也不是“清空响应内容”**。它是请求完成后的资源与信号协议。

`StreamingHttpResponse` 则刻意不立即消费迭代器；`content` 属性禁止访问，应迭代 `streaming_content`。它只能由服务器消费一次，中间件若先遍历可能耗竭生成器。

### 4.10 wsgiref 内容迭代、HEAD 与关闭

标准库 `BaseHandler.finish_response()`：

```text
若 result 不是可直接 sendfile 的文件：
  for data in self.result:
      self.write(data)
  self.finish_content()
正常：self.close()
异常：若 result 有 close，调用后重抛
```

`write()` 要求数据类型严格是 bytes，首块数据前补发 header，并累计 `bytes_sent`；所以状态/header 发出后，流传输中途再抛异常通常不能“改成另一个 500 页面”。

这里要区分两层关闭：标准实现正常结束时调用 `self.close()`，它再关闭 result/response；非 HEAD 迭代或写 socket 异常时，`finish_response()` 的异常分支只保证调用 `self.result.close()`（也就是 Django response），随后重抛，并不经过同一个 `ServerHandler.close()`。`BaseHandler.run()` 对 `BrokenPipeError` 等断连异常直接返回，对其它异常进入自己的错误处理。因此不能笼统说异常时也执行完整 `ServerHandler.close()`；response 的 closers 与 wsgiref handler 自身状态清理是两个边界。

Django `ServerHandler.finish_response()` 特判 HEAD：

- 用 `deque(self.result, maxlen=0)` 消费迭代器，确保生成器副作用和关闭路径执行；
- 不写响应 body；必要时只发送 headers；
- `finally` 中 `close()`。

这既遵守 HEAD 不返回 body，又避免跳过资源清理。非 HEAD 才调用标准实现。

## 五、请求异常与 connection 收尾

### 5.1 先分三类失败位置

| 失败位置 | 典型结果 | 能否由 Django 正常换成错误响应 |
| --- | --- | --- |
| 请求行/HTTP 解析 | 414 或其他 HTTP 错误 | 通常尚未创建 WSGIRequest，不能 |
| Django 中间件、路由、视图 | 经 `convert_exception_to_response` 和 `response_for_exception` 转 4xx/500 | 通常能，第 06 讲详述 |
| `start_response`/内容迭代/socket 写 | wsgiref 错误处理、断连记录，可能 header 已发 | 不能简单重新返回 200/500 |

正常 Django 请求异常被转成 response 后，仍进入统一迭代和 close。只有逃逸出应用或发生在返回 response 之后的异常，才落到 wsgiref `run()` 的异常路径。

### 5.2 请求开始/结束信号与数据库连接

`django.db` 导入时注册：

```text
request_started  → reset_queries
                 → close_old_connections
request_finished → close_old_connections
```

`close_old_connections()` 遍历**已初始化**连接，调用 `BaseDatabaseWrapper.close_if_unusable_or_obsolete()`：自动提交状态异常、不可恢复错误或超过最大存活时间才关闭；不是所有请求结束都无条件关闭每条连接。

开发服动态线程服务的请求连接另有 socket shutdown 收尾；`basehttp.ThreadedWSGIServer.close_request()` 中的 `connections.close_all()` 属于那个专用类，不应套到默认动态 mixin 上。通用可靠收尾来自 response close → `request_finished`。

`BaseHandler.reset_urlconf()` 也连接 `request_finished`，将当前 URLconf 设回 `None`，避免请求级 `request.urlconf` 泄漏到下一请求。

### 5.3 请求文件资源

`BaseHandler.get_response()` 注册的 `request.close()` 会关闭已解析的上传文件。正常/HEAD 路径进入开发服 `ServerHandler.close()`，按 Content-Length 限制消费/丢弃未读输入；但非 HEAD 迭代异常时，标准 `finish_response()` 只直接关闭 result，不能假定还会执行这层输入清理。请求资源、响应资源和服务器输入流的清理职责不同。

## 六、VS Code 断点、调用栈与 Step Into 策略

继续使用 `runserver --noreload`。先请求 `/` 这种不查库的端点，减少 ORM 调用栈干扰。

| 顺序 | 模块 + 符号 | 观察重点 |
| --- | --- | --- |
| 1 | `basehttp.WSGIRequestHandler.handle_one_request()`，约 236 行 | `raw_requestline` 解析前后；不要打印含敏感 header 的全部数据 |
| 2 | `WSGIRequestHandler.get_environ()`，约 215 行 | 下划线 header 清理；Step Over 父类后看 environ |
| 3 | `basehttp.ServerHandler.__init__()` | content length 与 LimitedStream |
| 4 | 标准库 `wsgiref.handlers.BaseHandler.run()` | `application`、`self.result` 赋值前后 |
| 5 | `staticfiles.handlers.StaticFilesHandler.__call__()` | `_should_handle('/')` 应为 False |
| 6 | `django.core.handlers.wsgi.WSGIHandler.__call__()` | `environ` 输入、`request/response` 类型 |
| 7 | `WSGIRequest.__init__()` | `path/path_info/META/method/_stream/resolver_match` |
| 8 | `BaseHandler.get_response()` 与 `resolve_request()` | `_middleware_chain`、ROOT_URLCONF、resolver_match |
| 9 | 项目 `tasks.views.home()` | request.GET、request.resolver_match；返回 bytes 前的 response |
| 10 | `WSGIHandler.__call__()` 的 `start_response` 行 | status、headers、cookies、尚未迭代 body |
| 11 | wsgiref `finish_response()/write()` | chunk 类型、`headers_sent/bytes_sent` |
| 12 | `HttpResponseBase.close()` 和 `django.db.close_old_connections()` | closers、closed、request_finished 顺序 |

预期核心栈：

```text
ThreadingMixIn.process_request_thread
BaseServer.finish_request
WSGIRequestHandler.__init__ / handle / handle_one_request
wsgiref.handlers.BaseHandler.run
StaticFilesHandler.__call__
WSGIHandler.__call__
BaseHandler.get_response
... middleware wrappers ...
BaseHandler._get_response
tasks.views.home
```

返回后栈转为：

```text
wsgiref.handlers.BaseHandler.finish_response
HttpResponse.__iter__ / ServerHandler.write
wsgiref.handlers.BaseHandler.close
HttpResponseBase.close
request_finished receivers
```

**Step Into 策略**：

- 第一次只在 `application(...)` 处 Step Into；staticfiles 包装若非重点可 Step Over。
- `self._middleware_chain(request)` 第 04 讲再进入；本讲先 Step Over，以免洋葱包装遮蔽主线。
- `resolver.resolve()` 第 05 讲再进入；本讲只确认返回 `home`。
- 必须 Step Into 的两处是 `WSGIRequest(environ)` 与 wsgiref `finish_response()`，它们分别说明“请求从哪来”和“响应怎样真正发出去”。
- 不要在 `LogResponse`、信号所有 receiver、模板系统中无目的深入；按本讲问题控制栈深。

## 七、可复现实验（A 已做只读核对，B/C 待学习者）

### 实验 A：Test Client 覆盖 handler 主链

在 `python manage.py shell` 执行只读 GET：

```python
from django.test import Client
c = Client()
r = c.get('/', HTTP_HOST='127.0.0.1')
print(r.status_code, r.content, r['Content-Type'])
print(r.wsgi_request.path, r.wsgi_request.path_info)
print(r.wsgi_request.resolver_match.func.__module__)
print(r.wsgi_request.resolver_match.func.__name__)
```

预期是 200、中文 UTF-8 bytes、`/`，函数为 `tasks.views.home`。编写时已用本机 Test Client 只读运行，得到 200、`/`、模块 `tasks.views`、函数 `home`，Content-Type 为 `text/html; charset=utf-8`；未启动真实服务器。

边界：Test Client 使用 Django 测试 handler，不经过 `wsgiref` socket 读写，不能用来验证持久连接和 BrokenPipe。

### 实验 B：只读检查 GET 多值与 body 懒状态

```python
from django.test import RequestFactory
request = RequestFactory().get('/tasks/?status=done&status=todo&empty=')
print(request.GET, request.GET.getlist('status'), request.GET['empty'])
print(request.path, request.path_info, request.META['QUERY_STRING'])
```

它只构造请求，不执行中间件/视图；适合观察 `WSGIRequest` 数据，不适合声称完整请求已运行。

### 实验 C：真实开发服与关闭路径

1. 用 `--noreload` 启动；
2. 在第 6 节断点 1、6、10、11、12 依次停住；
3. 浏览器或 curl 请求 `http://127.0.0.1:8000/`；
4. 记录每处局部变量和栈，不修改源码；
5. 再请求 `/health/`，比较共同路径和不同视图。

不要用输出日志的先后替代断点证据；日志已含缓冲和并发影响。

## 八、常见误区

1. **“Django 收到的是已经建好的 HttpRequest。”** 错，先是 bytes、HTTP parser 和 WSGI environ。
2. **“`PATH_INFO` 包含 query string。”** 错，查询在 `QUERY_STRING`。
3. **“`request.path` 与 `path_info` 永远相同。”** 错，部署 script prefix 下不同。
4. **“`start_response()` 一调用，header 就已发包。”** 错，wsgiref 先保存，首次 write 才发送。
5. **“`HttpResponse` 是 str，直接 return 给浏览器。”** 错，它保存 bytes 容器，由 WSGI 服务器迭代。
6. **“视图 return 后请求马上结束。”** 错，还有外层中间件、start_response、迭代、close、信号。
7. **“`request_finished` 等于无条件关闭全部数据库连接。”** 错，默认接收器检查不可用/过期；特定服务器类另有策略。
8. **“所有异常都会生成 Django 技术 500 页面。”** 错，HTTP 解析和发送阶段可能在 Django 异常转换之外。
9. **“Test Client 能证明 TCP 连接关闭行为。”** 错，它不经过同一网络服务器栈。
10. **“HEAD 只是服务器不迭代响应。”** 错，Django 消费迭代器但丢弃 body，以保证清理和正确 header 行为。

## 九、熟练使用清单

- [ ] 能从 socket accept 一直复述到 `request_finished`，指出每层输入输出。
- [ ] 能区分 HTTP 连接对象、WSGI environ、WSGIRequest、数据库 connection。
- [ ] 能解释 `path/path_info/QUERY_STRING` 的来源与用途。
- [ ] 能说明 `start_response`、body 首次 write、response return 的时序。
- [ ] 能区分普通响应、流响应、文件响应的迭代/关闭要求。
- [ ] 能解释 response close 上的 `request.close` 和 `request_finished`。
- [ ] 能定位 `/` 到未命名路由和 `home()`，不会错误使用 `reverse('home')`。
- [ ] 能说明 Test Client 实验不能覆盖哪些网络边界。

## 十、自测与独立任务

### 自测

1. 为什么 `ServerHandler` 要在 close 时读完受限输入？
2. 为什么 `WSGIRequest.environ is request.META`，这样设计有什么观察价值？
3. `request_started` 与 `request_finished` 各自在哪里发出，不是仅仅“函数名相似”？
4. 如果流响应第二块数据时异常，为什么通常无法再发完整技术 500？
5. `/` 的请求中，`home()` 返回以后至少还有哪些关键步骤？

### 独立任务

使用 Test Client 分别请求 `/`、`/health/` 与一个不存在路径，制作表格：`status_code`、view func、`request.resolver_match`、`Content-Type`、close 时信号 sender。再用真实 `--noreload` 服务器只验证 `/` 的 wsgiref 部分，明确两组证据的交集与差异。禁止为观察而修改 Django；断点条件可按 path 设置，避免无关请求干扰。

## 十一、验证记录、待验证与下一讲

### 编写时已执行

- 读取 Django：`core/servers/basehttp.py`、`core/handlers/wsgi.py`、`core/handlers/base.py`、`core/handlers/exception.py`、`http/request.py`、`http/response.py`、`db/__init__.py`、`db/backends/base/base.py`、staticfiles `handlers.py`。
- 读取 Python 3.12：`wsgiref/handlers.py`、`wsgiref/simple_server.py`、`socketserver.py`。
- 读取项目入口、设置、根 URL、`tasks` URL 与视图，确认 `/` 的实际终点。
- 用本机 Python/Test Client 做只读运行核对：`GET /` 返回 200，body 为 `你好，Django！` 的 UTF-8 bytes，resolver callback 为 `tasks.views.home`；未经过真实网络栈。

### 学习者待验证

- [ ] 本机 VS Code 实际调用栈，尤其 StaticFilesHandler 是否出现在所选启动参数下。
- [ ] `/` 响应 content 的准确 bytes 和 Content-Length 由哪层补齐。
- [ ] `response.close()` 中 closer 与 `request_finished` receiver 的先后。
- [ ] HEAD 与 GET 的迭代差异、持久连接的 `close_connection` 状态。
- [ ] 断连时 `WSGIServer.handle_error()` 的实际日志级别。

## 下一讲

[第 04 讲：中间件洋葱、HttpRequest 与响应加工](04-middleware-request-response.md)。

展开本讲暂时 Step Over 的 `_middleware_chain`：`BaseHandler.load_middleware()` 如何构造洋葱，`process_view/process_template_response/process_exception` 为什么有各自顺序，短路如何发生，以及 Session/Auth/Message 如何给 request 增加能力而不互相越权。
