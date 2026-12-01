# 第 04 讲：中间件洋葱、HttpRequest 与响应加工

## 目标与边界

本讲把第 03 讲暂时跳过的 `_middleware_chain` 展开：它在何时、按什么顺序创建；请求、视图、异常和模板响应各走什么路径；`request.GET/POST/session/user/_messages` 从哪里来。

- 环境：Python 3.12.16、Django 5.2.19；符号均按本机源码核对。
- 主线是同步 WSGI；异步只解释 `adapt_method_mode()` 的必要性，不展开 ASGI 调度。
- CSRF、登录装饰器、Session 后端与模板引擎只讲到接口边界，后续专题深入。
- **已执行**：静态读取中间件核心、项目配置、Session/Auth/Message 及相关请求/异常源码。
- **未执行**：没有运行 VS Code 或发送真实网络 HTTP 请求。
- **已运行核对**：只读执行 QueryDict、实验 C 的内存中间件 mock，以及在**测试库环境、默认 `testserver` host** 下用 Test Client 请求 `/tasks/`；正常/短路 trace 与文中一致，Test Client 得到 200、`SimpleLazyObject`、session/message 属性和 `task_list`。未修改开发数据库数据。

## 一、架构位置与项目入口

`config/settings.py` 的 `MIDDLEWARE` 从外到内为：

```text
0 SecurityMiddleware
1 SessionMiddleware
2 CommonMiddleware
3 CsrfViewMiddleware
4 AuthenticationMiddleware
5 MessageMiddleware
6 XFrameOptionsMiddleware
```

项目视图 `tasks.views.task_list()` 直接读取 `request.GET` 与 `request.user.is_authenticated`；`task_create()` 还调用 `messages.success(request, ...)`。这些能力不是 `WSGIRequest.__init__()` 自动完成的，而是数据结构与中间件共同提供的。

```text
WSGIHandler.__init__()
  → BaseHandler.load_middleware()
      创建中间件实例、视图钩子列表、最终 _middleware_chain
每请求 WSGIHandler.__call__()
  → BaseHandler.get_response()
      → _middleware_chain(request)
          外层 process_request / __call__ 前半段
            ...
              内层 process_request / __call__ 前半段
                BaseHandler._get_response
                  → resolve_request
                  → process_view 钩子
                  → view
                  → process_template_response 钩子（若支持）
              内层 process_response / __call__ 后半段
            ...
          外层 process_response / __call__ 后半段
```

这像嵌套作用域或 C++ RAII 栈：先进入者后退出；但与 RAII 不同，钩子注册顺序不是简单地全部反转，异常也可能在内层被转成 response。

## 二、正常调用链与洋葱结构

### 2.1 启动期：构造一次，不是每请求 import 一次

模块：`django.core.handlers.base.BaseHandler.load_middleware()`。

核心输入：`settings.MIDDLEWARE` 的点分路径、`is_async`（WSGI 默认 False）。

核心输出/状态：

- `self._view_middleware=[]`
- `self._template_response_middleware=[]`
- `self._exception_middleware=[]`
- `self._middleware_chain=最终 callable`

算法先令：

```text
get_response = self._get_response
handler = convert_exception_to_response(get_response)
handler_is_async = False
```

再对 `reversed(settings.MIDDLEWARE)` 逐项：

1. `import_string(middleware_path)` 得到类或工厂；
2. 读取 `sync_capable`（默认 True）、`async_capable`（默认 False）；
3. 选择与当前 handler 匹配的同步/异步模式，必要时 `adapt_method_mode()` 包装下一层；
4. `mw_instance = middleware(adapted_handler)`，构造时保存下一层；
5. 若工厂抛 `MiddlewareNotUsed`，跳过它；若返回 None，抛 `ImproperlyConfigured`；
6. 收集三种特殊钩子；
7. `handler = convert_exception_to_response(mw_instance)`，再进入更外层。

只有全部完成后才赋 `_middleware_chain`，它同时充当初始化完成标志。

### 2.2 为什么逆序构造却正序进入

用最简单的 `A、B` 表示：

```text
settings.MIDDLEWARE = [A, B]
核心 _get_response 已包装为 E(core)

先构造 B：handler = E(B(adapted_core))
再构造 A：handler = E(A(adapted_B_chain))
```

请求时：

```text
A.__call__ 前半
  B.__call__ 前半
    _get_response / view
  B.__call__ 后半
A.__call__ 后半
```

`convert_exception_to_response` 的 `inner()` 额外存在于核心和每层之外，因此上图 E 是异常转换边界，不是业务中间件的一种 process 方法。

### 2.3 传统 `MiddlewareMixin` 的实际短路写法

项目 Session/Auth/Message 等都继承 `django.utils.deprecation.MiddlewareMixin`。其同步 `__call__()`：

```text
response = None
若有 process_request：
    response = self.process_request(request)
response = response or self.get_response(request)
若有 process_response：
    response = self.process_response(request, response)
return response
```

所以 `process_request()` 返回 truthy response 时，不再调用下一层，但仍执行**本层** `process_response()`；随后向外返回，外层 response 钩子也执行。更内层中间件和视图根本没有运行。

**易错点**：短路用的是 `response or ...`，不是只判断 `is None`。中间件应返回 response 或 None，不应返回其他假值来“试试”。

纯新式中间件通常自己实现：

```python
def __call__(self, request):
    # request 前逻辑
    response = self.get_response(request)
    # response 后逻辑
    return response
```

是否短路由是否调用 `get_response` 决定，不依赖存在名为 `process_request` 的方法。

## 三、三类专用钩子的顺序

### 3.1 `process_view`：视图已解析、尚未调用

`load_middleware()` 对每项：

```python
self._view_middleware.insert(0, adapted_process_view)
```

因为外层循环本身是逆序，`insert(0)` 后最终 `_view_middleware` 又恢复为配置正序。

`_get_response()` 先：

```text
callback, callback_args, callback_kwargs = resolve_request(request)
for middleware_method in _view_middleware:
    response = middleware_method(request, callback, callback_args, callback_kwargs)
    if response: break
只有 response is None 才调用 view
```

钩子的输入已经包括 view callable 与 URL 捕获参数，因此能做 CSRF 检查、统一登录要求、按视图元数据做权限判断。

短路后：目标 view 不执行，但不跳过 `_template_response_middleware` 处理（若返回对象支持 render），也不跳过外层 response 阶段。当前项目的 `CsrfViewMiddleware` 提供 `process_view`，但本讲不展开 token 算法。

### 3.2 `process_exception`：从近到远，首个 response 胜出

注册时：

```python
self._exception_middleware.append(
    self.adapt_method_mode(False, mw_instance.process_exception)
)
```

逆序遍历 + append，使列表呈**配置逆序**。`_get_response()` 捕获 view 异常时调用：

```text
for middleware_method in _exception_middleware:
    response = middleware_method(request, exception)
    if response: return response
return None
```

所以是“离 view 更近的先处理”。若全部返回 None，异常重抛，由围绕 callable 的 `convert_exception_to_response` 转成标准错误 response。模板 `render()` 抛异常时也进入 `process_exception_by_middleware()`。

**边界**：普通中间件 `__call__/process_request/process_response` 中的异常，不经过 `_get_response()` 里这一个 view try/except；但它们仍处于不同层的 `convert_exception_to_response` 边界中。不能笼统说“process_exception 能截获所有中间件异常”。

### 3.3 `process_template_response`：配置逆序

注册时 append，因此配置 `[A, B]` 的该钩子按 `[B, A]` 执行，和 response 退出方向一致。

仅当：

```python
hasattr(response, 'render') and callable(response.render)
```

时执行。`django.shortcuts.render()` 返回普通 `HttpResponse`，不会走这组钩子；`TemplateResponse` 才会。

每个钩子必须返回 response，随后立即 `check_response()` 防止 None；全部钩子完成后统一 `response.render()`。如果 render 抛异常，先尝试 exception 钩子，仍无法处理再向外转换。

### 3.4 顺序速查

配置 `A, B, C`（A 最外）时：

| 阶段 | 常见顺序 |
| --- | --- |
| request 进入 / `__call__` 前半 | A → B → C |
| `process_view` | A → B → C |
| view | 一个 |
| `process_template_response` | C → B → A（仅实现的层） |
| response 返回 / `__call__` 后半 | C → B → A |
| `process_exception`（view/render 内异常） | C → B → A，首个 truthy response 停止 |

此表描述 `_get_response` 的列表顺序；外层异常转换和实际调用栈还受各层 `get_response` 调用方式影响。

## 四、`adapt_method_mode()`：同步与异步之间的适配器

模块：`django.core.handlers.base.BaseHandler.adapt_method_mode()`。

输入：`is_async` 目标模式、`method`、可选 `method_is_async`、`debug/name` 日志参数。

行为：

- 目标是同步而 method 是 coroutine function：`async_to_sync(method)`；
- 目标是异步而 method 是同步函数：`sync_to_async(method, thread_sensitive=True)`；
- 模式相同则原样返回；
- `method_is_async` 未显式给出时用 `iscoroutinefunction()` 检测。

`load_middleware()` 的决定规则：同步 handler 遇到 sync-capable 中间件就保持同步；否则必须选择 async-capable 模式，并把下一层适配过去。两种 capable 都为 False 会直接 `RuntimeError`。

**设计原因**：中间件可组合性要求“上一层看到的 callable 类型”一致；不能让每层自己猜下一层是 coroutine 还是普通函数。适配发生在启动期，避免每请求重复判断和包装。

**边界**：同步视图在异步链、异步视图在同步 `_get_response()` 中还可能各有一次执行模式转换；这不是零成本，也不是给 CPU 密集任务自动加速。当前 WSGI 主线是同步，中间件钩子一般无需包装。

## 五、请求对象的状态与多值语义

### 5.1 `HttpRequest` 与 `WSGIRequest` 的分工

`django.http.request.HttpRequest` 定义通用接口；`django.core.handlers.wsgi.WSGIRequest` 从 environ 初始化实际对象。

常用属性归类：

| 属性 | 来源/时刻 |
| --- | --- |
| `method/path/path_info/META/environ` | WSGIRequest 构造时 |
| `content_type/content_params/encoding` | 构造时按 Content-Type 解析 |
| `_stream/_read_started` | body 流及读取状态 |
| `GET/COOKIES` | cached property，首次访问时解析 |
| `POST/FILES` | 首次访问时按 POST content type 解析 |
| `headers` | 从 META 归一化的只读、大小写不敏感映射 |
| `resolver_match` | 路由成功后由 `resolve_request()` 写入 |
| `session/user/_messages` | 对应中间件请求阶段写入 |

不要把 request 当“纯粹不可变 DTO”：它有明确的逐步物化状态，中间件正是通过挂载属性和触发懒求值参与生命周期。

### 5.2 `QueryDict` 是 MultiValueDict，不是普通 dict

`django.http.request.QueryDict` 构造时：

- 使用 `urllib.parse.parse_qsl()`；
- `keep_blank_values=True`，所以 `empty=` 保留空字符串；
- 按 encoding 解码；
- 受 `DATA_UPLOAD_MAX_NUMBER_FIELDS` 限制，超限时转抛 `TooManyFieldsSent`；
- 对相同 key 使用 `appendlist()` 保存多个值；
- 默认 `mutable=False`，直接赋值会 `AttributeError`。

继承自 `MultiValueDict` 的关键行为：

```text
q['tag'] / q.get('tag')       最后一个值
q.getlist('tag')              全部值的新列表
q.lists()                     每个 key 及其值列表
q.copy()                      返回可变 QueryDict
q.urlencode()                 按所有键值重新编码
```

项目 `task_list()` 的 `request.GET.get('status')` 对重复 status 只取最后一个。它自己规定 `done/todo` 语义，不是 QueryDict 自动识别枚举。

### 5.3 body 与 POST 的边界

- `request.body` 首次读取会缓存 `_body`，之后将 `_stream` 换成 `BytesIO`；数据量受 `DATA_UPLOAD_MAX_MEMORY_SIZE` 控制。
- 已直接读取 stream 且无 `_body` 缓存时，再访问 body 可能 `RawPostDataException`。
- `POST` 只对表单 content type 自动建参数字典；JSON body 不会自动出现在 `request.POST`。
- 上传解析后不能再改 upload handlers；`request.close()` 关闭已解析上传文件。
- 过多字段/文件、过大 body 等可转为 400，而不是静默截断。

**实践规则**：需要读取 body 的中间件必须清楚它对后续解析的影响；不要为了“调试打印”无条件读所有请求体。

## 六、Session、Auth、Message 的职责边界

### 6.1 `SessionMiddleware`：安装 store，保存与 cookie 生命周期

模块：`django.contrib.sessions.middleware.SessionMiddleware`。

初始化时导入 `settings.SESSION_ENGINE`，保存 `self.SessionStore`。

请求阶段：

```python
session_key = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
request.session = self.SessionStore(session_key)
```

它只创建/绑定 store，不代表这里一定完成所有后端读取。业务通过 mapping 接口访问 session，惰性细节由后端负责。

响应阶段读取 `accessed/modified/is_empty()`：

- cookie 存在而 session 已空：删除 cookie；
- 修改过或 `SESSION_SAVE_EVERY_REQUEST` 且非空：计算过期策略；
- **仅 `response.status_code < 500`** 时保存 session 并设置 cookie；
- 若 session 被访问过，设置 `Vary: Cookie`，避免共享缓存把用户特定响应错发给他人；
- `UpdateError` 转成 `SessionInterrupted`，处理并发请求使 session 消失的情况。

SessionMiddleware 不负责判断用户是否登录；它提供的是通用会话状态容器。

### 6.2 `AuthenticationMiddleware`：懒用户，不是每次必查库

模块：`django.contrib.auth.middleware.AuthenticationMiddleware`。

请求阶段先检查 `request.session` 是否存在，否则抛 `ImproperlyConfigured` 并明确提示 SessionMiddleware 必须在前。然后：

```python
request.user = SimpleLazyObject(lambda: get_user(request))
request.auser = partial(auser, request)
```

同步 `get_user(request)` 在 `django.contrib.auth.middleware` 中按 `request._cached_user` 缓存，首次需要真实用户时调用 `django.contrib.auth.get_user()`：

- 从 session 取 user id 与认证 backend；
- backend 在 `AUTHENTICATION_BACKENDS` 中才加载并 `get_user(user_id)`；
- 校验 session auth hash；
- 无有效用户时得到 `AnonymousUser`。

`task_list()` 只有 `mine == '1'` 时才访问 `request.user.is_authenticated`。这意味着中间件安装对象不等于无条件 SQL；是否求值取决于代码路径。

`request.user` 不是“每次自动重新认证账号密码”，也不是对象级授权框架。登录后的 session 写入在 `django.contrib.auth.login()`，权限判断另有体系。

### 6.3 `MessageMiddleware`：一次性消息的存储协调

模块：`django.contrib.messages.middleware.MessageMiddleware`。

- 请求阶段：`request._messages = default_storage(request)`；
- `messages.success(request, ...)` 通过该 storage 添加消息；
- 响应阶段：`unstored_messages = request._messages.update(response)`，让 cookie/session 等后端保存未持久化消息；
- 若仍有未存储消息且 `DEBUG=True`，抛 `ValueError`；
- 若外层短路导致本请求没有 `_messages`，直接跳过，不假设属性一定存在。

消息中间件不负责在 HTML 中显示消息。模板通过 `django.contrib.messages.context_processors.messages` 暴露上下文，是否迭代和怎样渲染由模板决定。

### 6.4 当前项目的依赖顺序

```text
SessionMiddleware
  ↓ 提供 request.session
AuthenticationMiddleware
  ↓ 提供懒 request.user / request.auser
MessageMiddleware
  ↓ 提供 request._messages，存储可能依赖 session/cookie
```

调整 MIDDLEWARE 不是任意排序题。删除中间件后，视图和 context processor 可能分别失败；系统检查也不替代阅读具体依赖。

## 七、异常、短路与 DEBUG 非泄漏配置

### 7.1 两种“异常处理”要分开

1. `process_exception`：业务中间件有机会把 view/render 异常替换为自定义 response；无人处理则重抛。
2. `convert_exception_to_response`：框架在每层 callable 外包统一异常边界，最终调用 `response_for_exception()` 生成标准 4xx/500。

内层一旦把异常换成 response，外层看到的是正常返回，不再看到原异常。这解释了为什么某些日志/监控中间件可能收不到异常，却能观察 500 状态。

### 7.2 短路不等于跳过所有收尾

- request 阶段短路：内层 request、路由/view 不执行；本层与外层 response 仍执行。
- `process_view` 短路：路由已执行、view 未执行；模板响应钩子仍按返回类型处理；外层 response 执行。
- exception 钩子返回 response：后续更近/更远 exception 钩子不再执行，回到 response 路径。
- response close：属于更外层 WSGI 生命周期，异常转 response 后仍会执行；若连 response 都无法生成，则由服务器错误路径处理。

### 7.3 `DEBUG=True` 不是可公开的开发开关

当前项目 `DEBUG=True`，只适合受控本地学习。技术错误页能暴露源码、调用栈、局部变量、设置和请求数据。

`django.views.debug.SafeExceptionReporterFilter` 的 `is_active()` 返回 `settings.DEBUG is False`；也就是说默认敏感信息过滤便利面向生产错误报告，**不能据此认为 DEBUG 页已安全脱敏**。生产错误响应也应避免回显内部细节，并配合敏感变量/参数标注、日志访问控制。

不要把生产 `ALLOWED_HOSTS=['*']` 当作 DEBUG 页的授权机制；Host 校验与调试信息泄露是不同问题。DEBUG 不应在不可信网络可达的生产环境开启。

## 八、VS Code 断点、调用栈与 Step Into 策略

启动 `runserver --noreload`，先调试 `/tasks/`（只读 GET，但可能查询任务数据库）。

| 顺序 | 模块 + 符号 | 观察重点 |
| --- | --- | --- |
| 1 | `WSGIHandler.__init__()` / `BaseHandler.load_middleware()`，约 26 行 | reversed 路径、`handler` 包装层次、三个列表 |
| 2 | `BaseHandler.adapt_method_mode()` | `is_async/method_is_async`；同步主链应大多原样返回 |
| 3 | `MiddlewareMixin.__call__()` | `self` 实际类、`response or self.get_response` 的短路点 |
| 4 | `SessionMiddleware.process_request/process_response` | session key、accessed/modified、Set-Cookie/Vary |
| 5 | `AuthenticationMiddleware.process_request` | `SimpleLazyObject` 包装前后，不急于展开求值 |
| 6 | `BaseHandler._get_response()`，约 174 行 | `callback/callback_kwargs`、三个阶段的 response |
| 7 | `CsrfViewMiddleware.process_view()` | GET 的返回值；只观察边界，不展开算法 |
| 8 | `BaseHandler.process_exception_by_middleware()` | 列表顺序和首个 response；正常请求不会命中 |
| 9 | `MessageMiddleware.process_request/process_response` | `_messages`、unstored_messages |
| 10 | 项目 `tasks.views.task_list()` | `request.GET`、user 是否求值、最终 response 类型 |

典型请求栈（正常进入视图）：

```text
BaseHandler.get_response
convert_exception_to_response.inner       最外异常边界
Security/MiddlewareMixin 或新式 __call__
convert_exception_to_response.inner
SessionMiddleware.__call__
...
CsrfViewMiddleware.__call__
AuthenticationMiddleware.__call__
MessageMiddleware.__call__
XFrameOptionsMiddleware.__call__
convert_exception_to_response.inner       核心外层
BaseHandler._get_response
tasks.views.task_list
```

实际帧会随 middleware 类是否使用 `MiddlewareMixin`、asgiref 包装和调试器隐藏帧而变化，应以本机调用栈为准。

**Step Into 策略**：

1. 启动期在 `load_middleware()` 中只跟一项外层和一项最内层，理解逆序后其余 Step Over。
2. 请求期在 `_middleware_chain(request)` Step Into 一次，随后利用“调用栈”选择帧，不必每层逐语句进入。
3. `request.user` 在变量窗口展开可能触发懒求值和数据库查询；先记录 `__dict__`，需要观察求值时再主动 Step Into `middleware.get_user()`。
4. 观察顺序时给 `process_request/process_response/process_view` 设断点，比 print 修改源码安全。
5. `process_exception` 必须配合受控异常测试；不要在正常 200 请求里声称验证了它。

## 九、可复现实验（A～C 已做只读核对，可独立复现）

### 实验 A：纯 Python QueryDict，无项目写入

```python
from django.http import QueryDict
q = QueryDict('tag=a&tag=b&empty=')
print(q.get('tag'), q.getlist('tag'), q['empty'], q._mutable)
try:
    q['tag'] = 'c'
except AttributeError as exc:
    print(type(exc).__name__)
mutable = q.copy()
mutable.appendlist('tag', 'c')
print(mutable.getlist('tag'), mutable.urlencode())
```

这可在 `python manage.py shell` 中执行；预期最后值为 b、全部值为 a/b、空值保留、copy 可变。

### 实验 B：Test Client 观察请求上安装的能力

```python
from django.test import Client
r = Client().get('/tasks/?status=todo&mine=0')  # 默认 host 为 testserver
request = r.wsgi_request
print(r.status_code)
print(request.GET.get('status'), request.GET.getlist('status'))
print(type(request.session), type(request.user), hasattr(request, '_messages'))
print(request.resolver_match.url_name)
```

`mine=0` 让项目视图无需读取 user 做过滤；但模板 context processor 是否求值 user 要单独观察，不能由此推断全请求零用户求值。

此实验须在**已迁移数据库的 TestCase / 测试库环境**中运行（例如在测试数据库已初始化的会话或 `manage.py test` 内），不要直接在裸 `manage.py shell` 中执行：

- 裸 shell 中 `ALLOWED_HOSTS=[]` 且未调用 `setup_test_environment()`，Test Client 的默认 host `testserver` 会被 `CommonMiddleware` 拒绝，先返回 400，`request.user` 甚至不存在；
- 即便放宽 host 校验，当前 checkout 没有迁移过的 `db.sqlite3`，而 `task_list()` 的 `Paginator(tasks, 2).get_page()` 会强制 `QuerySet.count()` 触发 SQL，此时会抛 `OperationalError`（`unable to open database file` 或 `no such table: tasks_task`，取决于 SQLite 文件是否已存在）。

因此示例中不传自定义 `HTTP_HOST`：测试环境会把 `ALLOWED_HOSTS` 设为 `['testserver']`，自定义 host（如 `127.0.0.1`）会先被 400 拒绝。

在测试库环境、默认 `testserver` host 下，编写时用 Test Client 只读执行得到 200、QueryDict 值 `todo`、session/message 属性及 `url_name='task_list'`；测试库由测试运行器创建和销毁，未修改开发数据库数据。

### 实验 C：用 mock 验证中间件顺序和短路

在已初始化 Django 的临时测试会话中执行。这里 mock 掉按字符串导入工厂的动作，不修改设置文件，也不触碰真实项目中间件：

```python
from unittest.mock import patch
from django.core.handlers.base import BaseHandler
from django.http import HttpResponse
from django.test import RequestFactory, override_settings

trace = []
def make_marker(label, short=False):
    def factory(get_response):
        def middleware(request):
            trace.append(label + ':in')
            response = HttpResponse(label) if short else get_response(request)
            trace.append(label + ':out')
            return response
        return middleware
    return factory

def core(request):
    trace.append('view-core')
    return HttpResponse('ok')

def build(factories):
    handler = BaseHandler()
    handler._get_response = core
    paths = list(factories)
    with override_settings(MIDDLEWARE=paths), patch(
        'django.core.handlers.base.import_string', side_effect=factories.__getitem__
    ):
        handler.load_middleware()
    return handler

factories = {'lab.a': make_marker('A'), 'lab.b': make_marker('B')}
r = build(factories)._middleware_chain(RequestFactory().get('/'))
print(trace, r.content)
trace.clear()
factories['lab.a'] = make_marker('A', short=True)
r = build(factories)._middleware_chain(RequestFactory().get('/'))
print(trace, r.content)
```

预期第一次 trace 为 `A:in, B:in, view-core, B:out, A:out`，第二次只有 `A:in, A:out`，且 B 与核心未运行。第二次响应仍穿过最外异常转换边界，但没有调用下一层中间件。

## 十、常见误区

1. **“MIDDLEWARE 配置顺序就是构造顺序。”** 配置是进入顺序；构造使用 reversed。
2. **“所有 process_* 都同方向。”** view 正序，template_response/exception 逆序。
3. **“process_request 返回 response 后所有 response 钩子都跳过。”** 本层和外层仍会执行。
4. **“process_view 在路由之前。”** 它拿到 callback 与 kwargs，显然已经解析。
5. **“process_exception 能截获任意层的任意异常。”** 它位于 `_get_response` 特定 try/except 内。
6. **“request.GET 是普通 dict。”** 它是不可变多值 QueryDict，默认 get 取最后值。
7. **“request.POST 包含任何 JSON 字段。”** 不自动解析 JSON。
8. **“AuthMiddleware 一运行就查用户表。”** request.user 是 SimpleLazyObject。
9. **“SessionMiddleware 就是认证。”** 它只提供会话存储。
10. **“MessageMiddleware 自动渲染消息。”** 它负责存储更新，显示在模板。
11. **“DEBUG 错误页自动把敏感信息都过滤。”** 默认 filter 在 DEBUG 下不激活，绝不可公开暴露。
12. **“同步异步适配意味着可以随意混写且无成本。”** 包装涉及执行上下文和线程切换。

## 十一、熟练使用清单

- [ ] 能画出配置 `[A,B,C]` 的请求进入和响应退出顺序。
- [ ] 能解释 `_view_middleware.insert(0)` 与其他两个 append 的方向差异。
- [ ] 能指出 `_middleware_chain` 创建时机、异常包装位置和初始化完成标志。
- [ ] 能解释同步/异步适配器的输入输出及 `thread_sensitive=True` 的基本目的。
- [ ] 能区分 request 短路、process_view 短路、exception 替换三种路径。
- [ ] 能正确使用 `GET.get()` 与 `getlist()`，并处理不可变 QueryDict。
- [ ] 能解释 body/POST/FILES 的懒解析和流读取约束。
- [ ] 能说明 Session/Auth/Message 的属性、响应阶段职责与依赖顺序。
- [ ] 生产配置中 DEBUG 关闭，并独立限制日志和错误报告中的敏感信息。

## 十二、自测与独立任务

### 自测

1. 为什么 `_view_middleware` 用 insert(0)，而 exception 列表用 append？
2. 为什么 view 异常转换成 response 后，外层监控中间件可能只观察到 500 状态？
3. `task_list()` 中 `mine=1` 与 `mine=0` 对 request.user 求值有何不同？模板阶段还需考虑什么？
4. SessionMiddleware 为什么给访问过 session 的响应加 `Vary: Cookie`？
5. 为什么 process_view 返回普通 HttpResponse 不触发 process_template_response？

### 独立任务

在**临时测试模块**定义 A/B/C 三个新式中间件，记录 `in/out`，分别实现 `process_view/process_template_response/process_exception`；用 `override_settings` 和局部 URLconf/测试视图验证：

1. 正常 response 的完整顺序；
2. B 请求阶段短路；
3. B 的 process_view 短路；
4. view 抛异常且 B 的 process_exception 返回 response；
5. TemplateResponse 与 `render()` 快捷函数的差异。

测试只使用 RequestFactory/Test Client 与测试数据库。记录真实调用栈，指出哪些结论由源码证明、哪些由运行证明。

## 十三、验证记录、待验证与下一讲

### 编写时已执行

- 静态读取 `django.core.handlers.base`、`django.core.handlers.exception`、`django.utils.deprecation`、`django.http.request`、`django.utils.datastructures`。
- 静态读取 Session/Auth/Message middleware、`django.contrib.auth.get_user()` 的相关实现。
- 读取项目 `config/settings.py` 与 `tasks/views.py`，将中间件职责对应当前路由和视图。
- 用本机 Python 做无写入运行核对：QueryDict、实验 C 正常与 A 短路 trace；在测试库环境、默认 `testserver` host 下，Test Client 只读 GET `/tasks/` 返回 200，并安装 session、SimpleLazyObject user、messages 与 `task_list` 路由元数据。裸 shell 中该请求先因 `ALLOWED_HOSTS` 返回 400，放宽 host 后因 `Paginator.count()` 的 SQL 抛 `OperationalError`；没有构造真实网络请求。

### 学习者待验证

- [ ] 本机七个中间件的实例创建顺序、capability 标志和最终链结构。
- [ ] `/tasks/` 上 request.user 的实际求值时机与 SQL，不仅看视图局部代码。
- [ ] 本讲临时中间件实验的正常、短路、异常、TemplateResponse 四种 trace。
- [ ] Session 保存、Set-Cookie 和 Vary 在不同响应状态下的差异。
- [ ] DEBUG 技术页与生产错误报告过滤边界，不在公开环境做泄露性实验。

## 下一讲

[第 05 讲：URL 匹配、路径转换与反向解析](05-url-routing.md)。

进入 `_get_response()` 的第一步 `resolve_request()`：从 `path()` 和 `include()` 建对象开始，精读 `RoutePattern/URLPattern/URLResolver.resolve()`、converter、`request.resolver_match`、namespace、缓存与 `reverse()`，再解释当前项目每条任务的 URL 如何被选择。
