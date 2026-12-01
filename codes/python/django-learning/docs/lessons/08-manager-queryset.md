# 第 08 讲：Manager、QuerySet 链式构建与求值时机

## 目标与边界

本讲追踪 `Task.objects.select_related("project").order_by("-id").filter(...)` 如何变成一串轻量对象，以及何时真正执行 SQL。重点对象是 Manager、QuerySet、Query 和结果缓存，而不是 SQL 字符串拼接细节。

完成后应能：

- 解释 `BaseManager.from_queryset()` 如何把 QuerySet 方法代理到 Manager；
- 区分 `_chain()`、`_clone()` 与 `Query.chain()/clone()` 的职责；
- 判断 `__iter__`、`len()`、`bool()`、`repr()`、索引、切片的求值行为；
- 解释同一 QuerySet 缓存复用与克隆后缓存隔离；
- 沿当前 `task_list` 视图和分页器指出 COUNT 与当前页 SELECT 的位置。

边界：本讲不展开 lookup 解析、JOIN 编译、预取实现和写事务，分别留第 09～11、20 讲。

## 1. 架构位置与项目入口

| 模块 | 关键对象 | 输入 → 输出/职责 |
| --- | --- | --- |
| `django.db.models.manager` | `BaseManager.from_queryset`、`get_queryset`、`ManagerDescriptor` | 模型类访问 → 新 QuerySet |
| `django.db.models.query` | `QuerySet` | 查询声明、链式复制、求值与结果缓存 |
| `django.db.models.sql.query` | `Query` | 结构化查询状态：where、join、order、limit 等 |
| `django.db.models.sql.compiler` | `SQLCompiler` | Query → SQL 和参数，下一讲展开 |
| `django.core.paginator` | `Paginator.page/count`、`Page` | 总数查询、切片和当前页求值 |
| 项目 [tasks/views.py](../../tasks/views.py) | `task_list` | 本项目实际调用入口 |

`Manager` 是查询入口与定制点，`QuerySet` 是公开链式 API 和求值协调器，`Query` 是 SQL 语义状态树。把三者混称为“查询对象”会丢失重要的状态边界。

## 2. Manager.from_queryset：动态类型而非逐方法手写代理

### 2.1 默认 Manager 的构成

`Manager` 的声明位于 `django.db.models.manager` 约 176 行：

```python
class Manager(BaseManager.from_queryset(QuerySet)):
    pass
```

`BaseManager.from_queryset()` 使用 `type()` 动态创建一个子类，设置 `_queryset_class`，并把 `_get_queryset_methods()` 生成的代理方法放入类字典。

`_get_queryset_methods()` 遍历 QuerySet 的函数：

- 已有同名 Manager 方法不覆盖；
- 标记 `queryset_only=True` 的方法不复制；
- 默认不复制下划线私有方法，除非明确 `queryset_only=False`；
- 代理方法每次执行 `getattr(self.get_queryset(), name)(*args, **kwargs)`。

因此 `Task.objects.filter(...)` 并不是 Manager 自己持有过滤树，而是：

```text
Task.objects（ManagerDescriptor 返回管理器）
    → Manager.filter() 动态代理
        → self.get_queryset()
            → QuerySet(model=Task, using=self._db, hints=self._hints)
        → QuerySet.filter(...)
```

`QuerySet.as_manager()` 是对同一机制的另一种入口，并标记 `_built_with_as_manager`。注意管理器要进迁移必须 `use_in_migrations = True`（默认 False，见 `migrations/state.py:897-915`），且必须是模块级可导入的类；否则迁移状态里只会得到普通 `models.Manager()` 或直接跳过。

### 2.2 get_queryset 与数据库路由

`BaseManager.get_queryset()` 返回新 QuerySet，输入是 `model`、`_db` 和 `_hints`。`Manager.db` 未显式指定时调用 `router.db_for_read()`；`db_manager()` 通过浅复制管理器附加数据库与 hints，不全局污染原管理器。

`all()` 特意直接 `return self.get_queryset()`，而不是简单代理 `QuerySet.all()`。源码注释指出 related manager 有预取缓存需要保留；这提醒我们：不要机械假设所有 Manager 方法都只是同一种转发。

## 3. QuerySet 与 Query：两层状态

`QuerySet.__init__()`（约 282 行）建立以下状态：

| 状态 | 初始值 | 作用 |
| --- | --- | --- |
| `model` | 当前模型 | 结果模型及元数据来源 |
| `_db`、`_hints` | 数据库别名与路由提示 | 选择连接，不表示已连接/已查询 |
| `_query` | `sql.Query(model)` | 查询语义树 |
| `_result_cache` | `None` | `None` 表示未完整求值；list 表示缓存结果 |
| `_iterable_class` | `ModelIterable` | 把行转换成模型、字典或元组 |
| `_prefetch_related_lookups` | `()` | 主结果求值后的预取声明 |
| `_prefetch_done` | `False` | 防止同一 QuerySet 重复预取 |
| `_known_related_objects` | `{}` | related manager 等提供的已知关系对象 |
| `_for_write` | `False` | 强制写操作时选择写库 |

`Query.__init__()` 则创建 `alias_map`、`alias_refcount`、`table_map`、`where=WhereNode()`、`annotations={}` 等。`QuerySet` 的 `query` 属性还可能先落实 related manager 延迟的一个 filter，再返回 `_query`。

C++ 类比：QuerySet 像带执行策略和缓存的查询句柄，Query 像可复制的逻辑执行计划；但 Django 的对象可修改，复制语义必须具体看实现，不能按值对象想当然。

## 4. _chain/_clone：为什么链式调用通常不改原对象

### 4.1 两层复制

`QuerySet._chain()` 先调用 `_clone()`，再处理 `_sticky_filter`（主要服务多值关系过滤）。`_clone()`：

1. 用当前 model、`self.query.chain()`、db、hints 创建同类新 QuerySet；
2. 复制 `_sticky_filter`、`_for_write`、预取声明、`_iterable_class`、`_fields` 等；
3. 新对象构造时 `_result_cache` 回到 `None`。

`Query.clone()` 对 `__dict__` 浅复制后，专门复制 `alias_map`、`alias_refcount`、`table_map`、`where.clone()`、`annotations` 等容器；`select_related` 嵌套字典需要深复制。`Query.chain()` 再处理 sticky 状态、清空可复用 alias 集合，必要时切换为 Insert/Update/Delete Query 子类。

```text
qs0 = Task.objects.filter(is_done=False)
qs1 = qs0.order_by("-id")

qs0 ── Query0：is_done=False，缓存 C0（若已求值）
qs1 ── Query1：is_done=False + order_by，缓存 None
```

克隆不是 `deepcopy()` 整个对象图：表达式节点等可共享不可变或按需克隆的部分。`QuerySet.__deepcopy__()` 也明确不复制结果缓存。

### 4.2 典型链式方法做了什么

- `filter()/exclude()`：先判 `(args or kwargs) and self.query.is_sliced`，再 `_chain()` 并把 `Q` 加到新 Query 的 `where`；所以切片后**带条件**的 filter/exclude 抛 `TypeError`，**无参** `filter()` 不抛；
- `order_by()`：克隆后清旧排序、加新排序；已切片查询禁止重排。
- `select_related()/prefetch_related()`：克隆后修改 Query 的关系选择或 QuerySet 的预取声明。
- `all()`：返回 `_chain()`，即使结果缓存已存在，新 QuerySet 也不复用旧缓存。
- `count()`：缓存存在时返回缓存长度；否则走专门 COUNT 查询，不为了计数先加载全部模型。

这解释了“查询惰性”与“结果快照”是两件事：链式构建不执行 SQL；一旦某个具体 QuerySet 求值，它的缓存不会随数据库后续变化自动失效，但重新派生/重新查询可以得到新结果。

## 5. _fetch_all 与迭代协议

普通 QuerySet 的核心求值入口：

```text
QuerySet._fetch_all()
    若 _result_cache is None：
        _result_cache = list(self._iterable_class(self))
            → ModelIterable.__iter__
            → SQLCompiler.results_iter / execute_sql
            → Model.from_db ...
    若声明 prefetch 且尚未完成：
        _prefetch_related_objects()
        _prefetch_done = True
```

`QuerySet.__iter__()` 调用 `_fetch_all()`，再返回 `iter(self._result_cache)`。默认路径一次加载该 QuerySet 的结果列表；源码注释把内部再分为：

1. `execute_sql()` 用 `cursor_iter()` 和 `fetchmany()` 按块读驱动结果；
2. `results_iter()` 应用字段/后端转换；
3. `ModelIterable` 将行变成模型。

“按块 fetchmany”与“普通迭代不填充整表缓存”不是一回事。普通 `for task in qs` 最终仍由 `_fetch_all()` 构造 `_result_cache` list。需要流式/分块模型处理时用 `qs.iterator()`；它不通过同一 `_result_cache`，并对 prefetch 的 chunk_size 有额外约束。

`values()`、`values_list()` 会改变 `_iterable_class`，因此不会都经过 `Model.from_db()`。这些结果类型差异留第 09 讲继续核对。

## 6. len/bool/repr：看起来相似，语义不同

| 操作 | 未求值时的行为 | 已求值后 | 开发建议 |
| --- | --- | --- | --- |
| `list(qs)` / `for x in qs` | `_fetch_all()`，加载该查询全部结果 | 复用缓存 | 通用迭代 |
| `len(qs)` | `_fetch_all()` 后取 list 长度 | 复用缓存 | 后续确需整批对象时合适 |
| `bool(qs)` | `_fetch_all()` 后判断缓存非空 | 复用缓存 | 只判断存在性用 `exists()` 更直接 |
| `repr(qs)` | 对 `qs[:21]` 求值，最多显示 20 条和截断标记 | 若原 qs 已有缓存，切片直接读缓存 | 调试可能触发 SQL，日志慎用 |
| `qs.count()` | 独立 `COUNT` 查询 | 返回缓存长度 | 只需数量时避免 `len()` |
| `qs.exists()` | 专门存在性查询 | 有缓存时判断缓存 | 只需布尔时使用 |

`repr()` 的一个细节是：它先对原 QuerySet 做切片。未求值时会构造带 LIMIT 的克隆，原对象的 `_result_cache` 不会变成那 21 条；已完整求值时切片只读缓存。不要把调试输出产生的 SQL 误判为视图额外执行了一次完整查询。

## 7. 索引与切片：LIMIT/OFFSET 还是 Python 切片

`QuerySet.__getitem__()` 的规则：

1. 仅接受 int 或 slice；负索引、负切片边界抛 `ValueError`；
2. **原 QuerySet 已有缓存**：直接 `self._result_cache[k]`，无新 SQL；
3. 无缓存的切片：`_chain()` 后 `query.set_limits(start, stop)`；无 step 时返回仍是惰性的 QuerySet；
4. 带 step：先 `list(qs)`，再 Python `[::step]`，因此立即查询；
5. 无缓存的整数索引：克隆、设置 `[k, k+1)` 限制，立即 `_fetch_all()` 并返回第一条；不存在则抛 `IndexError`。

切片后的查询不能再 filter 或 reorder，因为限制一旦应用，语义已经改变。切片并不天然等于“立刻执行”，也不天然等于“只读内存”，取决于缓存与 step。

## 8. get 与 create：不是同一类操作

`QuerySet.get(*args, **kwargs)`：

- 派生过滤 QuerySet，可清除无副作用的排序；
- 通常设置 `MAX_GET_RESULTS = 21` 的上限；
- `len(clone)` 触发 SELECT；
- 恰好一条返回模型，零条抛 `Model.DoesNotExist`，多条抛 `Model.MultipleObjectsReturned`。

上限不是“只取一条”：Django 必须发现重复结果才能抛正确异常。唯一约束仍需由数据库/模型设计保证，`get()` 不是唯一性约束。

`QuerySet.create(**kwargs)`：

```text
obj = self.model(**kwargs)
self._for_write = True
obj.save(force_insert=True, using=self.db)
return obj
```

它执行 INSERT 并返回保存后的对象，不会先调用 `get()`，也不自动调用 `full_clean()`。`get_or_create()` 是更高层的复合操作，不等于 `get()` 与 `create()` 的无并发风险拼接；本讲只区分入口，写入细节见第 11 讲。

## 9. 项目入口：任务列表何时 SQL

当前 `task_list` 先构建：

```python
tasks = Task.objects.select_related("project").order_by("-id")
# 按 mine/status 再 filter
paginator = Paginator(tasks, 2)
page_obj = paginator.get_page(request.GET.get("page"))
```

到 `Paginator(...)` 构造结束，一般还没有任务 SQL；构造器只检查 ordered、保存配置。

`get_page()` 的源码主线为：

```text
get_page(number)
    → validate_number(number)
        → self.num_pages
            → self.count（cached_property）
                → tasks.count()：SELECT COUNT(...)
    → self.page(number)
        → validate_number 再读缓存的 num_pages/count，不重复 COUNT
        → bottom/top = 每页 2 条对应区间
        → 再次读 self.count，仍是缓存
        → self.object_list[bottom:top]
            → QuerySet 克隆 + set_limits，暂时仍未执行
        → Page(切片 QuerySet, ...)
    → render(...) / 模板 for task in tasks
        → Page.__iter__（Sequence 协议）/ __getitem__
        → 首次发现 object_list 不是 list：list(queryset)
        → SELECT 当前页，含 select_related project JOIN
```

因此，正常任务列表至少有两类任务查询：**总数 COUNT** 与 **当前页 SELECT**。`select_related` 避免每行访问 `task.project` 再单独查 Project；它不消除 COUNT，也不把“任务列表”变成创建 QuerySet 时立即查询。

边界：页码非法/越界仍可能先算总数再回退页码；后续在模板访问关系字段、认证用户、session 等也可能有各自 SQL。计数实验必须限定观察区间，不能笼统声称整个请求永远恰好两条 SQL。

## 10. 重要异常与边界

- `get()` 零条/多条使用当前模型的专属异常；调用方应处理，而不是把 `get()` 当 `filter().first()`。
- `create()` 的 `force_insert=True` 遇到冲突可能抛 `IntegrityError`。
- 已切片 QuerySet 继续 filter/order_by 抛 `TypeError`。
- 负数索引/切片边界不受支持；ORM 不会自动翻译成反向 SQL。
- 同一 QuerySet 第二次迭代使用缓存，不等于看到最新数据库状态；新 QuerySet 才会重新执行。
- `len(qs)` 与 `qs.count()` 对已缓存 QuerySet 结果相同，但未缓存时的数据库与内存成本不同。
- `bool(qs)` 会填充整批结果；只判断存在性应明确使用 `exists()`。
- `iterator()` 不使用普通 `_result_cache`，反复调用可重复查询；带 prefetch 时必须给正数 `chunk_size`。

## 11. VS Code 断点与调用栈

建议在 `manage.py shell` 或 Django 测试中先构造 QuerySet，再逐个操作；不要把所有操作写在一行，否则断点难以分辨。

| 顺序 | 模块与符号 | 观察重点 |
| --- | --- | --- |
| 1 | `manager.BaseManager._get_queryset_methods` 内 `manager_method` | 动态代理的 `name`、`self.get_queryset()` |
| 2 | `manager.BaseManager.get_queryset` | model、using、hints |
| 3 | `query.QuerySet._chain` 与 `_clone` | 新旧对象 id、Query id、缓存是否重置 |
| 4 | `sql.query.Query.clone` | where 和 alias_map 的复制 |
| 5 | `query.QuerySet._filter_or_exclude` | 克隆前后的 QuerySet |
| 6 | `query.QuerySet._fetch_all` | `_result_cache is None` 的变化 |
| 7 | `query.QuerySet.__iter__/__len__/__bool__` | 三条路径都汇聚到 `_fetch_all` |
| 8 | `query.QuerySet.__getitem__` | 缓存分支、limits、step |
| 9 | `core.paginator.Paginator.count/page` | COUNT 与当前页切片的先后 |
| 10 | `query.QuerySet.get/create` | 读与写的不同调用栈 |

项目列表的典型栈：

```text
task_list → Paginator.get_page → Paginator.page
→ Paginator.count → QuerySet.count → Query.get_count
```

当前页求值：

```text
模板循环 → Page.__getitem__ → list(QuerySet)
→ QuerySet._fetch_all → ModelIterable.__iter__
→ SQLCompiler.results_iter → SQLCompiler.execute_sql
```

调试表达式：

```python
id(qs), id(qs.query), qs._result_cache
qs.query.low_mark, qs.query.high_mark
qs._iterable_class
qs._prefetch_related_lookups
```

## 12. 可重复测试数据库实验

以下用 Django 测试框架，不污染 `db.sqlite3`。可以新建临时测试文件后运行，或放入项目已有测试；本讲不要求修改业务测试。

```python
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from tasks.models import Task

class QueryEvaluationExperiments(TestCase):
    @classmethod
    def setUpTestData(cls):
        Task.objects.bulk_create([
            Task(title=f"实验任务{i}", is_done=bool(i % 2))
            for i in range(3)
        ])

    def test_clone_and_cache(self):
        qs = Task.objects.filter(is_done=False).order_by("-id")
        with CaptureQueriesContext(connection) as ctx:
            clone = qs.order_by("id")
            self.assertIsNone(qs._result_cache)
            self.assertIsNone(clone._result_cache)
        self.assertEqual(len(ctx), 0)

        with CaptureQueriesContext(connection) as ctx:
            list(qs)
            list(qs)
        self.assertEqual(len(ctx), 1)
        with CaptureQueriesContext(connection) as ctx:
            list(clone)
        self.assertEqual(len(ctx), 1)  # 克隆有自己的缓存

    def test_slice_and_repr(self):
        qs = Task.objects.order_by("id")
        with CaptureQueriesContext(connection) as ctx:
            sliced = qs[0:2]
            self.assertIsNone(sliced._result_cache)
        self.assertEqual(len(ctx), 0)
        with CaptureQueriesContext(connection) as ctx:
            text = repr(qs)
        self.assertEqual(len(ctx), 1)
        self.assertIn("LIMIT 21", ctx[0]["sql"])
        self.assertIsNone(qs._result_cache)

    def test_len_bool_count(self):
        with CaptureQueriesContext(connection) as ctx:
            bool(Task.objects.all())
        self.assertEqual(len(ctx), 1)
        self.assertNotIn("COUNT", ctx[0]["sql"].upper())
        with CaptureQueriesContext(connection) as ctx:
            Task.objects.count()
        self.assertEqual(len(ctx), 1)
        self.assertIn("COUNT", ctx[0]["sql"].upper())
```

运行（Django 自动创建/销毁测试数据库）：

```bat
python manage.py test tasks.tests.QueryEvaluationExperiments --verbosity 2
```

视图分页实验可在 `TestCase` 中用 `self.client.get("/tasks/?page=1")`，在 CaptureQueriesContext 内只统计 SQL 中以 `tasks_task` 为主体的 COUNT/SELECT；实际 URL 以 `reverse("task_list")` 更稳妥。断言当前页任务数为 2，再解释每条捕获 SQL，而不是只硬编码整个请求 SQL 数。

## 13. 常见误区

1. **“调用 filter 就查询。”** 它只是克隆并修改结构化 Query。
2. **“QuerySet 不可变。”** API 通常返回克隆，但内部 Query 可变，部分内部方法也会原地修改；不要共享后随意改内部属性。
3. **“切片一定执行 SQL。”** 普通无 step 切片返回惰性克隆。
4. **“len 与 count 总是等价优化。”** 未缓存时一个加载对象，一个执行 COUNT。
5. **“repr 只是看字符串，没有副作用。”** 未求值时会发 LIMIT 21 查询。
6. **“QuerySet 每次迭代都查库。”** 同一实例有缓存；`.iterator()` 和新克隆行为不同。
7. **“get 是 create 的快捷方式。”** 一个读，一个写，异常与调用链完全不同。

## 14. 熟练使用清单

- [ ] 看到 `Model.objects` 能指出描述符、Manager、新 QuerySet 三层。
- [ ] 对链式 API 能说明原 QuerySet 与克隆的 Query/缓存关系。
- [ ] 优化查询前先问“只需计数/存在性，还是随后要用整批模型”。
- [ ] 能解释普通迭代与 `iterator()` 的缓存差异。
- [ ] 能在任务列表中区分 COUNT、LIMIT 当前页和关系加载。
- [ ] 不用对开发库写入的方式验证求值，而使用测试数据库与 SQL 捕获。

## 15. 自测与独立任务

自测：

1. `Manager.from_queryset()` 为什么不需要为每个 QuerySet 方法手写代理？
2. `_clone()` 为什么没有把 `_result_cache` 带给新 QuerySet？
3. `repr(qs)` 为什么可能只查 21 条，而 `len(qs)` 会取完整查询结果？
4. 有缓存和无缓存时，`qs[:2]` 分别怎样处理？
5. 为什么 `get()` 不用 LIMIT 1？为什么 `create()` 不抛 `DoesNotExist`？
6. 当前 `Paginator` 为什么在 `get_page()` 内通常只 COUNT 一次？

独立任务：在测试数据库中分别对未求值与已求值 QuerySet 执行 `all()`、切片、`len()`、`bool()`、`count()`、`exists()` 和 `iterator()`，制作“是否 SQL/是否填充原缓存/返回类型”矩阵；解释与源码的每一处对应。

## 16. 已执行验证与学习者待验证

### 本讲编写时已执行

- 阅读本机 `manager.py`、`query.py`、`sql/query.py`、`core/paginator.py` 与项目任务列表模板。
- 确认 Django 5.2.19 的 `REPR_OUTPUT_SIZE=20`、`MAX_GET_RESULTS=21`，以及 `Page` 首次索引时把 QuerySet 转 list 的实现。
- 在独立 `:memory:` SQLite 进程中创建最小必要表和 3 个任务，实测：链式克隆和普通切片阶段 0 SQL；同一 QuerySet 连续两次 `list()` 共 1 SQL；`repr()` 为 1 条含 `LIMIT 21` 的 SQL 且不填原缓存；`count()` 为 1 条 COUNT SQL。
- 用测试客户端请求 `reverse("task_list")`：HTTP 200，捕获恰好 2 条任务 SQL；第一条是 `SELECT COUNT(*)`，第二条含 Project LEFT OUTER JOIN、按 id 倒序、`LIMIT 2`。未写开发库。

### 学习者待验证

- [ ] 执行上述测试，比较不同 Django 小版本输出时以本机源码为准。
- [ ] 在 `task_list` 的 `render()` 前和模板循环中断点，确认当前页 SELECT 不在最初 `filter()` 时发生。
- [ ] 给 QuerySet 先求值再切片，验证切片不增加 SQL。

## 下一讲

[第 09 讲：从 lookup 到 SQL、游标与模型实例](09-sql-compilation-execution.md)。

第 09 讲沿 `_fetch_all()` 向下进入 `Query.build_lookup()`、`WhereNode`、`SQLCompiler`、数据库游标及 `Model.from_db()`，把本讲的“求值”拆成可调试的 SQL 编译与结果转换过程。