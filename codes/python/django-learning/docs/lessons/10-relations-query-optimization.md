# 第 10 讲：关系描述符、缓存与 select_related/prefetch_related

## 目标与边界

本讲解释 `task.project`、`project.tasks` 的读取路径，为什么循环里会产生 N+1，以及 Django 如何用两种完全不同的方式提前装填关系。

完成后应能：

- 跟踪正向 ForeignKey、反向 ForeignKey、可选反向一对一的 `__get__()`；
- 说明 related manager 如何绑定宿主对象和过滤条件；
- 区分 `project_id` 值、`fields_cache`、`_prefetched_objects_cache`；
- 解释 `select_related` 的 JOIN 编译与 `RelatedPopulator` 对象装配；
- 解释 `prefetch_related` 的批量查询、Python 归并和缓存写入；
- 用 `CaptureQueriesContext` 在测试数据库量化优化前后查询数。

边界：当前项目没有 ManyToManyField，M2M 只读核心类与动态实验，不虚构项目模型；复杂 Prefetch 跨库、事务一致性和 SQL 执行计划不展开。

## 1. 架构位置与关系对象地图

| 模块/类 | 当前项目对应 | 职责 |
| --- | --- | --- |
| `related_descriptors.ForwardManyToOneDescriptor` | `Task.project`、`Task.owner` | 单对象正向读取与赋值 |
| `ReverseManyToOneDescriptor` | `Project.tasks`、User.owned_tasks | 创建绑定宿主的 related manager |
| `create_reverse_many_to_one_manager` | `project.tasks.all()` | 注入 `project=宿主` 过滤并处理预取缓存 |
| `ReverseOneToOneDescriptor` | 当前项目无业务实例 | 可选反向单对象读取 |
| `ManyToManyDescriptor` + `ManyRelatedManager` | 当前项目无业务实例 | 正向/反向 M2M，经 through 表关联 |
| `fields.mixins.FieldCacheMixin` | FK/一对一字段缓存 | 读写 `_state.fields_cache` |
| `sql.compiler.SQLCompiler.get_related_selections` | `select_related("project")` | 扩展 JOIN、SELECT 列与 klass_info |
| `query.RelatedPopulator` | JOIN 行恢复 | 从同一行创建 Task/Project 并写缓存 |
| `query.prefetch_related_objects` | 所有预取 | 调度描述符、归并对象、填缓存 |

Django 5.2.19 的 M2M 正反向共用 `ManyToManyDescriptor`；源码顶部明确说不要寻找 `ForwardManyToManyDescriptor` 或 `ReverseManyToManyDescriptor`。动态管理器工厂叫 `create_forward_many_to_many_manager()`，生成的内部类是 `ManyRelatedManager`。这就是本讲所称的 ManyRelated 机制，而不是另造类名。

## 2. 端到端调用链：三种访问方式

### 2.1 未优化的正向关系

```text
list(Task.objects.order_by("id"))
    → 一条 Task SELECT
for task in tasks:
    task.project
        → ForwardManyToOneDescriptor.__get__
        → field.get_cached_value(task)
            未命中且 project_id 非 None
        → get_object()
            → Project._base_manager...get(project_id 条件)
        → field.set_cached_value(task, project)
```

N 个不同且未缓存的非空外键通常增加 N 条 SELECT。共享同一个 Project 的不同 Task 实例仍各有自己的 `fields_cache`，不能默认跨实例共享。

### 2.2 select_related

```text
Task.objects.select_related("project")
    → Query.select_related = {"project": {}}
    → SQLCompiler.get_select
        → get_related_selections
            → setup_joins + 把 Project 字段加入 SELECT
    → 一条 JOIN SELECT
    → ModelIterable
        → Task.from_db
        → RelatedPopulator.populate(row, task)
            → Project.from_db（连接主键非 NULL 时）
            → field.set_cached_value(task, project)
    → 后续 task.project 命中 fields_cache
```

### 2.3 prefetch_related

```text
Task.objects.prefetch_related("project")
    → 主 SELECT
    → _fetch_all 主缓存已填充
    → prefetch_related_objects(tasks, "project")
        → get_prefetcher
        → descriptor.get_prefetch_querysets(tasks)
            → 用所有 task 的关系键构造批量查询
        → prefetch_one_level
            → related objects = list(rel_qs)
            → 按关系键在 Python 建字典
            → 为每个 task 写字段缓存
    → 后续 task.project 命中缓存
```

正向单关系通常两条 SQL（主查询 + 批量关系查询），不是 JOIN，也不是 N 次描述符查询。

## 3. ForwardManyToOneDescriptor：空值、查询与缓存

`__get__()` 的顺序很关键：

1. 类访问 `Task.project` 返回描述符自己，不查库；
2. 实例访问先 `self.field.get_cached_value(instance)`；
3. 缓存未命中，检查 `get_local_related_value(instance)` 是否有 `None`；
4. `project_id=None` 时不执行 Project 查询，直接缓存 `None`；
5. id 非空才 `get_object()`，用 `get_reverse_related_filter()` 形成条件并 `get()`；
6. `field.set_cached_value()` 写入实例 `_state.fields_cache`；
7. 不可空关系若结果仍为空，抛动态 `RelatedObjectDoesNotExist`；本项目 `project/owner` 可空，正常返回 None。

`FieldCacheMixin` 的真实存储是：

```python
instance._state.fields_cache[self.cache_name] = value
```

这与 `instance.__dict__["project_id"]` 的标量值不是同一份缓存。`ForeignKeyDeferredAttribute.__set__()` 在 id 变化时清理旧关系缓存，避免 `project_id` 已变而 `project` 仍旧。

`__set__()` 赋关系对象时还会：

- 检查对象类型和数据库路由是否允许关系；
- 必要时为双方 `_state.db` 提供写路由；
- 将目标字段值复制到本地 `project_id`；
- 写入正向缓存；一对一时还写反向缓存。

给未保存的 Project 赋给 Task 后再保存，保存流程还会检查关联对象主键，防止静默写入空 FK。

## 4. ReverseManyToOneDescriptor 与 related manager

`Project.tasks` 并不返回一个 list，也不立即 SELECT：

```text
Project.tasks.__get__(project)
    → related_manager_cls(project)
        → create_reverse_many_to_one_manager(
              Task._default_manager.__class__, rel)
        → RelatedManager.__init__
            instance = project
            model = Task
            field = Task.project
            core_filters = {"project": project}
```

只有 `project.tasks.all()`、`.filter()`、迭代等才获取 QuerySet。`RelatedManager.get_queryset()`：

- 宿主没有 pk：抛 `ValueError`；
- 先查 `instance._prefetched_objects_cache[cache_name]`，有则返回带缓存的 QuerySet；
- 否则从默认 Manager 创建 QuerySet，`_apply_rel_filters()` 加 `core_filters`、数据库 hints 和已知关系对象。

`_known_related_objects` 让反向查询得到的每个 `task.project` 可回指同一宿主实例，避免为每个任务再查 Project。这也是为什么源码阅读不能只数 Manager 的 filter，还要看结果装配。

当前 `project_detail` 中 `project.tasks.order_by("-id")` 因而已包含 `project=当前对象` 条件；视图不需要再写一遍。

修改集合要区分：

- `project.tasks.create(...)` 自动写 FK；
- nullable FK 的 `add/remove/clear/set` 使用 UPDATE 或逐对象保存；
- `bulk=True` 是批量 UPDATE 路径，不等于逐对象 `save()` 的信号行为；
- 直接 `project.tasks = [...]` 被禁止，应使用 `.set()`。

## 5. ReverseOneToOneDescriptor：可选关系为什么抛异常

一对一数据库上仍是一端持有 FK，只是带唯一约束。反向访问 `place.restaurant` 时：

1. 先读 `related.get_cached_value()`；
2. 宿主无 pk 则没有对象；有 pk 则按正向字段过滤并 `.get()`；
3. 捕获相关模型 `DoesNotExist`，把 None 写入缓存；
4. 最后 None 统一抛 `RelatedObjectDoesNotExist`。

这个异常同时继承相关模型 `DoesNotExist` 和 `AttributeError`，便于 `hasattr()` 等 Python 语义。它与可空 FK 的 `task.project is None` 不同：**数据库可空**不等于**反向关系缺失返回 None**。

若正向描述符已经加载了一对一对象，会同时填反向缓存，之后回读不必再查。

## 6. ManyToManyDescriptor / ManyRelatedManager

M2M 没有在当前 Task/Project 上声明，因此这里只做源码地图：

- `ManyToManyDescriptor(reverse=False/True)` 复用反向集合描述符基础；
- `related_manager_cls` 创建 `ManyRelatedManager`；
- 管理器持有 `through`、`source_field`、`target_field`、`core_filters`；
- 普通查询通过关系路径连接 through 表；
- 预取时除了查询目标对象，还用额外 select 保存 `_prefetch_related_val_<attname>`，知道每个目标对象应归并到哪个源对象；
- `add/remove/clear/set` 操作的是 through 行，通常不是修改目标表的外键列（目标表根本没有源 FK 列）。

M2M 的查询数同样可在测试数据库测量，但不能因为“对称”就假定正向和反向每个优化细节完全相同。

## 7. select_related 的编译与对象装配

`QuerySet.select_related()` 只克隆并设置 Query 状态，不立即执行。编译时：

1. `get_select()` 发现 `query.select_related`；
2. `get_related_selections()` 遍历正向关系及允许的反向唯一关系；
3. 对每个关系 `setup_joins()`，把目标 concrete fields 加进 `select`；
4. 构造嵌套 `related_klass_infos`，记录 model、字段区间、local/remote setter；
5. `get_from_clause()` 生成 JOIN；
6. `ModelIterable` 先创建主模型，再由 `RelatedPopulator` 处理目标列。

`RelatedPopulator.populate()` 检查目标主键列：全空关系（如可空 FK 无对象）得到 None，否则调用目标模型 `from_db()`，再用 setter 写关系缓存。这避免第二次访问 `task.project` 查询。

适用范围：

- 正向 ForeignKey/OneToOne，以及反向一对一；
- 不能直接对普通反向一对多/多对多使用 `select_related("tasks")`；
- 可空 FK 需要保留主行，当前项目实测是 LEFT OUTER JOIN；
- 一张 SQL 行可能很宽，多层级关系会扩大结果集；
- 不能把它理解为“所有关系都一条 SQL 最优”，多值 JOIN 可能行膨胀，聚合还需警惕重复计数。

## 8. prefetch_related 的批量查询与 Python 归并

`QuerySet._fetch_all()` 先填主 `_result_cache`，再调用 `prefetch_related_objects()`。后者按 lookup 分段，使用 `get_prefetcher()` 找描述符或 related manager。

`prefetch_one_level()` 与预取器约定六元组：

```text
rel_qs, rel_obj_attr, instance_attr, single, cache_name, is_descriptor
```

它完成：

1. `list(rel_qs)` 执行关系批量查询；
2. `rel_obj_attr` 取关系对象上的关联键，建立 key → objects 字典；
3. `instance_attr` 取主对象关联键；
4. 单对象写字段缓存或 `to_attr`；集合构造 QuerySet、设置 `_result_cache=vals`；
5. 集合缓存放入 `obj._prefetched_objects_cache[cache_name]`。

对反向 `Project.tasks`，`RelatedManager.get_queryset()` 优先返回上述缓存。因此 `project.tasks.all()` 返回的 QuerySet 已带结果，不会因为它“看起来是新调用”就重新 SQL。

嵌套 `prefetch_related("tasks__owner")` 会逐层批量执行；`Prefetch("tasks", queryset=..., to_attr=...)` 可定制查询和输出位置。`to_attr` 给集合时是 list，不是 related manager，后续 API 写法不同。

## 9. 实测 N+1：数据、区间与结果必须一起说

本讲编写时使用独立 Python 进程，把数据库 NAME 改为 `:memory:`，只创建 `auth_user`、`tasks_project`、`tasks_task`，创建 3 个项目，每个 1 个任务。用 `CaptureQueriesContext(connection)` 把**关系访问包含在区间内**：

| 场景 | 实测 SQL 数 | 组成 |
| --- | ---: | --- |
| 3 Task 主查询 + 逐个 `task.project.name` | 4 | 1 + 3 |
| 上述查询加 `select_related("project")` | 1 | LEFT OUTER JOIN，访问缓存 |
| 上述查询加 `prefetch_related("project")` | 2 | 主 SELECT + Project IN 查询 |
| 3 Project 主查询 + 逐个 `len(p.tasks.all())` | 4 | 1 + 3 |
| 上述查询加 `prefetch_related("tasks")` | 2 | 主 SELECT + Task 批量查询 |

这不是“任何数据永远固定为 1/2/4”：空集合、None 外键、重复对象已缓存、嵌套预取、自定义 QuerySet、路由和额外属性访问都会改变数量。性能结论应包含数据集和调用边界。

## 10. 重要异常与边界

- 未保存宿主使用反向/M2M 管理器：`ValueError`，因为缺少可靠主键。
- 可空 FK 的 None：不发目标查询；不要把 None 当成查询失败。
- 数据库无 FK 约束时，悬空 id 的正向 `.get()` 可能抛目标模型 `DoesNotExist`。
- 反向一对一没有对象：抛 `RelatedObjectDoesNotExist`，不是返回 QuerySet。
- 对多值关系误用 select_related：字段选择校验抛 `FieldError`。
- `Prefetch` 自定义 queryset 若用错模型/过滤掉必要关系，可能无法归并或得到空缓存。
- 预取后调用会绕过缓存的方法要具体分析；`all()` 在 BaseManager 有特殊实现，其他集合修改会清预取缓存。
- 修改 FK 标量后，字段缓存清理只保证当前实例一致性；其他已加载实例仍是旧内存快照。
- select_related 不是 M2M 的通用替代品，prefetch 也不会把多次 SQL 压成物理上的一次网络往返。

## 11. VS Code 断点与调用栈

| 顺序 | 模块与符号 | 观察重点 |
| --- | --- | --- |
| 1 | `ForwardManyToOneDescriptor.__get__` | local id、缓存命中、get_object、None 分支 |
| 2 | `ForwardManyToOneDescriptor.__set__` | id 同步与 fields_cache |
| 3 | `ReverseManyToOneDescriptor.__get__` | related_manager_cls、宿主 instance |
| 4 | `create_reverse_many_to_one_manager` 内 `get_queryset/_apply_rel_filters` | core_filters、预取缓存、known objects |
| 5 | `ReverseOneToOneDescriptor.__get__` | DoesNotExist → None → 专用异常 |
| 6 | `SQLCompiler.get_related_selections` | JOIN、扩展列、klass_info |
| 7 | `RelatedPopulator.populate` | 行切片、目标 pk 是否 None、setter |
| 8 | `QuerySet._prefetch_related_objects` | 主缓存完成后的时机 |
| 9 | `query.get_prefetcher/prefetch_one_level` | 预取器、六元组、rel_obj_cache |
| 10 | related manager `get_prefetch_querysets` | 批量过滤与反向缓存填充 |

正向 N+1 的典型栈：

```text
模板/列表推导读取 task.project
→ ForwardManyToOneDescriptor.__get__ → get_object
→ QuerySet.get → QuerySet._fetch_all → SQLCompiler.execute_sql
```

select_related 返回时：

```text
ModelIterable.__iter__ → Task.from_db
→ RelatedPopulator.populate → Project.from_db
→ FieldCacheMixin.set_cached_value
```

调试表达式：

```python
task.project_id
task._state.fields_cache
getattr(project, "_prefetched_objects_cache", {})
task._meta.get_field("project").is_cached(task)
project.tasks.core_filters
```

先在 `__get__` 中 Step Over 缓存读取，确认未命中后再 Step Into `get_object()`；select_related 实验要进入 `RelatedPopulator`，否则只看到 JOIN 而看不到 Python 对象如何连接。

## 12. 可重复测试数据库实验

以下测试类在测试数据库创建数据，不接触开发库：

```python
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from tasks.models import Project, Task

class RelationQueryCountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projects = [Project.objects.create(name=f"P{i}") for i in range(3)]
        for i, project in enumerate(cls.projects):
            Task.objects.create(title=f"T{i}", project=project)

    def names_without_optimization(self):
        tasks = list(Task.objects.order_by("id"))
        return [task.project.name for task in tasks]

    def test_forward_n_plus_one(self):
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.names_without_optimization(), ["P0", "P1", "P2"])
        self.assertEqual(len(ctx), 4)

    def test_select_related(self):
        with CaptureQueriesContext(connection) as ctx:
            tasks = list(Task.objects.select_related("project").order_by("id"))
            names = [task.project.name for task in tasks]
        self.assertEqual(len(ctx), 1)
        self.assertIn("LEFT OUTER JOIN", ctx[0]["sql"])

    def test_prefetch_related(self):
        with CaptureQueriesContext(connection) as ctx:
            tasks = list(Task.objects.prefetch_related("project").order_by("id"))
            names = [task.project.name for task in tasks]
        self.assertEqual(len(ctx), 2)

    def test_reverse_prefetch(self):
        with CaptureQueriesContext(connection) as ctx:
            projects = list(Project.objects.prefetch_related("tasks").order_by("id"))
            counts = [len(project.tasks.all()) for project in projects]
        self.assertEqual((len(ctx), counts), (2, [1, 1, 1]))
```

`CaptureQueriesContext` 源码会临时设置 `force_debug_cursor=True`、先 `ensure_connection()`，记录 `connection.queries_log` 的起止位置，并暂时断开 request_started 的 reset_queries。它不是 monkeypatch ORM，也不是根据字符串猜查询；测试结束恢复原调试状态。

## 13. 常见误区

1. **“`project.tasks` 已经是任务列表。”** 它是绑定 project 的 Manager。
2. **“FK 的 id 与对象缓存是同一处。”** 一个在 `__dict__`，一个在 `_state.fields_cache`。
3. **“select_related 与 prefetch 只是语法不同。”** 一个 JOIN 同行装配，一个分批查询后 Python 归并。
4. **“prefetch 后所有 related manager 方法都零 SQL。”** 要看方法是否复用预取 QuerySet/缓存，新的独立过滤不能想当然。
5. **“一对一可空，所以反向缺失返回 None。”** 反向描述符抛专用异常。
6. **“M2M 是目标表加一列。”** 实际通过 through 表。
7. **“SQL 越少越好。”** 还需考虑行膨胀、数据宽度、内存和数据库执行计划。

## 14. 熟练使用清单

- [ ] 循环访问关系前，先用 SQL 捕获确认是否有 N+1。
- [ ] 能解释字段缓存和预取集合缓存分别在哪里。
- [ ] 单值关系能判断 select_related 与 prefetch 的成本形态。
- [ ] 多值关系优先考虑 prefetch，并检查自定义过滤与 to_attr 行为。
- [ ] 修改关系后知道是否需要刷新/清理内存快照，而不盲目依赖旧缓存。
- [ ] 优化报告包含数据量、捕获区间、SQL 数和结果正确性。

## 15. 自测与独立任务

自测：

1. 为什么 `task.project_id` 不查库，而 `task.project` 可能查库？
2. `Project.tasks` 的 `core_filters` 何时绑定到当前 Project？
3. select_related 如何通过一行数据同时创建 Task 和 Project？
4. prefetch 的六元组中两个 attr callable 分别做什么？
5. 为什么反向一对一缺失和可空 FK 的 Python 结果不同？
6. M2M 预取为什么需要 `_prefetch_related_val_*`？

独立任务：在测试数据库中给每个 Project 创建 0、1、3 个任务，比较 `select_related("project")` 与 `prefetch_related("project")` 的结果宽度、SQL 数和缓存；再用 `Prefetch("tasks", queryset=Task.objects.filter(is_done=False), to_attr="todo_tasks")` 验证过滤集合和 to_attr 类型。

## 16. 已执行验证与学习者待验证

### 本讲编写时已执行

- 在独立 `:memory:` SQLite 进程中创建 auth_user、Project、Task 三表和上述 3×1 数据；未运行项目迁移，未接触开发库写入。
- 实测：正向未优化 4 SQL，select_related 1 SQL（LEFT OUTER JOIN），prefetch 正向 2 SQL；反向未优化 4 SQL，prefetch 反向 2 SQL。
- 第一次隔离实验漏建 auth_user 表，SQLite 正确报告 `no such table: main.auth_user`；补齐隔离 schema 后成功。这说明手工建表实验要覆盖模型所有 FK，即使该列为 NULL。

### 学习者待验证

- [ ] 在 VS Code 中观察 None 外键没有目标 SELECT，但有 fields_cache 写入。
- [ ] 比较 `project.tasks.all()` 与在预取后构造全新 `Task.objects.filter(project=project)` 的 SQL 数。
- [ ] 用动态 M2M 测试模型验证 through 表及 `_prefetch_related_val_*`，不要修改本项目业务模型。

## 下一讲

[第 11 讲：聚合、保存、刷新、删除与约束边界](11-aggregation-write-transactions.md)。

第 11 讲把 `Count("tasks")` 的反向关系聚合与 INSERT/UPDATE/DELETE 联系起来，并区分 Python 校验、模型 full_clean 和数据库约束。