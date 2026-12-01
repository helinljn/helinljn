# 第 01 讲：从 manage.py 到 Django 应用初始化

> 上一讲：[Django 总体架构地图](00-architecture-map.md)  
> 源码基准：Python 3.12.16、Django 5.2.19。  
> 本讲源码：`core/management`、`conf`、`apps`、`utils/functional.py`。

## 1. 本课目标与边界

执行：

```bash
python manage.py runserver --noreload
```

在进入网络监听之前，需要弄清：

1. `manage.py` 怎样选择 `config.settings`？
2. 为什么 `django.conf.settings` 不是项目的 settings 模块？
3. 字符串 `"runserver"` 怎样变成可执行命令对象？
4. `django.setup()` 怎样初始化日志、脚本前缀和应用注册表？
5. `"tasks"` 为什么最终变成 `TasksConfig`？
6. `BaseCommand` 怎样把公共执行流程交给 `handle()`？

本讲完成管理命令分发和应用初始化。socket、WSGI handler、自动重载父子进程在[第 02 讲](02-runserver-wsgi.md)展开；模型元类在[第 07 讲](07-model-metaclass-fields.md)展开。

## 2. 架构位置：进程启动时的显式组装

Django 没有让一个包导入操作隐式完成全部 Web 初始化，而是分离：

```text
Python 导入 Django 模块
  ≠ 加载项目配置
  ≠ 填充应用注册表
  ≠ 创建 WSGI handler
  ≠ 开始监听端口
```

这让管理命令、WSGI/ASGI、测试 runner 能共享初始化逻辑，又能在需要时选择不同入口。代价是：**导入顺序成为正确性的一部分**。例如，独立脚本通常要先设置 `DJANGO_SETTINGS_MODULE`，再调用 `django.setup()`，然后才能安全使用依赖应用注册表的模型 API。

## 3. 总体调用链

```text
manage.py: main()
  → os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
  → execute_from_command_line(sys.argv)
    → ManagementUtility(argv)
    → ManagementUtility.execute()
      → 读取 argv[1]，取得 runserver
      → 早期解析 --settings / --pythonpath
      → 访问 settings.INSTALLED_APPS
        → LazySettings.__getattr__()
        → LazySettings._setup()
        → Settings("config.settings")
      → django.setup()
        → configure_logging(...)
        → set_script_prefix(...)
        → apps.populate(settings.INSTALLED_APPS)
          → 阶段 1：AppConfig.create() 与登记
          → 阶段 2：导入所有应用的 models 模块
          → 阶段 3：执行 AppConfig.ready()
      → fetch_command("runserver")
        → get_commands()
        → load_command_class(app_name, "runserver")
        → module.Command()
      → Command.run_from_argv(sys.argv)
        → create_parser() / parse_args()
        → handle_default_options()
        → Command.execute()
          → 公共检查
          → Command.handle()
            → runserver 服务逻辑（下一讲）
```

源码中有自动重载专用分支；本讲先走 `--noreload` 主链，不能把这个顺序不加条件地套到重载父进程上。

## 4. manage.py：设置默认环境并传入进程参数

【主链精读】项目 `manage.py`：

```python
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
execute_from_command_line(sys.argv)
```

### 4.1 `setdefault()` 而非赋值

只在键不存在时设置。默认优先级可概括为：

```text
早期解析到的 --settings 会写环境变量
已有 DJANGO_SETTINGS_MODULE 不会被 manage.py 覆盖
二者都没有时使用 manage.py 的 config.settings
```

`handle_default_options()` 对 `--settings` 直接执行 `os.environ[...] = options.settings`，对 `--pythonpath` 执行 `sys.path.insert(0, ...)`。因此命令行可以切换配置，而无需改写项目入口。

注意 VS Code 启动配置中的 `env` 也属于“已有环境变量”。如果它写成 `mysite.settings`，`manage.py` 不会纠正。本项目的调试配置已显式使用 `config.settings`。

### 4.2 此时没有导入项目配置

这里只是保存模块路径。`sys.argv` 大致为：

```python
["manage.py", "runserver", "--noreload"]
```

`argv[1]` 是子命令，剩余参数先由通用入口早期识别，再由具体命令完整解析。

## 5. ManagementUtility：两次解析与一次动态分派

### 5.1 薄入口与状态对象

`django.core.management.execute_from_command_line()` 只创建 `ManagementUtility` 并调用 `execute()`。

`ManagementUtility.__init__()` 保存：

```python
self.argv = argv or sys.argv[:]
self.prog_name = os.path.basename(self.argv[0])
if self.prog_name == "__main__.py":
    self.prog_name = "python -m django"
self.settings_exception = None
```

`django-admin`、`manage.py` 和 `python -m django` 因而能复用同一命令分发器。`prog_name` 主要服务于帮助和错误文本。

### 5.2 为什么先早期解析参数

`ManagementUtility.execute()` 使用简化 `CommandParser` 和 `parse_known_args(self.argv[2:])`，先处理 `--settings`、`--pythonpath`。原因在源码注释中很明确：**它们会影响可用命令**。

```text
配置模块 → INSTALLED_APPS → 应用注册表 → 应用提供的命令
```

若等完整命令解析后才处理 `--settings`，可能已经在错误配置下发现命令。

早期解析只提取通用选项，未知参数留待具体命令处理；此阶段的 `CommandError` 被暂时忽略，以免错误遮蔽真正的参数解析。

### 5.3 配置访问与 setup 的顺序

主链相关片段：

```python
try:
    settings.INSTALLED_APPS
except ImproperlyConfigured as exc:
    self.settings_exception = exc
except ImportError as exc:
    self.settings_exception = exc

if settings.configured:
    # --noreload 或其他普通命令。
    django.setup()

# ...
self.fetch_command(subcommand).run_from_argv(self.argv)
```

这里访问 `INSTALLED_APPS` 既触发配置初始化，也帮助生成更有用的错误信息。若设置不可用，仍应能使用少量不依赖项目配置的命令和 `--help`。

**不要把 `fetch_command()` 画到 setup 前面。** 应用命令发现依赖已经建立的 app registry。

### 5.4 自动重载是特殊分支，不是普通主链

`execute()` 对 `runserver` 且未传 `--noreload` 的情况调用：

```python
autoreload.check_errors(django.setup)()
```

异常时暂存信息，让真正的服务器子进程再抛出。这解释了两点：

1. 不能只在 `django.setup()` 处推断重载模式只会命中一次；
2. 当前调试加 `--noreload`，是主动排除特殊分支，而不是 Django 默认总是单进程。

## 6. LazySettings：动态代理而非配置模块

### 6.1 三个对象不要混淆

| 对象 | 本质 | 职责 |
| --- | --- | --- |
| `config/settings.py` | 项目 Python 模块 | 声明本项目大写配置 |
| `django.conf.Settings` 实例 | 实际配置容器 | 合并全局默认值与项目配置 |
| `django.conf.settings` | 进程级 `LazySettings` 代理 | 延迟创建并代理真实配置容器 |

`django.conf` 模块末尾：

```python
settings = LazySettings()
```

所以业务模块中的 `from django.conf import settings` 得到的是共享代理，不是重新加载项目配置。

### 6.2 `configured` 为什么无需导入项目模块

`LazySettings.configured` 只判断：

```python
return self._wrapped is not empty
```

`empty` 是 `django.utils.functional` 中的唯一哨兵对象。初始化前 `_wrapped is empty`，初始化后它保存真实配置容器。该属性读取的是代理自己的状态，不需要访问代理背后的配置属性。

这也是 `settings.configured` 与 `settings.DEBUG` 行为不同的原因：前者查询“是否已绑定”，后者可能需要触发绑定并读取 `DEBUG`。

### 6.3 首次读取配置的完整路径

`LazySettings.__getattr__()`：

```python
if (_wrapped := self._wrapped) is empty:
    self._setup(name)
    _wrapped = self._wrapped
val = getattr(_wrapped, name)
# 对少数配置特殊处理...
self.__dict__[name] = val
return val
```

`LazySettings._setup()`：

```python
settings_module = os.environ.get("DJANGO_SETTINGS_MODULE")
if not settings_module:
    raise ImproperlyConfigured(...)
self._wrapped = Settings(settings_module)
```

因此一次首次读取涉及：

```text
settings.INSTALLED_APPS
  → LazySettings 自身没有该普通属性
  → __getattr__("INSTALLED_APPS")
  → 读取环境变量
  → 构造 Settings("config.settings")
  → 从真实容器读取 INSTALLED_APPS
  → 在代理 __dict__ 中缓存该值
```

### 6.4 `LazyObject` 做了哪些必要代理

`LazySettings` 继承 `LazyObject`。`LazyObject` 在 `django.utils.functional` 中通过 `new_method_proxy()` 将字符串、布尔、比较、迭代等操作转发给 `_wrapped`；`_wrapped is empty` 时先 `_setup()`。

本课不需要记住每个魔术方法，但要理解三个细节：

1. `__getattribute__()` 对 `_wrapped` 特殊处理，避免访问内部状态时递归触发代理；
2. 给 `_wrapped` 赋值直接写 `__dict__`，避免 `__setattr__()` 无限递归；
3. `__class__` 等内省操作也代理到真实对象，所以调试器中的外观可能更像 `Settings`，不能仅靠显示名称判断是否代理。

这类代理以较少调用方代码换取统一访问接口；代价是断点会多一层，而且普通属性访问可能产生初始化副作用。

### 6.5 `Settings.__init__()` 如何合并配置

```text
复制 global_settings 的所有大写配置
  → 保存 SETTINGS_MODULE
  → importlib.import_module("config.settings")
  → 遍历项目模块的所有大写配置并覆盖
  → 记录 _explicit_settings
  → 检查部分列表/元组配置类型
  → 处理 TIME_ZONE 等副作用
```

`_explicit_settings` 让 Django 区分“项目显式写了某值”和“恰好与默认值相同”。`ALLOWED_HOSTS`、`INSTALLED_APPS` 等配置要求 list 或 tuple。

`LazySettings.__getattr__()` 还把读取的配置值缓存到代理 `__dict__`，之后普通属性查找可直接命中，无需每次经过 `__getattr__()`。

### 6.6 运行时修改不是重新加载配置文件

测试应使用 `override_settings`。它替换代理包装对象、发送 `setting_changed` 信号，由接收者清理相关缓存，例如 URL、模板 engine、命令发现等。

但 Django 也明确提示某些复杂配置（如 `DATABASES`）覆盖可能产生意外行为；不应假设任意运行时修改都会重建整个进程。第 19 讲会继续观察测试中的配置覆盖。

## 7. django.setup()：共享初始化入口

`django.setup()` 依次执行：

```python
configure_logging(settings.LOGGING_CONFIG, settings.LOGGING)
if set_prefix:
    set_script_prefix(...)
apps.populate(settings.INSTALLED_APPS)
```

### 7.1 三项职责

1. **日志**：根据配置安装 logging；字典配置可禁用已有 logger，这解释了它先于应用钩子执行的意义。
2. **脚本前缀**：部署在 URL 子路径时，反向生成本地 URL 需要知道前缀。
3. **应用注册表**：导入应用、模型并执行 ready 钩子。

它不会在此直接打开端口、创建 `HttpRequest`、执行迁移或解析当前请求。

### 7.2 根路由不在 setup 中无条件导入

`settings.ROOT_URLCONF` 只是一个模块路径；根路由通常由第一次 URL 解析触发。本机验证中，仅执行 `django.setup()` 后，`"config.urls" in sys.modules` 为 `False`。

生产 WSGI 入口也会调用 `django.setup()`；它不是 manage.py 专属初始化。

## 8. AppConfig.create()：从字符串到应用配置对象

【机制精读】`django.apps.config.AppConfig.create()` 是自动发现的核心。

### 8.1 先尝试作为应用模块导入

对于 `"tasks"`：

```python
app_module = import_module("tasks")
```

成功后，如果存在 `tasks.apps`，继续导入它并检查 `AppConfig` 子类：

```text
无自定义 AppConfig 子类
  → 使用通用 AppConfig
恰有一个可用子类（未设置 default=False）
  → 自动选择它
有多个候选但恰有一个 default=True
  → 选择该默认类
有多个候选但没有 default=True
  → 不擅自选择，回退到通用 AppConfig
多个 default=True
  → 报错，避免不确定选择
```

当前项目 `TasksConfig` 是唯一默认候选，因此 `"tasks"` 等价于自动选中它，不要求在 `INSTALLED_APPS` 写完整类路径。

### 8.2 再尝试作为 AppConfig 类路径导入

若按应用模块导入没有成功选择配置，会走 `import_string(entry)`，支持：

```python
"tasks.apps.TasksConfig"
```

之后统一检查：

- 必须是 `AppConfig` 子类；
- 必须有合法的 `name`；
- `name` 必须能导入为应用模块；
- 最终构造 `app_config_class(app_name, app_module)`。

### 8.3 为什么捕获导入异常后又重新抛出

尝试两种字符串语义时，框架暂时捕获异常，因为第一次失败可能只是“这不是应用模块，而是配置类路径”。两种解释都失败后，源码会根据名称给出错误，必要时重新执行导入以暴露原始 `ImportError`，而不是永久吞掉真实错误。

这是读取框架异常处理时要注意的模式：**为多种解释尝试而暂时捕获，不等于忽略所有异常。**

### 8.4 AppConfig 初始化保存什么

`AppConfig` 保存应用 `name`、唯一 `label`、`verbose_name`、文件系统 `path`，并初始化：

```python
self.models_module = None
self.models = None
```

`name="tasks"` 是 Python 导入名；`label="tasks"` 是框架内的短标识。对 `django.contrib.auth`，两者分别为完整导入名和 `auth`。label 必须唯一且是合法标识符，应用 name 也不能重复。

## 9. Apps：全局应用与模型注册表

`django.apps.registry` 末尾创建：

```python
apps = Apps(installed_apps=None)
```

这个主注册表创建时不立即填充。其关键状态包括：

```text
app_configs        label → AppConfig
all_models         app_label → model_name → 模型类
apps_ready         AppConfig 是否建立完成
models_ready       模型模块是否导入完成
ready              所有 ready() 是否完成
loading            当前是否正在初始化
_lock              可重入锁
ready_event        自动重载使用的线程事件
_pending_operations 等待相关模型注册的回调
```

### 9.1 为什么 all_models 与 app_configs 分开

`all_models` 记录所有已导入模型，包括并不在当前可用 app 集合中的模型；`app_configs` 表示当前安装应用。测试替换 `INSTALLED_APPS` 时，Python 模块不能安全“撤销导入”，所以模型导入记录不能像普通字典一样简单回滚。

第 07 讲的 `register_model()` 将解释模型定义如何写入 `all_models`。

## 10. Apps.populate()：三阶段、锁与重入保护

### 10.1 入口的双重 ready 检查

```python
if self.ready:
    return
with self._lock:
    if self.ready:
        return
```

第一次无锁检查是快速路径；进入锁后再检查，防止两个线程依次通过时重复填充。`_lock` 是 `threading.RLock`，允许同一线程在持锁期间再次获取，避免初始化内部合法调用造成普通互斥锁死锁。

**幂等不等于可重入。** 如果同一注册表尚未完成时又在初始化路径中调用 `populate()`，`self.loading` 为真，会抛出：

```text
RuntimeError: populate() isn't reentrant
```

原因是重入可能重复执行 `AppConfig.ready()` 或观察半完成状态。

### 10.2 阶段一：创建配置并检查唯一性

```text
for entry in INSTALLED_APPS:
    AppConfig.create(entry)
    检查 app_config.label 不重复
    写入 app_configs
    app_config.apps = self
检查完整 app name 不重复
apps_ready = True
```

此时应用模块已导入，配置对象也已建立，但不能据此认为全部模型已导入。

### 10.3 阶段二：导入模型

```python
for app_config in self.app_configs.values():
    app_config.import_models()
self.clear_cache()
self.models_ready = True
```

`AppConfig.import_models()`：

1. 把 `self.models` 关联到全局 `all_models[self.label]`；
2. 若应用有 `models` 子模块，调用 `import_module()`；
3. 模型类定义期间，元类与字段执行注册和关系处理。

因此模型注册发生在 **Python 类创建期间**，不是 `populate()` 最后扫描 `models.py` 变量得到的。

### 10.4 阶段三：执行 ready()

```python
for app_config in self.get_app_configs():
    app_config.ready()
self.ready = True
self.ready_event.set()
```

所有模型可用后才执行 `ready()`。这使它适合连接信号等依赖完整模型注册表的初始化，但不适合启动无限循环、做耗时网络请求或执行业务任务。

`ready_event.set()` 放在最后，让等待方可以把事件视为初始化完成信号，而不是“模型刚开始导入”。

### 10.5 三个状态和访问检查

`check_apps_ready()`、`check_models_ready()` 分别阻止过早访问。Django 因而能区分“没有配置”“App 尚未加载”和“模型尚未加载”，给出比随机 `AttributeError` 更明确的错误。

【边界补充】测试的 `set_installed_apps()` 会重建 app_configs，但源码明确说明已导入模型不会从 all_models 移除。运行期动态安装应用不是普通业务热插拔机制。

## 11. get_commands()：命令注册、覆盖与缓存

### 11.1 命令不是大分派表

```python
commands = {name: "django.core" for name in find_commands(__path__[0])}

if not settings.configured:
    return commands

for app_config in reversed(apps.get_app_configs()):
    path = os.path.join(app_config.path, "management")
    commands.update({name: app_config.name for name in find_commands(path)})
```

`find_commands()` 扫描 `management/commands` 下的 Python 模块名。未配置 settings 时至少保留核心命令；配置可用时加入应用命令。

### 11.2 覆盖顺序

因为先遍历 `reversed(INSTALLED_APPS)`，同名命令后写入者覆盖先写入者，所以 **INSTALLED_APPS 中靠前的应用最终优先级更高**。

这不是推荐随意制造同名命令的理由，但解释了三方包和本地应用为何可以替换内置命令，也提示遇到意外行为时要查看真实 provider。

### 11.3 `@functools.cache` 的影响

`get_commands()` 有进程内缓存，目录新增文件后未必在当前进程中重新扫描。`override_settings(INSTALLED_APPS=...)` 的信号接收者会显式清理此缓存；开发服务器重启子进程则会建立新进程状态。

`load_command_class()` 随后：

```python
module = import_module("%s.management.commands.%s" % (app_name, name))
return module.Command()
```

每次 `fetch_command()` 取得的是新的 `Command` 实例；缓存的是命令名称到 provider 的映射，不是永久共享一个命令对象。

## 12. 当前项目真实的 runserver 类型

当前 `INSTALLED_APPS` 包含 `django.contrib.staticfiles`，所以实际 provider 为：

```text
django.contrib.staticfiles
```

MRO 的核心部分：

```text
django.contrib.staticfiles.management.commands.runserver.Command
  → django.core.management.commands.runserver.Command
  → django.core.management.base.BaseCommand
```

staticfiles 子类：

- 调用父类 `add_arguments()`，再加入 `--nostatic`、`--insecure`；
- 在 `get_handler()` 中先取得父类 WSGI handler；
- `DEBUG=True` 或允许 insecure 时，用 `StaticFilesHandler` 包装它。

这体现了**继承覆写 + 组合包装**。阅读任何 Django 命令或类视图，都要同时检查实际类型和 MRO，不能只打开名字相同的基类文件。

## 13. BaseCommand：模板方法式执行骨架

### 13.1 `run_from_argv()`

```text
_called_from_command_line = True
create_parser(argv[0], argv[1])
parse_args(argv[2:])
vars(options) 得到 cmd_options
再次 handle_default_options(options)
self.execute(*args, **cmd_options)
统一处理 CommandError
finally 中 connections.close_all()
```

这里完整解析具体命令参数；早期解析无法代替它。

`CommandError` 是面向命令行用户的预期错误，通常格式化输出并退出；其他异常继续抛出，保留完整调试调用栈。`--traceback` 可要求 `CommandError` 也显示 traceback。

### 13.2 `create_parser()` 与 `add_arguments()`

基类加入 `--verbosity`、`--settings`、`--pythonpath`、`--traceback`、颜色等公共参数，再调用子类 `add_arguments()`。runserver 因而能加入 addrport、`--ipv6`、`--nothreading`、`--noreload`。

### 13.3 `execute()` 与 `handle()`

基类 `execute()` 处理输出、颜色和系统/迁移检查，然后：

```python
output = self.handle(*args, **options)
```

子类通常实现 `handle()`。这是模板方法式骨架：公共部分留在基类，具体工作交给子类。

但当前核心 `runserver.Command` 又覆写 `execute()`，先处理 `no_color` 环境变量，再调用 `super().execute()`；下一讲要沿着这个实际 MRO 继续跟踪。

### 13.4 `call_command()` 是另一条入口

`django.core.management.call_command()` 复用命令对象和解析器，但不等价于伪造 shell 的全部行为。它接受 Python 参数、构造 defaults，并直接 `command.execute()`，不会自然经过 `run_from_argv()` 的相同异常/连接收尾路径。编写自定义命令时应让核心逻辑留在 `handle()`，避免依赖只存在于 CLI 外壳的状态。

## 14. 完整 VS Code 调试示范

### 14.1 配置和目标

使用项目 `.vscode/launch.json` 的 **Django Server**，启动前为本次实验在 `args` 中显式加入 `--noreload`。本次目标不是启动后访问网页，而是在监听前观察启动链路。

建议按轮次调试，不要一次设置几十个断点。第一轮只设：

1. `ManagementUtility.execute()`；
2. `LazySettings._setup()`；
3. `Apps.populate()`；
4. `load_command_class()`；
5. `runserver.Command.handle()`。

### 14.2 第一站：ManagementUtility.execute()

在局部 `subcommand` 赋值后观察：

```python
self.argv
subcommand
settings.configured
settings._wrapped is empty
```

预期：

```text
subcommand == "runserver"
初始配置尚未读取时，后两项分别显示 False、True
```

在 `settings.INSTALLED_APPS` 处使用 **Step Into**。如果没有进入，检查是否已经因导入阶段其他代码完成配置；同一进程首次读取只发生一次。

### 14.3 第二站：配置代理

`LazySettings._setup()` 中观察：

```python
os.environ.get("DJANGO_SETTINGS_MODULE")
self._wrapped
```

执行 `Settings(settings_module)` 后再看：

```python
settings.configured
settings.SETTINGS_MODULE
settings._wrapped._explicit_settings
```

预期 `SETTINGS_MODULE == "config.settings"`。`_explicit_settings` 包含项目显式写出的大写配置，而不是所有全局默认配置。

返回 `__getattr__()` 后，观察：

```python
"INSTALLED_APPS" in self.__dict__
```

理解“真实容器 + 代理属性缓存”这两层。

### 14.4 第三站：django.setup() 与 Apps.populate()

进入 `Apps.populate()` 后，分别在三个阶段末尾观察：

```python
self.apps_ready
self.models_ready
self.ready
self.loading
list(self.app_configs)
```

状态变化应是。注意 `loading` 只在 `__init__`（`:50`）与 `set_installed_apps()`（`:360`）复位，`populate()` 成功后**不复位**，所以整段观察里它一直是 `True`：

```text
进入锁内初始化：False / False / False / loading=True
阶段一之后：    True  / False / False / loading=True
阶段二之后：    True  / True  / False / loading=True
阶段三之后：    True  / True  / True  / loading=True
```

对 `tasks` 执行到 `AppConfig.create()` 时，观察：

```python
entry
app_module
app_config_class
app_name
```

确认它自动发现 `TasksConfig`。在 `import_models()` 处可 Step Over，避免这一轮被 ModelBase 大量细节带走；第 07 讲再进入。

### 14.5 第四站：命令发现

在 `get_commands()` 返回前观察：

```python
commands["runserver"]
commands["migrate"]
```

在 `load_command_class()` 返回对象后观察：

```python
type(module.Command())
type(module.Command()).__mro__
```

预期 `runserver` provider 为 `django.contrib.staticfiles`。

### 14.6 第五站：BaseCommand 执行骨架

代表性调用栈（从下到上阅读实际 VS Code 栈）：

```text
BaseCommand.run_from_argv()
runserver.Command.execute()             # 核心 runserver 的覆写
BaseCommand.execute()
runserver.Command.handle()              # 实现在 core/management/commands/runserver.py:79
```

最后一项应根据实际 MRO 显示：staticfiles Command 没有覆写 `handle()`，所以命中核心 `runserver.Command.handle()`。调试器源码文件路径比方法名更能确认实际实现。

到 `handle()` 即可停止本轮，不必进入 `run()`；第 02 讲继续。

### 14.7 调试器本身的影响

在 Debug Console 求值 `settings.DEBUG` 也可能触发配置加载，因此做“首次访问”实验时，不要提前求值其他配置属性。断点和观察窗口也可能改变你看到的先后顺序；需要严格首次状态时，用独立 Python 进程验证。

## 15. 可重复只读实验

在项目根目录运行：

```bash
python -c "import os; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings'); import django; from django.conf import settings; from django.apps import apps; from django.core.management import get_commands; import sys; print('before', settings.configured); print(settings.SETTINGS_MODULE); print('after', settings.configured); django.setup(); print('flags', apps.apps_ready, apps.models_ready, apps.ready); print('apps', list(apps.app_configs)); print('runserver', get_commands()['runserver']); print('urls loaded', 'config.urls' in sys.modules)"
```

本机已执行并得到：

```text
before False
config.settings
after True
flags True True True
runserver django.contrib.staticfiles
urls loaded False
```

第二个实验只读模型/应用元数据：

```python
# python manage.py shell
from django.apps import apps
from django.core.management import get_commands, load_command_class

print(type(apps.get_app_config("tasks")))
provider = get_commands()["runserver"]
command = load_command_class(provider, "runserver")
print(type(command))
print(type(command).__mro__)
```

## 16. 重要异常与边界

### 未设置配置

独立脚本忘记设置 `DJANGO_SETTINGS_MODULE`，访问配置时会得到 `ImproperlyConfigured`。`manage.py` 正常路径通过默认值避免此问题。

### 配置导入失败

若 `config.settings` 自身导入失败，不能简单归因于环境变量错误；应看原始 ImportError 的调用栈。`ManagementUtility` 会保存部分设置异常，以改善帮助/未知命令提示。

### AppConfig 定义歧义

存在多个 `default=True` 会在启动时抛出 `RuntimeError`，避免不确定选择。多个普通候选但没有任何 `default=True` 则不同：不会选择其中之一，而是回退到通用 `AppConfig`。若需要指定某个配置类，应在 `INSTALLED_APPS` 写完整类路径或设置唯一的默认类。

### 重复应用

重复 app label 或完整 app name 都会在阶段一被拒绝，因为模型查找和组件扩展依赖唯一标识。

### 过早使用模型/注册表

`Apps.populate()` 不是随时可调用的“刷新全部状态”按钮。普通业务代码不应在模块导入时递归调用它；独立脚本只需标准 setup。

### ready() 重复执行风险

测试、多进程和自动重载都会影响初始化次数。`ready()` 不应无条件注册重复回调、启动线程或依赖只运行一次的副作用。

## 17. 常见误区

1. **设置环境变量就是加载配置。** 实际加载由首次属性访问触发。
2. **`settings` 就是项目 settings 模块。** 它是共享 LazySettings 代理。
3. **命令必须先加载才能 setup。** 完整应用命令发现反而依赖 setup 后的注册表。
4. **`django.setup()` 会导入根 urls.py。** 本机验证显示并不会仅因此导入。
5. **AppConfig 必须在 INSTALLED_APPS 中写完整路径。** 唯一默认子类可自动发现。
6. **populate() 可重入。** 它幂等且线程安全，但明确拒绝重入。
7. **源码中类名相同就是实际运行类。** 必须检查 provider、backend 和 MRO。
8. **`handle()` 返回的字符串就是响应。** 管理命令输出与 HttpResponse 属于完全不同的子系统。

## 18. 熟练使用清单

你应能独立做到：

- [ ] 编写独立 Django 脚本时正确设置配置并调用 setup。
- [ ] 使用 `--settings` 和 `--pythonpath`，解释 manage.py 默认配置为何仍可被覆盖。
- [ ] 区分 `settings.configured`、`Settings`、`LazySettings`。
- [ ] 在 `INSTALLED_APPS` 中使用应用名或 AppConfig 路径，并知道自动发现规则。
- [ ] 判断 `AppConfig.ready()` 是否适合某段初始化代码。
- [ ] 为一个应用建立 `management/commands/<name>.py`，实现 `Command(BaseCommand).handle()`。
- [ ] 使用 `get_commands()` 和实际类型定位命令冲突。
- [ ] 区分 `python manage.py ...` 与 `call_command()` 的入口差异。

## 19. 自测与独立任务

### 自测

1. 为什么 `settings.configured` 不会仅因检查自身就加载项目配置？
2. `LazySettings.__getattr__()` 中 `_wrapped` 和 `__dict__` 各承担什么职责？
3. 为什么 `ManagementUtility.execute()` 要早期解析 `--settings`？
4. `AppConfig.create("tasks")` 为什么选择 `TasksConfig`？多个 default=True 会怎样？
5. `Apps.populate()` 的双重 ready 检查和 loading 检查分别防什么？
6. 为什么阶段三不能提前到每个应用模型导入后立即执行？
7. `get_commands()` 缓存什么？`INSTALLED_APPS` 覆盖顺序为什么重要？
8. 当前项目为什么实际使用 staticfiles 的 runserver？
9. `run_from_argv()`、`execute()`、`handle()` 分别负责什么？

### 独立任务

1. 不查看本讲答案，画出 manage.py 到 `handle()` 的调用链，并标出配置和模型分别何时加载。
2. 使用断点记录 `apps.populate()` 三个阶段的状态四元组 `(apps_ready, models_ready, ready, loading)`。
3. 为一个假想的 `reports` 应用设计 `management/commands/rebuild_report.py`：只写类骨架和 handle 职责，不实现业务；说明如何被命令发现。
4. 解释为什么把数据库连接或 HTTP 请求代码放进模块导入阶段会造成初始化问题。

## 20. 本机验证与恢复点

### 已执行

- 本机版本：Python 3.12.16、Django 5.2.19。
- 配置首次访问前后：`False → True`；`INSTALLED_APPS` 在代理 `__dict__` 中由不存在变为已缓存。
- `SETTINGS_MODULE == "config.settings"`。
- setup 后三个应用注册状态均为 `True`。
- `get_commands()["runserver"] == "django.contrib.staticfiles"`。
- 仅 setup 后 `config.urls` 未导入。
- `python manage.py check` 通过。

### 待学习者验证

- [ ] 在 VS Code 中实际进入 `LazySettings._setup()` 和 `Settings.__init__()`。
- [ ] 观察代理 `__dict__` 的配置值缓存。
- [ ] 跟踪 `AppConfig.create("tasks")` 的自动发现分支。
- [ ] 记录 populate 三个阶段的状态。
- [ ] 在 `load_command_class()` 中确认命令对象 MRO。
- [ ] 独立完成自测和假想管理命令骨架。

### 下一入口

[第 02 讲：runserver、自动重载与 WSGI 服务启动](02-runserver-wsgi.md)。从 `runserver.Command.handle()` 继续，区分 `--noreload` 与默认模式，追踪到 WSGI handler 和 socket 监听。
