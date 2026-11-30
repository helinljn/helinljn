# 第 11 讲：聚合、保存、刷新、删除与约束边界

## 目标与边界

本讲连接项目的读聚合和写操作：`Project.objects.annotate(task_count=Count("tasks"))` 如何生成 GROUP BY，`Task.save()` 如何选择 INSERT/UPDATE，`update_fields` 与 `refresh_from_db()` 如何控制字段，以及删除 Project 时 `SET_NULL` 如何由 Collector 落地。

完成后应能：

- 区分 `annotate()` 的每行注解与 `aggregate()` 的整体汇总；
- 沿 `Aggregate → Func → SQLCompiler` 解释 Count、JOIN 和 GROUP BY；
- 跟踪 `save() → save_base() → _save_table() → _do_update/_do_insert()`；
- 判断 `update_fields` 的 SQL 和内存状态边界；
- 说明 `refresh_from_db()` 的查询、字段与缓存清理；
- 跟踪 Collector 的 `SET_NULL`、DELETE 和返回计数；
- 分清表单校验、`full_clean()`、数据库约束，不把它们互相替代。

**事务边界**：本讲只指出源码在何处使用 `atomic()`/`mark_for_rollback_on_error()`，便于理解一次调用的 SQL 组合。隔离级别、锁、死锁、嵌套事务、连接生命周期和并发写入留第 20 讲，不在此泛泛展开。

## 1. 架构位置与项目入口

| 模块 | 关键对象 | 项目入口/职责 |
| --- | --- | --- |
| `django.db.models.aggregates` | `Aggregate`、`Count` | `project_list` 的 `Count("tasks")` |
| `django.db.models.expressions` | `Func`、`F`、`Value`、`Col` | 可解析、可编译表达式 |
| `django.db.models.query` | `QuerySet._annotate`、`aggregate`、`_update`、`_insert` | 查询构建与写操作入口 |
| `django.db.models.sql.compiler` | `get_group_by`、SQLInsert/Update/DeleteCompiler | 聚合及 DML 编译 |
| `django.db.models.base` | `save`、`save_base`、`_save_table`、`refresh_from_db` | 单对象保存与刷新 |
| `django.db.models.deletion` | `Collector`、`SET_NULL` | 删除图收集与关联更新 |
| `django.forms.models` | `BaseModelForm._post_clean/save` | 当前 TaskForm 校验和保存 |
| `django.db.models.base` | `full_clean` 系列 | 显式模型校验 |

## 2. 项目聚合端到端调用链

当前 `project_list`：

```python
projects = (
    Project.objects
    .annotate(task_count=Count("tasks"))
    .order_by("name")
)
```

调用链：

```text
Count("tasks") 构造 Aggregate/Func 表达式（尚不查询）
    ↓
QuerySet.annotate → _annotate
    → Query.add_annotation(..., alias="task_count")
        → Aggregate.resolve_expression(query)
            → F("tasks") 路径解析，建立反向 Task JOIN
            → Count.output_field = IntegerField
    → 检测 contains_aggregate
    → 没有 values 分组时 Query.group_by = True
    ↓ 模板迭代
SQLCompiler.get_select
    → Project 默认字段 + COUNT(tasks_task.id) AS task_count
SQLCompiler.pre_sql_setup/get_group_by
    → 非聚合选择列成为 GROUP BY
as_sql
    → LEFT OUTER JOIN tasks_task ON project.id = task.project_id
    → GROUP BY project.id, project.name（本机 SQLite 实测）
    → ORDER BY project.name
ModelIterable
    → Project.from_db 主模型列
    → annotation_col_map → project.task_count = 当前行计数
```

SQL 结构由“每行一个 Project，附加任务数”决定，不是先查所有项目，再在 Python 循环中逐项目 count。

## 3. Aggregate/Count 表达式精读

### 3.1 关键对象与状态

`Aggregate` 继承 `Func`：

- `contains_aggregate=True` 供查询规划识别；
- `function/template` 决定 SQL 函数形态；
- `source_expressions` 保存参数表达式；
- `distinct/filter/default` 扩展语义；
- `resolve_expression()` 把 F、字段和子表达式解析到具体 Query；
- `get_group_by_cols()` 返回空，因为聚合结果本身不应再作为普通分组列。

`Count` 固定 `function="COUNT"`、`output_field=IntegerField()`、`empty_result_set_value=0`。`Count("*")` 把字符串星号变成 `Star()`；`Count("tasks")` 则解析反向关系到 Task 主键。Django 5.2.19 对 composite PK 有专门分支，不能一律描述为 `COUNT(*)`。

`Func.as_sql()` 编译每个 source expression，把 SQL 片段和参数填入 template。后端不支持 aggregate FILTER 时，`Aggregate.as_sql()` 会改写为 CASE/WHEN；这再次说明表达式不是简单 Python 计算器。

### 3.2 annotate 与 aggregate 不是一回事

- `annotate(task_count=Count("tasks"))`：保留 Project 行，为每个返回对象附加属性，常产生 GROUP BY。
- `aggregate(total=Count("id"))`：终结操作，返回 dict，整个查询一份汇总；`QuerySet.aggregate()` 调用 `query.chain().get_aggregation()`，可能包装子查询，不返回 Project QuerySet。
- `values("project").annotate(task_count=Count("id"))`：先明确 values 分组，再聚合，返回字典行。
- 方法顺序会影响 `group_by`：`annotate(...).values("name")` 与 `values("name").annotate(...)` 不可随意互换。

`QuerySet._annotate()` 会检查别名是否与模型字段冲突，复杂表达式没有 alias 也会报错。聚合过滤可生成 HAVING，普通行过滤通常在 WHERE；`WhereNode.split_having_qualify()` 负责拆分。

## 4. GROUP BY 的真实编译规则

`SQLCompiler.get_group_by(select, order_by)` 的输入还包括编译前的 having。`Query.group_by` 有三种形态：

- `None`：无 GROUP BY；
- `True`：按查询返回的非聚合列分组；
- tuple：最小分组表达式集合，常由 `values()` 形成。

编译器会收集 SELECT、ORDER BY、HAVING 所需的分组列，去重；若后端支持函数依赖优化，可按主键缩减。源码注释明确警告：`group_by` 是最小集合，后续 values、annotation、ordering、filter 都可能改变它。

本项目空项目必须保留，所以反向关系生成 LEFT OUTER JOIN，`COUNT(tasks_task.id)` 对无任务行的 NULL 计数为 0。若改成 INNER JOIN 或 `Count("*")`，语义需要重新验证，不能照搬。

多值关系同时 JOIN 可能使行数相乘。需要“已完成任务数”时优先明确 `filter=Q(tasks__is_done=True)`；跨多个多值关系时考虑 `distinct=True` 或独立子查询，并以实际数据和执行计划验证。

## 5. 保存总入口：save 做了什么，不做什么

当前创建视图：

```text
TaskForm.is_valid()
→ form.save(commit=False) 得到未保存 Task
→ task.owner = request.user
→ task.save()
    → _prepare_related_fields_for_save
    → 选择 using，检查 force_insert/update 与 update_fields 组合
    → save_base
```

`save()` 负责公开参数与关系对象预检查。`update_fields`：

- 空集合直接返回，连 pre_save/post_save 信号也跳过；
- 转为 frozenset，拒绝不存在、M2M、PK、非 concrete 字段；
- 对从同库加载的 deferred 实例，未显式给 update_fields 时可能自动限定到已加载字段。

**`save()` 不自动调用 `full_clean()`**。这是有意的 API 分工，不是“模型字段有 max_length，所以任何 save 都会先跑表单校验”。

`save_base()`：

1. 处理 proxy 对应的 concrete model；
2. 发送 `pre_save`；
3. 有父表时用 `transaction.atomic(savepoint=False)`，否则 `mark_for_rollback_on_error()`；
4. `_save_parents()`（具体继承时）；
5. `_save_table()` 当前表；
6. 成功后设置 `_state.db=using`、`_state.adding=False`；
7. 发送 `post_save`，`created` 由本次是否更新决定。

这里的事务管理防止父表多写处于半完成状态，并不保证任意业务序列都自动原子。

## 6. _save_table：INSERT/UPDATE 决策不是简单看 adding

`_save_table()` 输入包含 raw、cls、force_insert、force_update、using、update_fields，核心步骤：

1. 找出本表非 PK、非 generated 字段；有 update_fields 则按 `name` 或 `attname` 过滤；
2. 必要时由 PK 字段生成/获取主键，检查无 PK 的强制更新；
3. 新对象且所有 PK 有 default/db_default 时可走 INSERT 优化；
4. 有 PK 且未 force_insert：先 `_do_update()`；
5. 未更新成功则 `_do_insert()`；
6. 返回 `updated` 布尔供 save_base 的信号和状态使用。

因此，手工指定已有 PK 的新对象也可能先 UPDATE 再 INSERT；不能只看 `_state.adding` 就预测 SQL。`QuerySet.create()` 传 `force_insert=True`，其主路径直接 INSERT，与普通 `obj.save()` 要区分。

### _do_update

`_do_update()` 以 `cls._base_manager.using(using).filter(pk=pk_val)` 创建条件，并构造 `(field, None, value)` 三元组，经 `filtered._update(values)` 进入 `UpdateQuery` 和 `SQLUpdateCompiler`。

- 影响行数大于 0 返回 True；
- 没有可更新值时，按 update_fields 或行存在性处理；
- `select_on_save` 可增加 EXISTS 检查；
- `force_update` 或 `update_fields` 更新 0 行时抛 `DatabaseError`，避免假装保存成功。

### _do_insert

`_do_insert()` 调 `manager._insert([self], fields=..., returning_fields=...)`，走 InsertQuery/SQLInsertCompiler。后端支持时以 RETURNING 取数据库生成字段，例如本机 SQLite 新 Task 返回 id。字段 `pre_save()` 在取值阶段参与，不是表单 clean。

## 7. update_fields：限制 SQL，不自动同步其他内存字段

本讲内存实验：将已加载 Task 同时改为 `title="changed"`、`is_done=True`，执行：

```python
task.save(update_fields=["title"])
```

捕获到的 UPDATE 只包含：

```sql
UPDATE tasks_task SET title = ... WHERE id = ...
```

`is_done` 没有 UPDATE。对象内存中的 `is_done` 仍暂时是 True，数据库中的值未按它更新。随后 `refresh_from_db()` 才恢复数据库值。

这把三个状态分开：

- Python 对象字段；
- SQL UPDATE 列集合；
- 数据库当前行。

不要为“减少写入”随手传 update_fields 而忘记同一对象还被其他代码修改。并发下它也不是自动的乐观锁；没有版本条件就仍可能覆盖同列的其他写入。

## 8. refresh_from_db：重新查询并管理缓存

`refresh_from_db(using=None, fields=None, from_queryset=None)`：

1. fields 为 None 时清空 `_prefetched_objects_cache`；指定字段时只移除对应预取项；
2. fields 中不允许 `__` 关系/transform；
3. 默认从 `_base_manager` 加 instance hint，按 `pk=self.pk` 查询；
4. 指定 fields 用 `.only(*fields)`；否则重新加载所有非 deferred 字段；
5. `.get()` 得到数据库实例，零条/多条异常沿用 QuerySet.get；
6. 把加载值逐个 `setattr()` 回当前对象；
7. 对 FK 复制或清理关系缓存，清相关反向/私有关系缓存；
8. 更新 `_state.db`。

`fields` 的元素会传给 `QuerySet.only()`，因此 `project` 与 `project_id` 最终都应按外键的 `attname`（`project_id`）选择；`refresh_from_db()` 复制 concrete fields 时也检查 `field.attname`。不要传 `project__name` 期待递归刷新。它不会替代显式重新 prefetch，也不是事务快照控制工具。

延迟字段描述符正是调用 `refresh_from_db(fields=[field_name])` 来补值。

## 9. Collector/delete/SET_NULL

### 9.1 Model.delete 入口

`Model.delete()` 先要求 PK 非空，选择写库，然后：

```text
Collector(using, origin=self)
→ collector.collect([self], keep_parents=...)
→ collector.delete()
```

`collect()` 遍历模型的候选反向关系，根据 `field.remote_field.on_delete` 决定：

- CASCADE：收集关联对象并递归；
- SET_NULL：`collector.add_field_update(field, None, sub_objs)`；
- SET_DEFAULT / SET(value)：登记相应字段值；
- PROTECT / RESTRICT：在适当时抛异常；
- DO_NOTHING：跳过 Collector 动作，数据库约束仍可能阻止删除。

它还会收集父类关系、跟踪依赖、识别 fast delete，避免不必要的对象加载和信号。`on_delete` 是 Django 层策略声明，不等于数据库 DDL 一定自动拥有同样的 ON DELETE 行为。

### 9.2 delete 执行阶段

`Collector.delete()`：

1. 对象按 PK 排序、模型按依赖排序；
2. 单对象无依赖可 fast delete，直接 DELETE；
3. 一般路径在 `transaction.atomic(savepoint=False)` 中发送 pre_delete；
4. 执行 fast deletes；
5. 对 `field_updates` 执行 QuerySet.update 或 UpdateQuery.update_batch；
6. 逆序实例集合并按模型 DELETE；
7. 发送 post_delete，已收集对象的 PK 设为 None；
8. 返回 `(总删除数, {model_label: count})`。

当前 `Task.project = ForeignKey(Project, on_delete=SET_NULL, null=True)`，删除 Project 时先 UPDATE Task.project_id=NULL，再 DELETE Project。返回值**不包含 SET_NULL 更新的任务数**。

本讲隔离实验中删除一个含 2 任务的 Project，返回 `(1, {"tasks.Project": 1})`，之后两个任务均为 NULL。当前 SQLite 捕获到的 4 条语句依次是 `BEGIN`、`UPDATE tasks_task SET project_id=NULL ...`、`DELETE FROM tasks_project ...`、`COMMIT`；这条路径没有先 SELECT 关联任务。事务控制语句是否出现在捕获结果中取决于后端和捕获方式，不要以固定 SQL 数替代机制理解，也不要把其他后端或含 CASCADE 的对象图套成同一序列。

`QuerySet.delete()` 也使用 Collector，但 origin 是 QuerySet；`_raw_delete()` 则是内部快速路径，不做级联与信号，不能当公开等价替换。

## 10. 表单、full_clean 与数据库约束

### 10.1 当前 TaskForm 的层次

`TaskForm` 是 ModelForm，字段为 title/project/is_done，`clean_title()` 增加至少 3 字符业务规则。`is_valid()` 的典型顺序：

```text
表单字段 to_python/validate → Form.clean / clean_title
→ BaseModelForm._post_clean
    → construct_instance 把 cleaned_data 写入 Task
    → 计算不在表单、校验失败等字段的 exclude
    → instance.full_clean(exclude=..., validate_unique=False)
    → instance.validate_unique(exclude=...)
→ 保存阶段 form.save() 才调用 instance.save()
```

`owner` 不在表单字段中，创建视图在 `commit=False` 后另行赋值。表单校验通过并不自动完成授权；视图更新/删除时用 `owner=request.user` 的查询限制才是对象权限边界。

`full_clean()` 依次汇集：

- `clean_fields()`：字段类型、blank、validators 等；
- `clean()`：模型级自定义校验；
- `validate_unique()`：唯一性查询；
- `validate_constraints()`：模型 constraints 的 Python 校验。

它抛 `ValidationError`，可修改 cleaned 字段值；数据库执行失败则常是 `IntegrityError` 等 DatabaseError。两者处理路径不同。

### 10.2 为什么还需要数据库约束

Python 校验可能未调用、字段被 exclude、数据来自 bulk/raw/其他服务，且“先 SELECT 检查唯一再 INSERT”存在并发竞争。数据库 PK、UNIQUE、FK、CHECK、NOT NULL 才是持久层最终防线。

但当前 CharField(max_length=200) 在 SQLite 的 VARCHAR(200) 并不等同于可靠的长度 CHECK。不要假设所有 Field 参数在所有后端都会生成同样约束；应检查迁移和实际 DDL。

反过来说，数据库约束也不替代友好表单校验：表单可提前汇总错误，数据库错误通常发生在保存时。常用策略是表单/full_clean 提供体验，数据库保证完整性，保存处处理不可消除的竞争异常。

## 11. 重要异常与边界

- `update_fields=[]`：静默跳过保存及信号；要确认调用方预期。
- `update_fields` 含未知/PK/M2M：`ValueError`。
- 无 PK 强制 UPDATE：`ValueError`；有 PK 但目标行不存在：`DatabaseError`（force_update/update_fields 情形）。
- 关联未保存对象：保存前 `ValueError`，防止外键静默变 NULL。
- 删除无 PK 对象：`ValueError`。
- `SET_NULL` 必须 `null=True`，否则系统检查 `fields.E320`，数据库也无法合法写 NULL。
- `refresh_from_db()` 的目标已删除：`DoesNotExist`；fields 带 `__`：`ValueError`。
- `save()` 不 full_clean；`QuerySet.update()/bulk_create()` 也不是逐对象 ModelForm 校验。
- 聚合中多值 JOIN 可能重复计数；Count distinct 也不是解决一切笛卡尔膨胀的免费方案。

## 12. VS Code 断点与调用栈

| 顺序 | 模块与符号 | 观察重点 |
| --- | --- | --- |
| 1 | `aggregates.Count.resolve_expression` | source_expressions、反向路径、输出字段 |
| 2 | `query.QuerySet._annotate` | alias、contains_aggregate、group_by 状态 |
| 3 | `compiler.SQLCompiler.get_group_by` | select/order/having 对分组的影响 |
| 4 | `query.ModelIterable` annotation 赋值 | annotation_col_map 与 task_count |
| 5 | `base.Model.save` | update_fields 校验、using |
| 6 | `base.Model.save_base` | pre/post_save、_state、上下文管理器 |
| 7 | `base.Model._save_table` | pk_set、force 参数、UPDATE→INSERT 决策 |
| 8 | `base.Model._do_update/_do_insert` | values、rowcount、RETURNING |
| 9 | `base.Model.refresh_from_db` | only、字段复制、缓存清理 |
| 10 | `deletion.Collector.collect` | data、field_updates、fast_deletes |
| 11 | `deletion.SET_NULL` | field、sub_objs、None 登记 |
| 12 | `deletion.Collector.delete` | UPDATE 与 DELETE 的顺序及返回计数 |
| 13 | `forms.models.BaseModelForm._post_clean` | exclude、full_clean、validate_unique |

保存调用栈：

```text
task_create → ModelForm.save(commit=False) → task.save
→ Model.save_base → Model._save_table
→ _do_insert → QuerySet._insert → SQLInsertCompiler.execute_sql
→ CursorWrapper.execute
```

删除调用栈：

```text
task_delete / Project.delete → Collector.collect
→ SET_NULL → Collector.delete
→ QuerySet.update / UpdateQuery.update_batch
→ DeleteQuery.delete_batch → SQLDeleteCompiler
```

调试 `update_fields` 时重点查看 `_save_table` 中 `non_pks_non_generated` 在过滤前后的列表；不要只看最终 SQL 日志。

## 13. 可重复测试数据库实验

```python
from django.db import connection
from django.db.models import Count
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from tasks.models import Project, Task

class AggregationAndWriteTests(TestCase):
    def test_count_includes_empty_project(self):
        empty = Project.objects.create(name="empty")
        used = Project.objects.create(name="used")
        Task.objects.create(title="任务甲", project=used)
        Task.objects.create(title="任务乙", project=used)
        rows = list(Project.objects.annotate(
            task_count=Count("tasks")
        ).order_by("name"))
        self.assertEqual(
            [(p.name, p.task_count) for p in rows],
            [("empty", 0), ("used", 2)],
        )
        sql, params = Project.objects.annotate(
            task_count=Count("tasks")
        ).order_by("name").query.sql_with_params()
        self.assertIn("LEFT OUTER JOIN", sql)
        self.assertIn("GROUP BY", sql)
        self.assertEqual(params, ())

    def test_update_fields_and_refresh(self):
        task = Task.objects.create(title="old", is_done=False)
        task.title = "new"
        task.is_done = True
        with CaptureQueriesContext(connection) as ctx:
            task.save(update_fields=["title"])
        update_sql = [q["sql"] for q in ctx if q["sql"].startswith("UPDATE")]
        self.assertEqual(len(update_sql), 1)
        self.assertNotIn("is_done", update_sql[0])
        task.refresh_from_db()
        self.assertFalse(task.is_done)
        self.assertEqual(task.title, "new")

    def test_project_delete_sets_task_null(self):
        project = Project.objects.create(name="P")
        task = Task.objects.create(title="任务", project=project)
        deleted, detail = project.delete()
        task.refresh_from_db()
        self.assertIsNone(task.project_id)
        self.assertEqual(deleted, 1)
        self.assertEqual(detail, {"tasks.Project": 1})
```

这些写入只应通过 `manage.py test` 在测试数据库运行。聚合结果断言与 `sql_with_params()` 的结构断言分开：前者验证语义，后者验证 JOIN/GROUP BY 和参数边界。

## 14. 常见误区

1. **“Count('tasks') 是 Python len。”** 它是 SQL 聚合表达式。
2. **“annotate 与 aggregate 都返回带属性的模型。”** 后者通常返回单个 dict。
3. **“有 id 就 UPDATE，无 id 就 INSERT。”** force 参数、默认值、行是否实际存在都会影响。
4. **“update_fields 会把对象的改动自动挑选正确。”** 它只按指定集合更新，其他改动仍在内存。
5. **“refresh_from_db 会刷新整个关系树。”** 它刷新当前对象字段并清相应缓存，不是任意深度递归。
6. **“SET_NULL 由 Python 逐个 task.save()。”** Collector 可批量 UPDATE，且返回删除数不含更新数。
7. **“ModelForm.is_valid 后数据库约束不再必要。”** 并发、绕过表单和后端差异都要求 DB 防线。

## 15. 熟练使用清单

- [ ] 聚合需求出现时先确定要每行注解还是整体 dict。
- [ ] 查看聚合 SQL 时同时检查 JOIN、GROUP BY、HAVING 和返回行映射。
- [ ] 对保存性能优化前先明确是单对象 save、QuerySet.update 还是批量 INSERT。
- [ ] 使用 update_fields 后处理未保存的内存改动和缓存一致性。
- [ ] 删除前查看所有反向 on_delete，不只看被删除模型本身。
- [ ] 业务写入同时设计友好校验、数据库约束和 IntegrityError 处理。

## 16. 自测与独立任务

自测：

1. 为什么当前 Count 对空 Project 返回 0？
2. `group_by=True` 与 values 产生的 tuple 有何区别？
3. `save_base()` 在 `_save_table()` 前后分别改变/发送什么？
4. 为什么普通新对象与 `QuerySet.create()` 的 UPDATE/INSERT 路径可能不同？
5. `refresh_from_db(fields=["title"])` 对未指定 FK 缓存应怎样处理？
6. 删除 Project 的返回计数为什么不含 SET_NULL 的任务？
7. full_clean 与数据库 UNIQUE 在并发下各能证明什么？

独立任务：在测试数据库中给 Project 添加“完成/未完成”任务，分别用 `Count("tasks", filter=Q(...))` 和 `Count("tasks", distinct=True)` 构造查询，比较 SQL 与结果；再用 force_update 更新已被另一 QuerySet 删除的行，观察异常和对象 `_state`。

## 17. 已执行验证与学习者待验证

### 本讲编写时已执行

- 在独立 `:memory:` SQLite 进程中创建必要三表，无开发库写入。
- 实测 `Count("tasks")`：LEFT OUTER JOIN + GROUP BY Project.id/name，空项目 0、两任务项目 2。
- 实测 update_fields：UPDATE 只含 title，refresh 后 is_done 回到数据库值。
- 实测删除：2 个任务被置 NULL，删除返回只计 1 个 Project。
- 实测 force_insert 创建：单条 INSERT ... RETURNING id。

### 学习者待验证

- [ ] 在 `_save_table()` 对一个手工指定 PK 的新对象跟踪 UPDATE→INSERT 分支。
- [ ] 使用 `only("title")` 加载后修改并保存，观察自动 update_fields。
- [ ] 为动态测试模型加 UniqueConstraint，比较 full_clean、冲突 save 与数据库错误类型。

## 下一讲

[第 12 讲：迁移状态、依赖图、DDL 执行与回滚边界](12-migrations.md)。

第 12 讲进入迁移系统：模型状态如何被序列化和比较，迁移依赖图如何形成执行计划，SchemaEditor 如何执行 DDL，以及本项目 0001～0004 的前进/回滚边界。