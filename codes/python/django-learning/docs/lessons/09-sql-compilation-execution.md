# 第 09 讲：从 lookup 到 SQL、游标与模型实例

## 目标与边界

本讲拆开第 08 讲的 `_fetch_all()`：过滤条件怎样成为表达式树，表和 JOIN 怎样登记，编译器怎样生成参数化 SQL，SQLite 驱动怎样执行，最后怎样把元组行恢复成 `Task` 实例。

完成后应能：

- 从 `filter(project__name__icontains="Alpha")` 追踪到 `IContains`；
- 解释 `WhereNode`、`Col`、`Lookup`、`Join` 和 `alias_map` 的关系；
- 阅读 `SQLCompiler.get_select()/as_sql()` 的主要输入输出；
- 区分 SQL 模板、参数元组、驱动占位符和调试日志；
- 追踪 converter、`ModelIterable`、`Model.from_db()` 的状态变化；
- 知道哪些查询不经过普通 SELECT/ModelIterable 路径。

边界：聚合只作为编译器分支示例，系统展开在第 11 讲；`select_related` 的行组装在第 10 讲；写编译器也在第 11 讲；事务留第 20 讲。

## 1. 架构位置与本讲主线

| 层 | 模块与对象 | 核心输入 → 输出 |
| --- | --- | --- |
| 查询语义 | `django.db.models.sql.query.Query` | 关键字过滤 → 路径、JoinInfo、WhereNode |
| 条件表达式 | `lookups.Lookup`、`expressions.Col`、`where.WhereNode` | 字段与值 → 可编译表达式 |
| 表结构 | `sql.datastructures.BaseTable/Join` | 表别名、连接字段、INNER/LEFT OUTER |
| SQL 编译 | `sql.compiler.SQLCompiler` | Query + connection → SQL 字符串与参数 |
| 后端执行 | `db.backends.utils.CursorWrapper`、SQLite wrapper | SQL/params → DB-API 游标 |
| 行转换 | `SQLCompiler.results_iter()` | 驱动行 → 转换后的 Python 值 |
| 模型恢复 | `query.ModelIterable`、`base.Model.from_db` | 行 → 已持久化状态的模型实例 |

源码定位以符号为准；本机 Django 5.2.19 中 `ModelBase` 等行号仅供快速跳转，不能代替阅读当前实现。

## 2. 项目入口与端到端调用链

以当前模型的一条查询为例：

```python
qs = (
    Task.objects
    .filter(project__name__icontains="Alpha", is_done=False)
    .order_by("-id")
)
rows = list(qs)
```

端到端主线：

```text
Manager.filter → QuerySet._filter_or_exclude
  → Query.add_q(Q(...))
    → Query._add_q
      → Query.build_filter
        → solve_lookup_type
        → names_to_path / setup_joins / trim_joins
        → resolve_lookup_value（右侧若是表达式）
        → build_lookup → IContains(Col(...), rhs)
        → WhereNode.add(...)
  ↓ list(qs)
QuerySet._fetch_all → ModelIterable.__iter__
  → Query.get_compiler(using) → connection.ops.compiler(...)
  → SQLCompiler.execute_sql
    → as_sql
      → pre_sql_setup → get_select / get_group_by / split_having_qualify
      → get_from_clause → Join.as_sql
      → compile(where) → Lookup.as_sql
      → 拼 ORDER BY / LIMIT 等，返回 (sql, params)
    → connection.cursor().execute(sql, params)
      → CursorWrapper → SQLiteCursorWrapper → sqlite3
  → results_iter → get_converters / apply_converters
  → Model.from_db(db, field_names, values)
  → RelatedPopulator（有 select_related 时）
  → 设置 annotation 属性，yield Task
  → QuerySet._result_cache = [...]
```

`filter()` 阶段已经建立许多结构化信息，但并未生成或执行完整 SQL；`as_sql()` 是编译，不是执行。

## 3. lookup 解析：先认字段路径，再认变换与操作符

### 3.1 本机没有 Query.resolve_lookup()

Django 5.2.19 的 `django.db.models.sql.query.Query` 中**不存在**名为 `resolve_lookup()` 的方法。本讲使用真实符号：

- `solve_lookup_type()`：初步拆解字段部分和 lookup 部分；
- `names_to_path()`：沿 `_meta` 和 `PathInfo` 遍历字段/关系；
- `resolve_lookup_value()`：解析右侧表达式及 list/tuple 中的表达式；
- `resolve_ref()`：把 `F()`、聚合等字段引用解析为表达式，不是统一的 filter 入口；
- `build_lookup()`：把剩余 transform/lookup 名称变成 Lookup 实例。

如果在网络文章或旧笔记中看到 `resolve_lookup`，调试时应先 grep 当前源码，而不是虚构一层调用。

### 3.2 solve_lookup_type 与 names_to_path

`solve_lookup_type("project__name__icontains")` 先按 `LOOKUP_SEP="__"` 分段。若不是 annotation，则调用 `names_to_path()`：

```text
"project" → Task._meta.get_field → ForeignKey → PathInfo(direct=True)
"name"    → Project._meta.get_field → CharField，停止字段路径
剩余      → ["icontains"]
```

`names_to_path()` 返回路径、最终字段、目标字段和剩余名字。字段路径未命中时会保留候选作为 transform/lookup；完全无法解析字段名则抛 `FieldError`，并在可用选项中列出字段、annotation、filtered relation。

`setup_joins()` 再把每个 `PathInfo` 变为 `Join`，通过 `Query.join()` 登记到 `alias_map`；正向 ForeignKey 的目标列若已经位于当前表，`trim_joins()` 可删除不必要的 JOIN。例如只过滤 `project=project_obj`，通常直接用 `tasks_task.project_id`，不需要连接 Project 表。

`build_filter()` 还处理 Q 嵌套、关系对象类型检查、`exclude()` 的多值关系子查询、NULL 语义和 JOIN promotion/demotion。不能把任何 `exclude(project__tasks__...)` 都想成简单 `NOT JOIN`。

### 3.3 build_lookup 的决策

`build_lookup(lookups, lhs, rhs)` 的输入左侧通常是 `Col` 或 transform 表达式，右侧是 Python 值或表达式：

1. 没有显式 lookup 时使用 `exact`；
2. 中间名字优先经 `try_transform()` 包装左侧；
3. 最后名字先查 `lhs.get_lookup()`，找不到再尝试 transform + `exact`；
4. 实例化 `lookup_class(lhs, rhs)`；
5. `exact=None`/`iexact=None` 转成 `isnull=True`，其他不允许 None 的 lookup 抛 `ValueError`。

`Lookup.__init__()` 会准备左右值。`FieldGetDbPrepValueMixin` 等 mixin 再根据字段和连接生成 DB 参数；例如外键过滤可委托目标主键字段处理 Python 对象对应的键值。

## 4. WhereNode：条件树，不是字符串列表

`Query.where` 是 `WhereNode`，它继承通用 `tree.Node`。每个节点包含：

- `children`：Lookup、其他 Node 或可编译条件；
- `connector`：`AND`、`OR`、`XOR`；
- `negated`：节点级取反；
- `conditional=True`：可作为条件使用。

`WhereNode.as_sql(compiler, connection)` 递归 `compiler.compile(child)`，按连接符拼接并收集参数。它还处理：

- `EmptyResultSet` 与 `FullResultSet` 的恒假/恒真化简；
- 多子节点和 `resolved` 状态下的括号；
- `NOT` 的括号；
- 不支持 XOR 的后端改写；
- 编译前 `split_having_qualify()` 把普通 WHERE、聚合 HAVING、窗口 QUALIFY 条件分组。

本讲项目例子中可观察到 `WhereNode.children` 含 `Exact` 和 `IContains`。`BooleanField` 的 False 条件在 SQLite 上表现为 `NOT "tasks_task"."is_done"`，不必机械等同于 `= 0`。

## 5. 表、别名与 JOIN

`Query.alias_map` 是核心结构，值通常是：

- `BaseTable`：基础表；
- `Join`：带父别名、表别名、连接类型、join field、nullable 等信息的连接。

`alias_refcount` 标记哪些表仍被表达式引用，`table_map` 维护表名到别名列表，`used_aliases` 影响复用。`SQLCompiler.get_from_clause()` 只编译引用计数非零的表，并依次调用 `compiler.compile(from_clause)`。

`Join.as_sql()` 生成：

```text
INNER JOIN tasks_project
ON (tasks_task.project_id = tasks_project.id)
```

连接类型不只是字段 `null=True` 的静态映射，还会受过滤语义、`isnull`、排除和 JoinPromoter 影响。`select_related("project")` 的可空外键常见 LEFT OUTER JOIN；对 `project__name` 的等值过滤又可能要求 INNER JOIN。应以具体 Query 的 `alias_map` 和最终 SQL 为准。

## 6. SQLCompiler.get_select：不仅生成 SELECT 列

`Query.get_compiler()` 通过 `connection.ops.compiler(self.compiler)` 选择当前后端编译器。普通 SELECT 编译之前，`setup_query()`/`pre_sql_setup()` 调用 `get_select()`。

`get_select()` 返回三元组：

1. `select`：每项 `(expression, (sql, params), alias)`；
2. `klass_info`：模型类、模型字段在结果行中的位置、相关模型的嵌套信息；
3. `annotation_col_map`：annotation 名称到列位置。

它负责：

- 默认选取模型 concrete fields，或使用 `values()` 等显式选择；
- 将 annotation 放入结果列；
- 调用 `get_related_selections()` 扩展 select_related 的列和关系装配信息；
- 逐项 `self.compile(expression)`；
- 为 SQL 组合查询等需要的情况补列别名。

因此编译器不仅产生文本，还为结果对象恢复保存“第几列属于哪个模型”的地图。只观察 SQL 字符串会漏掉一半职责。

## 7. SQLCompiler.as_sql：后端无关骨架 + 方言节点

`SQLCompiler.compile(node)` 优先寻找节点的 `as_<vendor>()`，例如 `as_sqlite()`；否则调用 `node.as_sql()`。这意味着 ORM 并非用一套完全相同的 SQL 文本覆盖所有数据库。

`as_sql()`（约 755 行起）的主要阶段：

```text
pre_sql_setup
  → SELECT 表达式、排序、WHERE/HAVING/QUALIFY 分离、GROUP BY
组合查询？ → get_combinator_sql
QUALIFY？  → get_qualify_sql
否则：
  get_distinct / get_from_clause
  compile(where)、compile(having)
  拼 SELECT 列、FROM/JOIN、WHERE、GROUP BY、HAVING
处理 EXPLAIN、ORDER BY、LIMIT/OFFSET、FOR UPDATE
  → " ".join(result), tuple(params)
finally 恢复编译前的 alias_refcount
```

它返回 `(sql, params)`，不是只有 SQL。参数顺序与 SELECT 子查询、JOIN 限制、WHERE、GROUP BY、HAVING、ORDER BY 各片段的编译顺序一致。

`EmptyResultSet` 时，`execute_sql()` 可直接返回空迭代而不访问数据库；某些聚合又要求即使空结果也执行。故“所有 QuerySet 都必然发 SQL”同样不准确。

## 8. 参数化：值不进入 SQL 结构

在内存 SQLite 上对本讲查询执行 `qs.query.sql_with_params()`，观察到：

```text
SQL：... "tasks_project"."name" LIKE %s ESCAPE '\' ...
params：("%Alpha%",)
```

`Exact`/`IContains` 的 `process_rhs()` 对直接值产生 `%s` 占位和参数；SQL 结构由字段元数据与表达式类型决定，用户字符串位于参数中。`icontains` 的通配符包装和转义也由 lookup 处理。

**不要混淆三种表示：**

1. `qs.query.sql_with_params()`：适合观察参数边界；
2. `str(qs.query)`：为了显示把参数代入字符串，源码明确警告引号不一定正确，不能复制为执行安全依据；
3. `connection.queries` 的 `"sql"`：调试游标通过 `last_executed_query()` 形成的展示，通常已代入值，不等于线上驱动发送了一条无参数 SQL。

SQLite 的 `SQLiteCursorWrapper.execute()` 再把 Django format 风格的 `%s` 转为 DB-API sqlite3 支持的 `?`，并调用 `super().execute(query, params)`。不同后端有不同占位与适配规则，但参数化原则相同。

## 9. backend execute 与结果读取

普通 SELECT 的 `SQLCompiler.execute_sql()`：

1. `as_sql()` 编译；
2. `connection.cursor()`（或 chunked cursor）；
3. `cursor.execute(sql, params)`；
4. 按 `MULTI/SINGLE/ROW_COUNT/CURSOR/NO_RESULTS` 选择读取方式；
5. 普通 MULTI 用 `cursor_iter()`，默认 `fetchmany(100)`，在迭代结束或异常时关闭游标。

`django.db.backends.utils.CursorWrapper` 负责 execute wrappers、损坏事务检查与数据库异常包装；`CursorDebugWrapper` 额外记录日志和耗时。SQLite wrapper 再完成方言占位符转换。

普通 `_fetch_all()` 使用非 chunked 路径，源码会把分块结果收集成 list；`iterator()` 才请求 chunked fetch，并受后端 `can_use_chunked_reads` 等能力限制。驱动分块读取、SQL LIMIT 和 QuerySet 缓存是三个独立概念。

## 10. converter：数据库值还不是最终字段值

`results_iter()` 从 `self.select` 得到表达式，调用 `get_converters()`：

- `connection.ops.get_db_converters(expression)` 提供后端转换；
- `expression.get_db_converters(connection)` 提供字段转换；
- `apply_converters()` 按结果列位置依次执行 `converter(value, expression, connection)`。

SQLite 对日期时间、布尔、UUID 等有后端转换函数。若值为 `None`，转换器需保留空值语义，而不是一律构造 Python 对象。

普通模型行的路径是：

```text
cursor tuples
  → backend/field converters
  → composite fields 整理（如有）
  → ModelIterable
  → Model.from_db
```

`values()` 使用 `ValuesIterable` 生成 dict，`values_list()` 使用元组相关 iterable，不调用 `Model.from_db()`；RawQuerySet 有 `RawModelIterable` 与自己的列映射。

## 11. Model.from_db：恢复实例并设置持久化状态

`ModelIterable` 使用 `klass_info` 找到主模型列区间，构造 `init_list`（attname 列表），执行：

```text
model_cls.from_db(db, init_list, row[start:end])
```

`Model.from_db()` 若只加载部分 concrete fields，用 `DEFERRED` 补齐未选字段，再通过 `cls(*values)` 创建实例，最后：

- `_state.adding = False`；
- `_state.db = db`；
- 未选字段没有强行填入假值，后续描述符可延迟加载。

随后 `RelatedPopulator.populate()` 可创建关系对象并写字段缓存；annotation 按列位置 `setattr()`；`_known_related_objects` 可补充已知关系。

这就是为什么查询返回的 `Task` 不是“普通新对象但碰巧有 id”：其状态明确来自哪个数据库、不是 adding，保存和关系行为都依赖这些状态。

## 12. 不要夸称一切 SQL 都同一路径

| 操作 | 主要路径差异 |
| --- | --- |
| 普通模型 SELECT | `SQLCompiler` + `ModelIterable` + `from_db` |
| `values()/values_list()` | 同一编译器家族，不同 iterable，无模型实例 |
| `count()/aggregate()/exists()` | 改写/包装 Query，结果形态与读取方式不同 |
| `INSERT/UPDATE/DELETE` | `SQLInsertCompiler/SQLUpdateCompiler/SQLDeleteCompiler` 等 |
| `RawQuerySet` | `RawQuery._execute_query()` + `RawModelIterable` |
| `connection.cursor().execute()` | 用户直接 SQL，不自动获得 ORM lookup/模型恢复 |
| `SchemaEditor.execute()` | DDL 路径，服务于迁移和 schema 操作 |
| `bulk_create()` | 批量参数、RETURNING 能力、backend 分支，不等于逐对象 save |

本讲详细链路是普通 SELECT 主线，不是 ORM 唯一调用栈。

## 13. 重要异常与边界

- 字段路径无法解析：`FieldError`，发生在查询构建阶段，通常无需数据库。
- lookup/transform 不支持：`FieldError`，错误可能提示相近名字。
- 非 exact/iexact 的右侧为 None：`ValueError`；`isnull` 才明确表达 NULL 判断。
- 关系值类型不符：`ValueError`，不能把任意模型实例传给 `project`。
- SQL 三值逻辑：`NOT`、`exclude()`、nullable 外键不是简单 Python bool 取反，Django 会补 NULL 条件或子查询。
- `as_sql()` 会受后端 feature 限制，如不支持的锁、切片、窗口功能，可能抛 `NotSupportedError`。
- 游标执行失败会关闭游标并经后端异常体系包装；SQL 日志只能辅助定位，不能替代参数元组。
- `only()/defer()` 后访问未加载字段会新增查询；结果对象状态不能只看 `__dict__`。

## 14. VS Code 断点与调用栈

建议以短脚本或测试执行 `qs = Task.objects.filter(project__name__icontains="Alpha")`，在 `list(qs)` 前暂停。

| 顺序 | 模块与符号 | 观察重点 |
| --- | --- | --- |
| 1 | `sql.query.Query.solve_lookup_type` | `lookup_splitted`、annotation 分支 |
| 2 | `Query.names_to_path` | `PathInfo`、final_field、剩余 lookups |
| 3 | `Query.setup_joins` / `trim_joins` | joins 的建立与裁剪 |
| 4 | `Query.build_lookup` | lhs/rhs、lookup_class、None 改写 |
| 5 | `sql.where.WhereNode.as_sql` | children、connector、params 汇总 |
| 6 | `SQLCompiler.get_select` | select、klass_info、annotation 列图 |
| 7 | `SQLCompiler.get_from_clause` | alias_map/refcount、Join.as_sql |
| 8 | `SQLCompiler.as_sql` | 最终 SQL 与参数元组 |
| 9 | `SQLCompiler.execute_sql` | result_type、cursor、execute |
| 10 | `db.backends.sqlite3.base.SQLiteCursorWrapper.execute` | `%s` → `?` |
| 11 | `SQLCompiler.results_iter/apply_converters` | 原始行与转换后的行 |
| 12 | `base.Model.from_db` | field_names、DEFERRED、_state |

关键栈：

```text
list(qs) → _fetch_all → ModelIterable.__iter__
→ SQLCompiler.execute_sql → as_sql → cursor.execute
→ CursorWrapper._execute → SQLiteCursorWrapper.execute
→ sqlite3.Cursor.execute
```

返回时从 `results_iter` Step Into `Model.from_db`，观察 `_state.adding` 从类默认语义变为实例的 `False`。Step Into 过多时可在 `SQLCompiler.as_sql()` 用 Step Over 先看返回值，再单独重跑深入 `Join.as_sql()`。

## 15. 可重复测试数据库实验

以下示例在 Django 测试中执行，写操作发生在测试数据库。不要直接对开发 `db.sqlite3` 运行 create。

```python
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from tasks.models import Project, Task

class SQLPathExperiments(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.project = Project.objects.create(name="Alpha")
        cls.task = Task.objects.create(title="含 % 的标题", project=cls.project)

    def test_lookup_tree_and_params(self):
        qs = Task.objects.filter(project__name__icontains="Alpha")
        sql, params = qs.query.sql_with_params()
        self.assertIn("INNER JOIN", sql)
        self.assertIn("LIKE %s", sql)
        self.assertEqual(params, ("%Alpha%",))
        self.assertTrue(any(
            getattr(child, "lookup_name", None) == "icontains"
            for child in qs.query.where.children
        ))

    def test_execute_and_rebuild_model(self):
        qs = Task.objects.filter(pk=self.task.pk)
        with CaptureQueriesContext(connection) as ctx:
            task = qs.get()
        self.assertEqual(len(ctx), 1)
        self.assertFalse(task._state.adding)
        self.assertEqual(task._state.db, "default")
        self.assertIsInstance(task, Task)

    def test_values_does_not_build_model(self):
        row = Task.objects.values("id", "project_id").get(pk=self.task.pk)
        self.assertIs(type(row), dict)
        self.assertEqual(row["project_id"], self.project.id)
```

## 16. 常见误区

1. **“filter 的双下划线只是字符串 replace。”** 它经过字段路径、关系、transform、lookup 多层解析。
2. **“WhereNode 存 SQL 片段。”** 它存可编译表达式树和连接关系。
3. **“日志里有字面值，所以没有参数化。”** 日志是展示形式，执行前有独立 params。
4. **“get_select 只处理 SELECT 文本。”** 它还建立模型及 annotation 的列映射。
5. **“所有数据库生成完全相同 SQL。”** 编译器和表达式均有后端分支。
6. **“驱动行直接传给 Model。”** 先经过 converters，再经 iterable 和 from_db。
7. **“values/count/raw/DDL 都走 ModelIterable。”** 路径和结果类型不同。

## 17. 熟练使用清单

- [ ] 能从陌生 lookup 错误定位到字段路径还是操作符解析失败。
- [ ] 观察查询时优先保留 `sql_with_params()`，不只复制 `str(query)`。
- [ ] 能解释 `alias_map` 与 `alias_refcount` 对 FROM/JOIN 的影响。
- [ ] 能说明 `get_select()` 的三个返回值如何服务结果恢复。
- [ ] 能把游标、converter、iterable、from_db 的断点串起来。
- [ ] 面对慢查询先确认真实 SQL/参数/调用入口，再讨论索引与执行计划。

## 18. 自测与独立任务

自测：

1. `solve_lookup_type()` 与 `build_lookup()` 分别解决什么问题？
2. 为什么 `filter(project=p)` 常可裁剪 JOIN，而 `filter(project__name="P")` 不行？
3. `WhereNode.split_having_qualify()` 为什么不能把所有条件都留在 WHERE？
4. `get_select()` 为什么需要返回 `klass_info`？
5. SQLite 日志中 `%Alpha%` 出现在 SQL 文本里，为何仍称参数化？
6. `Model.from_db()` 设置了哪两个关键 `_state` 属性？

独立任务：在测试数据库中构造 `title__icontains` 含 `%`、`_`、反斜杠的任务标题，比较精确匹配和包含匹配结果；再分别打印 `sql_with_params()`、`str(query)` 和捕获日志，解释 LIKE 转义与参数化的区别。

## 19. 已执行验证与学习者待验证

### 本讲编写时已执行

- 使用 Python 3.12.16、Django 5.2.19，在独立进程将默认连接改为 `:memory:`，用 `SchemaEditor.create_model()` 创建隔离实验表，进程结束销毁；未写开发库。本讲的参数化实验只构造 Query 并调用 `sql_with_params()`，不需要执行 DDL；第 10～12 讲另有明确标注的内存迁移实验。
- 对示例调用 `sql_with_params()`：得到 `INNER JOIN tasks_project`、`IContains`、`Exact`，SQL 含 `LIKE %s`，参数为 `('%Alpha%',)`。
- 在本机 `Query` 源码检索确认没有 `resolve_lookup()`，并读取真实替代符号。

### 学习者待验证

- [ ] 执行上面的测试，检查自己数据与 SQL 方言输出。
- [ ] 在 SQLite wrapper 中观察转换后的 `?` 查询和独立 params。
- [ ] 用 `only("title")` 后访问 `project_id`，跟踪延迟字段查询。

## 下一讲

[第 10 讲：关系描述符、缓存与 select_related/prefetch_related](10-relations-query-optimization.md)。

第 10 讲聚焦关系访问器与查询数量：正向/反向描述符、related manager、字段缓存，以及 `select_related` 的 JOIN 行装配和 `prefetch_related` 的 Python 归并。