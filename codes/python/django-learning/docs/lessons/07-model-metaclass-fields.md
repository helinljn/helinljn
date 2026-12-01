# 第 07 讲：ModelBase、字段与模型类是怎样被组装出来的

## 目标与边界

本讲回答：Python 执行到 [tasks/models.py](../../tasks/models.py) 中的 `class Task(models.Model)` 时，字段对象为什么不是普通的类常量，`_meta` 从哪里来，`Task.project` 与 `project_id` 为什么不同，反向关系又如何在目标模型尚未导入时完成连接。

完成后应能：

- 按真实顺序复述 `ModelBase.__new__()` 的主要阶段；
- 区分字段对象、字段描述符、实例值和数据库列；
- 用 `Options`（即 `_meta`）查找字段、表名、管理器及反向关系；
- 解释延迟关系解析与应用注册表的作用；
- 判断抽象继承、具体多表继承、代理模型分别改变了什么。

边界：本讲只读模型构造与元数据。关系对象如何查询留第 10 讲，字段如何变成 SQL 留第 09、11、12 讲；不展开每个 Field 子类。

## 1. 架构位置与项目入口

源码根目录以当前解释器的 `django.__file__` 为准，版本是 5.2.19。本讲定位以模块和符号为准，行号仅作辅助。

| 模块 | 关键对象 | 职责 |
| --- | --- | --- |
| `django.db.models.base` | `ModelBase.__new__`、`add_to_class`、`_prepare` | 创建并组装模型类 |
| `django.db.models.options` | `Options.contribute_to_class`、`add_field`、`_prepare` | 保存模型元数据与字段集合 |
| `django.db.models.fields` | `Field.contribute_to_class`、`set_attributes_from_name` | 绑定普通字段，安装值描述符 |
| `django.db.models.fields.related` | `ForeignObject`、`ForeignKey` | 绑定关系字段，安装关系访问器并注册延迟操作 |
| `django.db.models.query_utils` | `DeferredAttribute` | 在实例缺值时触发延迟加载 |
| `django.db.models.manager` | `BaseManager`、`ManagerDescriptor` | 安装和访问管理器 |
| `django.apps.registry` | `Apps.register_model`、`lazy_model_operation` | 模型注册与跨模型延迟连接 |

C++ 类比只用于建立心智模型：`Options` 类似运行时生成的“类型描述表”，字段描述符类似由框架统一生成的成员访问逻辑。但它不是 C++ 编译期固定布局；模型实例的值主要在 `instance.__dict__` 和 `instance._state` 中，查询结果可延迟加载。

## 2. 端到端调用链

`django.setup()` 导入 `tasks.models`，类体先按普通 Python 规则执行：

```text
name = models.CharField(...)           # 类体中先构造未绑定的字段实例
project = models.ForeignKey(...)       # 此时知道目标类或字符串，还不知道 attname
    ↓
class Task(models.Model) 触发 ModelBase.__new__("Task", bases, attrs)
    ↓
分离普通属性与带 contribute_to_class 的属性
    → type.__new__() 先创建类
    → Options(meta, app_label) 经 add_to_class("_meta", ...) 绑定
    → 字段和管理器逐个 add_to_class()
    → 处理代理（setup_proxy）→ 收集 parent_link
    → 复制抽象父类字段、为具体父类建 parent link → 深拷贝 indexes
    → _prepare()：补主键/默认 objects、准备 _meta、发 class_prepared
    → apps.register_model("tasks", Task)
    → 执行等待 Task 的 pending relation operations
    ↓
得到已注册、可查询的 Task 类
```

注意两个“创建”：字段实例在**类体求值时**创建；模型类由**元类**创建。字段在类体执行时还没有完整的 `name`、`attname`、`model` 绑定信息。

## 3. ModelBase.__new__：先创建骨架，再贡献部件

### 3.1 为什么不是简单 setattr

`ModelBase.__new__()`（约 97 行起）先找 `ModelBase` 类型的父类；创建 `Model` 自身时没有功能父类，直接交给 `type.__new__()`。

对 `Task` 这样的真实子类，它把属性分为两组：

- 普通方法、`__str__`、自定义普通描述符进入 `new_attrs`；
- 带绑定方法 `contribute_to_class` 的实例进入 `contributable_attrs`。

`_has_contribute_to_class()` 特意排除类对象，避免把“恰好有这个类属性名的类型”当成字段。普通属性先传给 `type.__new__()`，因此 Python 的 `__classcell__`、`__set_name__` 等机制保持有效；字段则稍后主动绑定。

`add_to_class()` 的全部策略很短：

```text
若 value 有绑定的 contribute_to_class：
    value.contribute_to_class(cls, name)
否则：
    setattr(cls, name, value)
```

这是统一的“部件安装协议”，不是字段专属 if/else。`Options`、Field、Manager 都复用它，自定义模型部件也可实现同一协议。

### 3.2 Meta 与 Options 的先后关系

`ModelBase` 从类体取出 `Meta`，推断 `app_label`，然后执行：

```text
new_class.add_to_class("_meta", Options(meta, app_label))
    → Options.contribute_to_class(Task, "_meta")
        → Task._meta = self
        → self.model = Task
        → object_name = "Task"，model_name = "task"
        → 应用 Meta 中受支持的配置
        → 未指定 db_table 时得到 tasks_task
```

随后 `Task.project`、`Task.owner` 等字段才有地方登记。非抽象模型还会获得自己的 `DoesNotExist`、`MultipleObjectsReturned` 异常类型，使 `Task.DoesNotExist` 能表达具体模型。

`Options.contribute_to_class()` 会拒绝 `Meta` 中剩余的不受支持属性。若字段已经加入，再调整某些 `_meta` 派生缓存并不安全；Django 的继承处理通过复制字段、失效缓存来维护一致性，而不是鼓励运行时随意改模型结构。

### 3.3 继承处理不是同一条路径

在本地字段安装后，元类处理父类：

- **抽象父类**：对未覆盖字段执行 `copy.deepcopy(field)`，再 `add_to_class()` 到子类。不同具体子类获得不同字段对象；抽象类本身在约 359～365 行提前返回，不注册为应用模型，也不允许实例化。
- **具体父类**：不是把父表字段复制成子表列，而是建立/使用 `parent_link` 一对一字段并记录 `_meta.parents`。这是多表继承，查询和保存可能跨父、子表。
- **代理模型**：`setup_proxy()` 复用具体模型的主键和表，`concrete_model` 指向实际模型；代理改变 Python 侧行为，不新增一张业务表。
- 普通 Python mixin 不带 `_meta`，其属性进入继承属性集合，用来避免字段名冲突和错误覆盖。

抽象父类中 `related_name` 若要在多个子类复用，通常应使用 `%(class)s`、`%(app_label)s` 等插值；否则反向访问名会冲突。抽象不是“减少迁移文件的技巧”，而是字段复用与具体子类建模决策。

## 4. 字段创建与描述符：Task.project 的三层结构

### 4.1 普通字段

以 `title = models.CharField(max_length=200)` 为例：

```text
Field.contribute_to_class(Task, "title")
    → set_attributes_from_name("title")
        name = attname = column = "title"（未自定义 db_column 时）
    → self.model = Task
    → Task._meta.add_field(self)
        按 creation_counter 放入 local_fields；若是主键则登记 pk
    → setattr(Task, "title", DeferredAttribute(field))
```

因此，构造完成后 `Task.title` 通常是描述符对象，而不再是原来的 `CharField` 实例。字段定义仍可通过 `Task._meta.get_field("title")` 取得。

`DeferredAttribute.__get__()` 优先读取 `instance.__dict__[field.attname]`。普通已加载实例不会访问数据库；使用 `only()`、`defer()` 后缺少值时，才会调用 `refresh_from_db(fields=[field_name])`。不要仅凭“它是 DeferredAttribute”就推断每次读 `title` 都有 SQL。

### 4.2 外键为什么同时有 project 和 project_id

`ForeignKey.get_attname()` 返回 `f"{self.name}_id"`；其 `get_attname_column()` 再确定列名。当前项目未设置 `db_column`，所以：

| 概念 | 当前值/类型 | 是否触发关系查询 |
| --- | --- | --- |
| 字段名 `Field.name` | `project` | 元数据，不触发 |
| 实例属性名 `Field.attname` | `project_id` | 普通整数值或 `None`，不触发 |
| 数据库列 `Field.column` | `project_id` | 由 SQL 读取，不是 Python 属性访问 |
| 关系访问 `task.project` | `ForwardManyToOneDescriptor` 管理的 `Project` 或 `None` | 未缓存且 id 非空时可能触发 |

安装顺序是：

1. `Field.contribute_to_class()` 设置 `name="project"`、`attname="project_id"`，并在 `Task` 上安装 `ForeignKeyDeferredAttribute` 管理 `project_id`；
2. `ForeignObject.contribute_to_class()` 再在 `Task.project` 上安装 `ForwardManyToOneDescriptor`；
3. `task.project = project` 由描述符同时复制目标主键到 `project_id`，并把对象写入字段缓存；
4. `task.project_id = 其他值` 会经 `ForeignKeyDeferredAttribute.__set__()` 清理不一致的旧关系缓存。

`ForeignObject.get_attname_column()` 曾给通用关系基类返回 `column=None`，但 `ForeignKey` 在约 1168 行覆盖它。阅读继承层次时必须看到最终覆写，不能拿父类片段断言 ForeignKey 没有列。

本讲只观察描述符安装和缓存位置；`task.project` 的 SQL 条件与 N+1 留第 10 讲。

## 5. Manager 如何挂载

`ModelBase._prepare()` 先调用 `Options._prepare()`：`Options._prepare()` 在无主键时分两支——有具体父类时取首个 parent link，标记 `primary_key=True` 并 `setup_pk()`；无父类时才按应用配置或 `DEFAULT_AUTO_FIELD` 创建 `BigAutoField`，通过 `add_to_class("id", auto)` 再走完整字段协议。代理模型的 pk 在 `setup_proxy()` 里直接复用目标模型。

若 `_meta.managers` 为空：模型没有名为 `objects` 的字段时，才创建自动 `Manager()`；若存在该名字的字段，源码抛 `ValueError`，要求显式指定自定义 Manager，以免默认管理器与字段命名冲突。自动 Manager 的安装执行：

```text
BaseManager.contribute_to_class(Task, "objects")
    → manager.name/model 绑定
    → Task.objects = ManagerDescriptor(manager)
    → Task._meta.add_manager(manager)
```

所以 `Task.objects` 是描述符返回的管理器，不是一个保存任务结果的容器。通过实例访问 `task.objects` 会抛出 `AttributeError`；抽象类和被替换模型上的管理器也有明确限制。`_default_manager` 与 `_base_manager` 的选择还受 Meta 配置影响，不能认为所有内部关系查询都等于业务写的 `Task.objects`。

最后 `_prepare()` 给索引命名并发送 `class_prepared`。抽象模型不会进入这段正常收尾。

## 6. related objects 的 lazy 解析

`Task.owner` 的目标是 `settings.AUTH_USER_MODEL`，在字段对象中表现为设置引用/字符串形式；即使写 `ForeignKey("tasks.Project")`，也不应要求导入顺序碰巧正确。

`RelatedField.contribute_to_class()` 定义 `resolve_related_class()`，再调用 `lazy_related_operation(resolve_related_class, cls, remote_model, field=self)`：

```text
解析所有模型 key
    已注册：立即取得类并部分应用回调
    未注册：Apps._pending_operations[key].append(callback)
              ↓
稍后目标模型 ModelBase 构造结束
    → Apps.register_model()
        → all_models[app_label][model_name] = model
        → do_pending_operations(model)
            → field.remote_field.model = 真正的类
            → field.do_related_class(...)
                → contribute_to_related_class()
                    在目标具体类上安装反向描述符
        → clear_cache()，失效字段/关系缓存
```

当前项目因此在 `Project` 上得到 `tasks` 反向访问器，在 User 上得到 `owned_tasks`。`related_name="tasks"` 是 Python 访问名；查询名与访问名有关但概念不同；`related_name="+"` 会隐藏反向访问器。

这里解决的是**模型类之间的连接**，不是把某次数据库查询“懒执行”。关系查询的惰性在第 08、10 讲分别讨论。

## 7. apps.register_model：注册、唤醒与失效缓存

`Apps.register_model()`（约 215 行起）以 `(app_label, model_name)` 登记类。重复导入同名同模块模型会发出 `RuntimeWarning`；不同模块产生同 key 的冲突模型会抛出 `RuntimeError`。

它不能在模型导入期间随意再导入应用配置，否则容易循环导入。注册后的两个关键副作用是：

- `do_pending_operations(model)` 唤醒等待该模型的关系回调；
- `clear_cache()` 清理应用与 `_meta` 的派生关系缓存，避免保留解析前的空结果。

正常业务代码应在模型导入完成后使用模型，不要在 `AppConfig.ready()` 或模块导入阶段依赖热重载反复创建同名模型。

## 8. 重要异常与边界

| 情形 | 机制与结果 |
| --- | --- |
| 非 INSTALLED_APPS 模块中声明非抽象模型且无 `app_label` | `ModelBase.__new__` 抛 `RuntimeError` |
| 实例化抽象模型 | `Model.__init__` 抛 `TypeError` |
| 具体父类与子类本地字段重名 | `FieldError`，不是静默覆盖 |
| 代理有多个不同具体父类或没有具体父类 | `TypeError` |
| `SET_NULL` 但字段 `null=False` | 系统检查 `fields.E320`；本项目两个外键均为 `null=True` |
| 通过实例访问普通 Manager | `ManagerDescriptor` 抛 `AttributeError` |
| `task.project is None` | 可空外键允许返回 `None`；它不等于反向一对一的“无对象”异常 |
| 只改 `project_id` 后仍期待旧 project 缓存 | FK 值描述符会在值变化时使缓存失效 |

`_meta`、`local_fields`、`Descriptor` 和 pending operations 多为内部 API。开发扩展时应固定 Django 版本并测试；普通业务优先 `_meta.get_field()`、公开 Manager/QuerySet API。

## 9. VS Code 断点与逐层观察

### 建议启动

用调试器执行 `manage.py shell`，参数或启动配置确保 `DJANGO_SETTINGS_MODULE=config.settings`。不要用 `runserver` 的自动重载。导入模型前在 `ModelBase.__new__()` 设条件断点：`name in {"Project", "Task"}`。

### 断点表

| 顺序 | 模块与符号 | Step Into 后观察 |
| --- | --- | --- |
| 1 | `base.ModelBase.__new__` | `attrs` 中字段对象、`parents`、`attr_meta` |
| 2 | `base.ModelBase.add_to_class` | `_meta`、Field、Manager 都走此协议 |
| 3 | `options.Options.contribute_to_class` | `self.model`、`db_table`、`original_attrs` |
| 4 | `fields.Field.contribute_to_class` | 字段绑定前后的 `name/attname/column` |
| 5 | `related.ForeignObject.contribute_to_class` | `project` 与 `project_id` 两个类属性分别安装 |
| 6 | `base.ModelBase._prepare` | 自动 id 和 objects 的安装 |
| 7 | `related.RelatedField.contribute_to_class` 内 lazy 回调 | 字符串模型 key、目标类、反向访问器 |
| 8 | `apps.registry.Apps.register_model` | `all_models`、pending operations、缓存失效 |

典型调用栈：

```text
django.setup → Apps.populate → AppConfig.import_models
→ import tasks.models → ModelBase.__new__
→ Task.add_to_class → ForeignKey.contribute_to_class
→ ForeignObject.contribute_to_class → Field.contribute_to_class
```

调试控制台：

```python
Task._meta.get_field("project").attname
Task._meta.get_field("project").column
Task.__dict__["project"]
Task.__dict__["project_id"]
Task.__dict__["objects"]
type(Project.__dict__["tasks"])
apps.get_model("tasks", "Task") is Task
```

先 Step Over 看类创建整体，再对 `add_to_class()` Step Into。若在 `ModelBase.__new__` 无条件暂停，会被 auth、contenttypes 等大量模型淹没。

## 10. 可重复的无写入 shell 实验

在项目根目录执行。只检查 Python 对象，不查询、不保存：

```bat
python manage.py shell
```

```python
from django.apps import apps
from tasks.models import Project, Task

field = Task._meta.get_field("project")
print(Task._meta.db_table)                   # tasks_task
print((field.name, field.attname, field.column))
print(type(Task.__dict__["project"]).__name__)
print(type(Task.__dict__["project_id"]).__name__)
print(type(Project.__dict__["tasks"]).__name__)
print(apps.get_model("tasks", "task") is Task)

# 纯内存对象，不 save()。
project = Project(id=101, name="内存项目")
task = Task(title="内存任务", project=project)
print(task.project_id)                       # 101
print(task.project is project)               # True，来自字段缓存
print(task._state.fields_cache)

task.project_id = None
print(task.project)                          # None
print(task._state.fields_cache)
```

预期核心结果：三元组是 `('project', 'project_id', 'project_id')`；赋关系对象会同步 id，改 id 会使旧对象缓存失效。此实验未验证 SQL，因为根本没有查询。

## 11. 常见误区

1. **“类属性 `Task.project` 还是 ForeignKey 实例。”** 不是，绑定后该位置是关系描述符；字段从 `_meta` 取。
2. **“`project` 和 `project_id` 是两列。”** 默认只有 `project_id` 一列；前者是 Python 关系访问。
3. **“读取 DeferredAttribute 必然查库。”** 已加载值直接读 `__dict__`，只有缺失时延迟加载。
4. **“抽象继承只是普通 Python 继承。”** 元类深复制字段并做冲突、related_name 等处理。
5. **“具体继承也复制字段。”** 多表继承靠 parent link 关联父子表。
6. **“lazy relation 就是 QuerySet 惰性。”** 前者是模型导入期的类解析，后者是查询求值。
7. **“自动 objects 是硬编码在 Model 基类中的属性。”** 它由 `_prepare()` 在没有可用管理器时添加。

## 12. 熟练使用清单

- [ ] 不打印 SQL，就能从 `_meta` 找出模型表、字段名、attname、列名。
- [ ] 能解释字段实例、字段描述符和模型实例值的存放位置。
- [ ] 能画出 `Task.project` 与 `project_id` 的同步和缓存失效关系。
- [ ] 能指出自动主键和自动 Manager 在 `_prepare()` 的何处出现。
- [ ] 能解释字符串外键目标不依赖导入顺序的原因。
- [ ] 面对继承需求时，先判断要抽象复用、具体多表还是代理，而非只看语法相似。

## 13. 自测与独立任务

自测：

1. 为什么 `ModelBase` 要先分离 contributable attrs，再调用 `type.__new__()`？
2. `Options.contribute_to_class()` 为什么在字段安装之前执行？
3. `task.project = p` 与 `task.project_id = p.id` 对关系缓存有什么相同和不同？
4. 抽象父类字段为什么必须深复制？
5. `apps.register_model()` 为什么要清理关系缓存？
6. 当前项目的 `Project.tasks` 是数据库列、字段对象，还是描述符？

独立任务（不要改本项目业务文件）：在隔离的临时 Python 模块或 Django 测试用动态模型中定义抽象时间戳父类、两个具体子类和一个代理模型。观察 `_meta.abstract`、字段对象 identity、`concrete_model`、注册表和 `objects`；删除动态模型前先保存好观察结果，不执行迁移。

## 14. 已执行验证与学习者待验证

### 本讲编写时已执行

- 实际读取本机 Django 5.2.19 的上述模块及当前项目模型；确认 ForeignKey 最终覆写 `get_attname_column()`。
- 静态核对 `ModelBase` 的抽象提前返回、自动主键/Manager、注册及 pending operation 顺序。

### 学习者待验证

- [ ] 在条件断点中捕获 `Project` 先于 `Task` 构造，并观察 `Task` 注册时反向描述符何时出现。
- [ ] 在动态模型实验中比较两个具体子类从同一抽象父类获得的字段对象是否不同。
- [ ] 第 10 讲用 SQL 计数验证本讲只讨论的缓存行为，不把内存实验当成 SQL 结论。

## 下一讲

[第 08 讲：Manager、QuerySet 链式构建与求值时机](08-manager-queryset.md)。

第 08 讲进入 `Manager → QuerySet → Query`：说明链式调用如何复制状态、`_result_cache` 何时填充，以及项目任务列表到底在哪些位置执行 SQL。