# 第 02 讲：runserver、自动重载与 WSGI 服务启动

## 目标与边界

本讲回答：第 01 讲的 `BaseCommand.execute()` 调用 `handle()` 后，开发服务器怎样完成检查、创建 WSGI 应用、绑定端口，并进入服务循环；自动重载为什么会制造父子进程。

- 基准：Python 3.12.16、Django 5.2.19；本机 Django 源码目录以 `python -c "import django; print(django.__file__)"` 的输出为准。
- 主线是同步 WSGI 开发服务器，不展开 ASGI、生产级 Gunicorn/uWSGI、静态文件查找算法。
- **本文已做**：静态读取本机 Django、Python 标准库和项目入口源码。
- **本文未做**：没有启动 `runserver`、占用端口或执行 VS Code 调试。断点栈是源码推导的预期，不是已运行的实验记录。
- **已运行核对**：使用本机 Python 3.12.16 初始化项目设置，确认 Django 5.2.19、`ManagementUtility().fetch_command('runserver')` 的实际类及 `--noreload` 参数解析；未创建 socket、子进程或数据库写入。
- 所有实验均不修改 Django 源码和业务文件；不要在生产环境照做。

## 一、架构位置与项目入口

把 C++ 游戏服里的“启动器 → reactor/listen loop → connection → protocol dispatcher”映射过来：

```text
manage.py / ManagementUtility                 启动器与命令分发
runserver.Command.handle/run/inner_run        服务配置与启动编排
autoreload                                    可选的进程监督与文件变更重启
get_internal_wsgi_application                 按配置找到协议应用入口
config.wsgi.application                       项目的 WSGI callable
basehttp.run + WSGIServer                     socket 监听与服务循环
WSGIRequestHandler + ServerHandler            HTTP 连接解析与 WSGI 适配
StaticFilesHandler                            开发期静态 URL 的可选前置包装
```

项目有两个相关入口，职责不同：

1. `manage.py:main()` 设置 `DJANGO_SETTINGS_MODULE=config.settings`，经管理命令框架启动开发服务器。
2. `config/wsgi.py` 同样设置设置模块，再执行 `application = get_wsgi_application()`；它是生产 WSGI 服务器也可直接导入的项目应用入口。

`config/settings.py` 中：

- `INSTALLED_APPS` 含 `django.contrib.staticfiles`，所以实际命令不是单纯的核心类；
- `WSGI_APPLICATION = 'config.wsgi.application'` 指明内部服务器要导入的应用；
- 当前 `DEBUG=True`，因此 staticfiles 默认会包装应用。

## 二、正常调用链

### 2.1 不启用自动重载

```text
manage.py:main()
  → execute_from_command_line()
  → ManagementUtility.execute()
  → BaseCommand.run_from_argv()（经 MRO；实际对象是 staticfiles.Command 实例）
  → core.runserver.Command.execute()
  → BaseCommand.execute()
      → self.check(...)                      第一次公共系统检查
      → staticfiles.Command.handle()         未覆写，进入核心实现
          → core.Command.handle()
              → 校验 DEBUG/ALLOWED_HOSTS、IPv6、addrport
              → core.Command.run()
                  → self.inner_run(None, **options)
                      → 再次系统检查 + check_migrations()
                      → staticfiles.Command.get_handler()
                          → core.Command.get_handler()
                              → get_internal_wsgi_application()
                              → import_string('config.wsgi.application')
                              → 导入 config.wsgi
                              → get_wsgi_application()
                              → django.setup(set_prefix=False)
                              → WSGIHandler()
                          → StaticFilesHandler(WSGIHandler实例)
                      → basehttp.run(addr, port, handler, ...)
                          → 构造 WSGIServer/动态线程服务类
                          → on_bind() 输出地址
                          → httpd.set_app(handler)
                          → httpd.serve_forever()
```

### 2.2 默认启用自动重载

```text
最初进程 P：handle() → run(use_reloader=True)
  → run_with_reloader(inner_run)
  → RUN_MAIN 不是 'true'
  → restart_with_reloader()
      → 新环境中写 RUN_MAIN=true
      → subprocess.run(原 Python 命令)
          子进程 C：重新执行 manage.py、命令分发和第一次系统检查
            → run_with_reloader()
            → RUN_MAIN == 'true'
            → get_reloader()
            → start_django(reloader, inner_run)
                → 新线程 django-main-thread 中运行 inner_run()
                → 当前主线程运行 reloader，等待文件变化
```

这里 P 是监督者，C 才真正启动监听服务；C 内还有 Django 主线程与请求处理线程之分。`RUN_MAIN` 是进程环境标记，不是 Django 设置项。

## 三、关键源码机制精读

### 3.1 `Command.handle()`：启动前的配置物化

模块：`django.core.management.commands.runserver`，类 `Command`。

【逐行精读】`handle()` 做三类事：

1. 若 `not settings.DEBUG and not settings.ALLOWED_HOSTS`，抛出 `CommandError`；开发服不会在生产式配置下接受任意 Host。
2. 将 `options` 中的 `use_ipv6`、`addrport` 解析为命令实例状态：`self.use_ipv6`、`self._raw_ipv6`、`self.addr`、`self.port`。
3. 最后调用 `self.run(**options)`，把监听地址设置与重载策略分开。

`naiveip_re` 接受端口或 `address:port`，分别捕获 IPv4、带方括号的 IPv6 和 FQDN。`self.addr` 最终为空时，默认是 `127.0.0.1`；`-6` 时为 `::1`。注意它只是一个地址/端口解析正则，不应拿它验证任意网络报文。

**对象状态与输入输出**：命令对象在一次进程中保存规范化后的监听配置；`handle()` 不返回响应，也没有创建 `HttpRequest`。这仍是“每进程一次”的启动阶段。

### 3.2 `Command.run()`：重载是分支，不是服务器的必备组成

【理解职责】源码只有两条路径：

```python
if use_reloader:
    autoreload.run_with_reloader(self.inner_run, **options)
else:
    self.inner_run(None, **options)
```

`--noreload` 的 argparse 定义是 `action='store_false', dest='use_reloader'`。因此加上参数后，`use_reloader=False`，直接在当前进程、当前线程调用 `inner_run()`。

**为什么调试优先 `--noreload`**：

- 不会多一层父子进程，避免“断点命中在监督者而不是服务进程”；
- 不会因为保存讲义或 Python 文件而重启进程、丢失断点现场；
- 默认自动重载时，实际 `inner_run()` 位于 `django-main-thread`，调用栈还多一层；
- 代价是修改 Python 代码后需手动停止、重新启动。

它不会关闭多线程请求处理；`--nothreading` 才是 `use_threading=False` 的开关。也不要把 `--noreload` 与 `--skip-checks` 混为一谈。

### 3.3 自动重载：父进程如何重启子进程

模块：`django.utils.autoreload`。

- `DJANGO_AUTORELOAD_ENV = 'RUN_MAIN'`。
- `restart_with_reloader()` 用 `{**os.environ, 'RUN_MAIN': 'true'}` 创建子环境，并通过 `get_child_arguments()` 重建 Python 参数；随后循环 `subprocess.run()`。
- 子进程返回码为 3 时再次启动，否则把返回码交给监督进程。
- `trigger_reload(filename)` 记录日志后 `sys.exit(3)`，这就是文件变化触发重启的协议。
- 子进程中 `get_reloader()` 优先尝试 Watchman，不可用时使用 `StatReloader`；后者按文件 mtime 轮询。
- `start_django()` 用 `check_errors()` 包住 `inner_run`，再放入名为 `django-main-thread` 的 daemon 线程。文件变化观察循环留在另一执行流。
- `check_errors()` 保存异常信息及出错文件；`inner_run()` 开头调用 `raise_last_exception()`，让开发期错误能在新进程中重新显示。

**边界**：`RUN_MAIN` 为 `'true'` 只标识自动重载的服务子进程，不应作为业务“是否主节点”的通用判断。P、C 都执行过命令入口和 `BaseCommand.execute()` 的公共检查，所以打印日志可能看似重复。

### 3.4 系统检查为何看起来执行两次

相关模块：`django.core.management.base` 与核心 `runserver`。

`BaseCommand.execute()` 默认因 `requires_system_checks='__all__'` 调用 `self.check(**self.get_check_kwargs(options))`。核心 `runserver.Command.get_check_kwargs()` 却返回 `{'tags': set()}`；空标签使注册检查被过滤掉。这一步仍进入检查框架，但通常没有实际检查项。

到 `inner_run()` 后，若未指定 `--skip-checks`，它显式调用 `super().get_check_kwargs(options)`，绕过核心 `runserver` 的空标签覆写，取得基类的 `{}`，再设置 `display_num_errors=True`，执行完整检查。源码注释说明：每次服务器 reload 都要显式验证。

检查注册中心是 `django.core.checks.registry.CheckRegistry`：

- 检查函数带 tags，返回错误/警告对象列表；
- `BaseCommand.check()` 汇总并按级别输出；严重问题阻止继续启动；
- `include_deployment_checks` 默认 `False`，普通 `runserver` 检查不等于生产部署安全审计。

随后 `inner_run()` **无条件**调用 `check_migrations()`，检查未应用迁移并给出提示，不自动执行迁移。最后关闭这次检查打开的数据库连接，避免把启动检查的连接状态直接带入服务阶段。

### 3.5 `inner_run()`：真正建立服务的编排点

【理解职责】按顺序完成：

1. 重抛自动重载捕获的上次异常；
2. 取 `use_threading` 与隐藏参数 `shutdown_message`；
3. 系统检查、迁移检查、关闭检查连接；
4. `handler = self.get_handler(...)`；
5. 调用 `basehttp.run()`，传入地址、端口、handler、IPv6、threading、`on_bind` 与 `server_cls`。

异常处理也有明确边界：

- 捕获绑定等 `OSError`，将 `EACCES/EADDRINUSE/EADDRNOTAVAIL` 转为简短错误，再 `os._exit(1)`；
- `KeyboardInterrupt` 输出可选关闭消息并 `sys.exit(0)`；
- `on_bind(server_port)` 在监听 socket 已绑定后打印实际端口。端口传 0 时，实际端口可能与原参数不同。

`os._exit()` 会绕过常规 Python 清理，这里是有意让可能处于线程中的启动失败立即结束进程，不宜在业务代码模仿。

### 3.6 staticfiles 如何通过继承扩展命令

模块：`django.contrib.staticfiles.management.commands.runserver.Command`，继承核心 `runserver.Command`。

它只扩展两个关键点：

- `add_arguments()` 在父类参数之外加入 `--nostatic` 与 `--insecure`；
- `get_handler()` 先取得父类 WSGI 应用，再在 `use_static_handler and (settings.DEBUG or insecure_serving)` 成立时返回 `StaticFilesHandler(handler)`。

这是典型的模板方法/装饰器组合：核心 `inner_run()` 不变，子类只替换“取 handler”这个步骤。

`django.contrib.staticfiles.handlers.StaticFilesHandler.__call__()` 对每次请求先调用 `_should_handle(get_path_info(environ))`：

- 路径在 `STATIC_URL` 下，进入自身 `WSGIHandler` 路径提供文件；
- 否则调用 `self.application(environ, start_response)`，转交原始 Django 应用。

因此 `/`、`/tasks/` 不是先被 staticfiles 当作文件处理；普通业务 URL 会继续进入下一讲的主 handler。

### 3.7 两个 WSGI 工厂不是一个层次

**`django.core.servers.basehttp.get_internal_wsgi_application()`**：

- 读取 `settings.WSGI_APPLICATION`；
- 有路径时用 `import_string(app_path)` 导入并返回对象；导入失败包装为 `ImproperlyConfigured`；
- 为 `None` 时回退到 `get_wsgi_application()`；
- 此配置主要服务 Django 内部 `runserver`，外部 WSGI 服务器通常直接配置 `config.wsgi:application`。

**`django.core.wsgi.get_wsgi_application()`**：

- 先执行 `django.setup(set_prefix=False)`；
- 返回 `WSGIHandler()`；
- `WSGIHandler.__init__()` 会经 `BaseHandler` 初始化并 `load_middleware()`。

当前项目不是回退路径：`get_internal_wsgi_application()` 导入 `config.wsgi.application`，而模块导入时已经调用过公共工厂。`set_prefix=False` 是因为脚本前缀应按每个 WSGI 请求确定，不是在项目 WSGI 初始化时一次性固定。

### 3.8 `basehttp.run()`、`WSGIServer` 与 `serve_forever()`

`django.core.servers.basehttp.run()` 并不自己写事件循环：

```text
若 threading=True：
  动态 type('WSGIServer', (socketserver.ThreadingMixIn, server_cls), {})
否则：httpd_cls = server_cls
  → httpd_cls((addr, port), WSGIRequestHandler, ipv6=ipv6)
  → on_bind(actual_port)
  → set_app(wsgi_handler)
  → serve_forever()
```

`WSGIServer` 继承 `wsgiref.simple_server.WSGIServer`，主要增加：

- `request_queue_size=10`；
- IPv6 address family 与地址复用配置；
- 对 broken pipe/连接重置只记 info，而不是完整错误栈。

`basehttp.py` 中还有 `ThreadedWSGIServer` 类，提供连接覆盖和请求收尾钩子；但 `run()` 的默认分支实际构造的是上述动态 `ThreadingMixIn + server_cls` 类型，**不要默认它就是 `ThreadedWSGIServer` 实例**。

Python 3.12 标准库 `socketserver.BaseServer.serve_forever()` 使用 selector，以 0.5 秒轮询 shutdown 标志；可读时 `_handle_request_noblock()`，继而 accept、校验并 `process_request()`。单线程直接处理；多线程 mixin 创建请求线程。它不是 Django 自己的 epoll/IOCP 网络引擎，也明确只供开发使用。

## 四、异常与关键边界

- 非法 `addrport`、IPv6 不可用、`DEBUG=False` 且 Host 白名单为空，均在进入循环前失败。
- 系统检查 warning 与 error 的后果不同；migration 检查主要是提醒，不是自动迁移。
- `--insecure` 只放宽 staticfiles 自动静态服务的 DEBUG 条件，不是“关闭 Django 安全机制”，更不是生产静态文件方案。
- 自动重载观察已加载 Python 模块、额外文件和 glob；不是任意文件系统事件总线。
- 开发服的多线程不等于每个请求新进程；ORM 连接具有执行上下文和线程约束，不能随意跨线程共享。
- 请求到达前已经完成 handler 和中间件链构造，不是每个请求重新执行 `django.setup()`。

## 五、VS Code 断点、调用栈与 Step Into 策略

先用如下启动参数，避免自动重载干扰。这里只给出待学习者执行的操作，不表示已创建或修改 VS Code 配置：

```text
program: ${workspaceFolder}/manage.py
args: runserver --noreload
console: integratedTerminal
```

| 顺序 | 断点（模块 + 符号，行号辅助） | 应观察变量/动作 |
| --- | --- | --- |
| 1 | `runserver.Command.handle()`，约 79 行 | `options['use_reloader']`；`self.__class__.__mro__` |
| 2 | `Command.run()`，约 112 行 | 确认走 `inner_run` 直连分支 |
| 3 | `Command.inner_run()`，约 121 行 | `threading`、检查前后连接状态 |
| 4 | staticfiles `Command.get_handler()`，约 26 行 | Step Over 父类前后比较 `handler` 类型 |
| 5 | `get_internal_wsgi_application()`，约 28 行 | `app_path`；Step Into `import_string` 可观察项目 wsgi 导入 |
| 6 | `django.core.wsgi.get_wsgi_application()` | `django.setup()` 已完成时为何可快速返回 |
| 7 | `basehttp.run()`，约 256 行 | `httpd_cls`、`httpd.server_address`、`wsgi_handler` |
| 8 | 标准库 `socketserver.BaseServer.serve_forever()` | 监听循环，不要在 selector 内频繁单步 |

预期无重载调用栈（省略 argparse、异常包装等中间帧）：

```text
manage.main
ManagementUtility.execute
BaseCommand.run_from_argv
core runserver.Command.execute    # 处理 no_color 后调用 super()
BaseCommand.execute
runserver.Command.handle
runserver.Command.run
runserver.Command.inner_run
basehttp.run
socketserver.BaseServer.serve_forever
```

**策略**：`handle/run/inner_run` 用 Step Over 建立层次；仅在 `get_handler()`、`get_internal_wsgi_application()`、`basehttp.run()` 第一次进入时 Step Into。进入 `import_string()` 后继续 Step Into 才能看到 `config.wsgi`；若直接跳过模块导入，只需观察返回对象。`serve_forever()` 设断后 Continue，等待请求，不要对 selector 循环逐语句跑。

默认重载的附加观察点：`autoreload.run_with_reloader()`、`restart_with_reloader()`、`start_django()`。记录 `os.getpid()`、`threading.current_thread().name`、`os.environ.get('RUN_MAIN')`。调试器附加子进程的能力依 VS Code 配置而定，因此主链学习首选 `--noreload`。

## 六、可复现实验（实验 A 已做只读核对，其余待学习者）

### 实验 A：只读确认实际命令类和参数

在 `python manage.py shell` 中执行；它初始化项目但不启动端口：

```python
from django.core.management import ManagementUtility
cmd = ManagementUtility(['manage.py', 'runserver']).fetch_command('runserver')
print(type(cmd), type(cmd).__mro__)
parser = cmd.create_parser('manage.py', 'runserver')
for raw in (['--noreload'], ['--nothreading'], ['--noreload', '127.0.0.1:0']):
    opts = parser.parse_args(raw)
    print(raw, opts.use_reloader, opts.use_threading, opts.addrport)
```

预期：实际类来自 staticfiles；参数只改变各自 option。编写时已用本机解释器核对命令类及 `--noreload 127.0.0.1:0` 的解析，未启动端口；其余参数组合请自行复现。

### 实验 B：只读观察重载分支，不创建子进程

在测试代码或临时 Python 会话中用 `unittest.mock.patch` 替换两个出口：

```python
from unittest.mock import patch
from django.core.management import ManagementUtility
cmd = ManagementUtility(['manage.py', 'runserver']).fetch_command('runserver')
with patch('django.utils.autoreload.run_with_reloader') as rw, \
     patch.object(cmd, 'inner_run') as ir:
    cmd.run(use_reloader=True)
    rw.assert_called_once()
    ir.assert_not_called()
with patch.object(cmd, 'inner_run') as ir:
    cmd.run(use_reloader=False)
    ir.assert_called_once()
```

这里没有 socket、没有子进程；只证明 `run()` 的分派。

### 实验 C：项目 WSGI 应用身份，不监听端口

```python
from django.conf import settings
from django.core.servers.basehttp import get_internal_wsgi_application
from config.wsgi import application
app = get_internal_wsgi_application()
print(settings.WSGI_APPLICATION, app is application, type(app))
```

只验证导入与对象复用；staticfiles 的包装要在断点或后续专项中单独确认。

## 七、常见误区

1. **“`runserver.handle()` 直接创建 socket。”** 错，中间还有 `run()`、检查、重载和 WSGI 应用构造。
2. **“看到两层检查就是代码执行重复 bug。”** 错，核心命令特意用空 tags 延迟完整检查到 `inner_run()`。
3. **“`RUN_MAIN=true` 的进程只是文件监视器。”** 错，它才是运行服务的子进程，内部同时有监视与 Django 主线程。
4. **“`--noreload` 会关闭请求线程。”** 错，它只关闭自动重启。
5. **“`config.wsgi.application` 与 `get_internal_wsgi_application()` 是竞争实现。”** 错，后者按配置找到前者，公共工厂则创建底层 handler。
6. **“staticfiles 子类会另写一套服务器。”** 错，它只扩展参数和 handler 包装。
7. **“默认线程服务一定是 `ThreadedWSGIServer`。”** 错，`run()` 动态组合 mixin 与 `server_cls`。
8. **“开发服能用于压力测试或生产。”** 错，源码模块顶部明确禁止生产使用。

## 八、熟练使用清单

- [ ] 能不看图画出 `handle → run → inner_run → get_handler → basehttp.run → serve_forever`。
- [ ] 能解释当前项目实际命令类的 MRO 及 staticfiles 包装条件。
- [ ] 能区分父子进程、Django 主线程、请求线程。
- [ ] 能说明 `RUN_MAIN` 和退出码 3 如何组成重启协议。
- [ ] 能解释完整系统检查、迁移检查、部署检查的差异。
- [ ] 能区分内部 WSGI 定位器、公共 WSGI 工厂和项目 `application`。
- [ ] 能解释 `serve_forever()` 属于标准库而非 Django 自研 reactor。
- [ ] 源码调试时主动使用 `--noreload`，需要观察并发时再单独启用 threading。

## 九、自测与独立任务

### 自测

1. 为什么核心 `runserver.get_check_kwargs()` 返回空 tags，而 `inner_run()` 又调用 `super()`？
2. 自动重载的父进程是否调用 `inner_run()`？子进程的哪个线程调用？
3. `get_wsgi_application()` 为什么使用 `set_prefix=False`？
4. `StaticFilesHandler` 为什么不会截获 `/tasks/`？
5. 端口绑定失败与请求视图异常分别位于哪一层，为什么不能同样处理？

### 独立任务

不修改任何源码，写一个临时脚本，用 mock 验证 `basehttp.run()` 的 `threading=True/False` 两类 `httpd_cls` 的基类差异；替换 `serve_forever()` 避免阻塞。随后把结论与本讲动态类型说明对照。再列出启动一次默认 runserver 时，哪些步骤在父进程执行、哪些只在子进程执行，并用断点验证。

## 十、验证记录、待验证与下一讲

### 编写时已执行

- 读取并交叉核对：`runserver.py`（核心/staticfiles）、`basehttp.py`、`autoreload.py`、`core/wsgi.py`、`handlers/wsgi.py`、`management/base.py`、`checks/registry.py`、staticfiles `handlers.py`。
- 读取 Python 3.12 的 `wsgiref.simple_server` 与 `socketserver`，确认 WSGI app 保存和 `serve_forever()` 的真实位置。
- 读取项目 `manage.py`、`config/settings.py`、`config/wsgi.py`、`config/urls.py`、`tasks/views.py` 和 `tasks/urls.py`。
- 使用本机 Python 3.12.16 做只读运行核对：Django 5.2.19、staticfiles runserver 命令类、`--noreload` 得到 `use_reloader=False` 且默认 `use_threading=True`；未调用 `run()` 或监听端口。

### 学习者待验证

- [ ] `--noreload` 下上述断点栈、实际命令 MRO 与 handler 包装类型。
- [ ] 默认重载下 P/C 的 PID、`RUN_MAIN` 和线程名；保存一个自己拥有的临时 Python 实验文件观察重启，不修改 Django。
- [ ] `StatReloader` 或 Watchman 在本机的实际选择；不要仅凭静态代码认定。
- [ ] `addrport='127.0.0.1:0'` 时 `on_bind()` 收到的实际端口。

## 下一讲

[第 03 讲：一次 HTTP 请求的完整 WSGI 生命周期](03-request-lifecycle.md)。

从已经放入 `httpd` 的 WSGI callable 出发，跟踪 `WSGIRequestHandler.handle_one_request()` 到 `WSGIHandler.__call__()`、`WSGIRequest`、`get_response()`，直至响应内容迭代、`response.close()` 和当前项目 `/ → tasks.views.home`。
