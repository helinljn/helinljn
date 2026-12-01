# 第 12 讲：迁移状态、依赖图、DDL 执行与回滚边界

## 目标与边界

本讲把 `tasks/models.py` 的当前模型与 `tasks/migrations/0001_initial.py` 至 `0004_task_owner.py` 连起来：自动生成器比较什么，磁盘迁移怎样形成图，操作怎样同时改变内存状态与数据库结构，记录表如何决定前进或回滚。

完成后应能：

- 区分实时模型、`ModelState`、`ProjectState` 和历史 `StateApps`；
- 解释 `MigrationAutodetector` 的输入与输出，而非“扫模型直接写 SQL”；
- 跟踪 `MigrationLoader → MigrationGraph → MigrationExecutor`；
- 分清 Operation 的 `state_forwards`、`database_forwards/backwards`；
- 说明 SchemaEditor、MigrationRecorder 与原子边界的职责；
- 正确阅读本项目四个迁移及 SQLite 前进/反向 SQL；
- 使用 check/dry-run、showmigrations、sqlmigrate 和隔离测试库，不盲目 migrate。

边界：本讲不修改模型或迁移，不在开发数据库执行 migrate。数据迁移仅介绍接口；复杂部署、零停机、多数据库路由和事务细节留后续专门内容。

## 1. 架构位置与源码地图

| 模块 | 关键对象 | 职责 |
| --- | --- | --- |
| `django.db.migrations.state` | `ModelState`、`ProjectState`、`StateApps` | 可序列化模型状态、历史模型渲染 |
| `django.db.migrations.autodetector` | `MigrationAutodetector` | 比较旧/新 ProjectState，生成操作与依赖 |
| `django.db.migrations.loader` | `MigrationLoader` | 导入磁盘迁移、读取已应用记录、建图 |
| `django.db.migrations.graph` | `MigrationGraph` | 依赖遍历、一致性、环检查、状态重建 |
| `django.db.migrations.migration` | `Migration.apply/unapply/mutate_state` | 一个迁移的状态与数据库操作顺序 |
| `django.db.migrations.operations` | `Operation`、`CreateModel`、`AddField` | 可序列化、可前进/回滚的变更单元 |
| `django.db.backends.base.schema` | `BaseDatabaseSchemaEditor` | 后端 DDL 生成、执行或收集 |
| `django.db.migrations.executor` | `MigrationExecutor` | 计划、调度、前进/回滚、记录 |
| `django.db.migrations.recorder` | `MigrationRecorder` | `django_migrations` 记录表 |
| `django.core.management.commands` | makemigrations/migrate/sqlmigrate/showmigrations | 命令行适配层 |

## 2. 三条线不要混为一谈

迁移系统始终同时面对三种“状态”：

1. **当前代码状态**：`django.apps.apps` 中真实 Task 类和 `_meta`；
2. **迁移声明状态**：`ProjectState.models` 中的 ModelState，可比较、克隆、渲染历史模型；
3. **数据库状态**：实际表/列/索引，加上 `django_migrations` 中“哪些迁移已执行”的记录。

`django_migrations` 有 0004 记录，并不从物理上证明每列都符合文件；数据库被手工改过后，记录和真实 schema 可能偏离。反过来，有表无记录也可能是手工建表或 fake。迁移检查不能替代 schema 审计。

C++ 类比：迁移文件像可重放的 schema 变更日志，ProjectState 是逻辑元数据快照，recorder 是应用位图，SchemaEditor 是平台执行后端。但迁移文件本身不是完整数据库 dump。

## 3. 生成主线：从当前模型到迁移文件

`makemigrations.Command.handle()` 的关键顺序：

```text
MigrationLoader(None, ignore_no_migrations=True)
    → 只加载磁盘图，不用数据库解析替换迁移
检查相关数据库的历史一致性（只读记录）
检测多叶冲突
    ↓
MigrationAutodetector(
    from_state = loader.project_state(),
    to_state   = ProjectState.from_apps(apps),
    questioner = interactive/noninteractive,
)
    ↓
autodetector.changes(graph, ...)
    → _detect_changes：生成各类 Operation
    → arrange_for_graph：拆迁移、命名、跨 app 依赖
    → 可选 trim_to_apps
    ↓
MigrationWriter 序列化
    → dry_run：只输出，不写文件
    → 否则写 migrations/*.py
```

`--check` 在源码中强制 `self.dry_run=True`，检测到 changes 时退出码 1；无 changes 时正常结束。它不是 `migrate --check`，不回答数据库是否还有未应用迁移。

本讲实际执行：

```bash
python manage.py makemigrations --check --dry-run --verbosity 2
```

输出 `No changes detected`，退出码 0，说明当前真实模型与磁盘迁移最终状态在 autodetector 可检测范围内一致；未创建迁移文件。

## 4. ModelState / ProjectState / StateApps

### 4.1 ModelState.from_model

`ProjectState.from_apps(apps)` 对每个模型调用 `ModelState.from_model()`：

- 对 local fields 和 local M2M 执行 `field.clone()`，得到脱离已绑定模型的字段；
- 从 `_meta.original_attrs` 提取可迁移 Meta 选项，而不是把全部运行时缓存装进去；
- 展平抽象父类，记录具体 bases；
- 只保留可迁移管理器或默认/基础管理器 shim；
- 关系目标应使用字符串引用，而非持有真实模型类。

`ModelState.__init__()` 会拒绝已经绑定 `model` 的字段，以及关系中直接引用真实模型类的字段。这样旧状态不会因当前类热更新而被意外改写。

ModelState 文档还要求：可修改 `fields` 字典映射，但不要原地修改其中的 Field 实例，应替换新字段。Operation 设计上也按不可变值对象看待。

### 4.2 ProjectState 保存整个项目

`ProjectState.models` 的 key 为 `(app_label, model_name_lower)`，同时含 `real_apps`（通常是没有迁移的应用）和关系缓存。整个项目一起比较，是因为新增 ForeignKey 可能要求另一 app 先建表。

`ProjectState.apps` 渲染为 `StateApps`：它是独立 `Apps` 注册表，不是全局 `django.apps.apps`。`ModelState.render()` 构造临时 Meta、克隆字段、`__module__="__fake__"`，再 `type(name, bases, body)`，所以也会走第 07 讲的 ModelBase。

历史模型主要用于 `to_state.apps.get_model()` 和 `RunPython`；它没有当前业务类的全部自定义方法。数据迁移不应 import 当前 `Task` 来代替历史模型，否则旧迁移在未来代码下可能语义改变。

## 5. MigrationAutodetector 比较什么

`MigrationAutodetector._detect_changes()` 先区分 managed/unmanaged、proxy/concrete、real/unmigrated apps，并调用双方 `resolve_fields_and_relations()`。

随后按设计顺序处理：

- 重命名模型；
- 删除/创建模型与代理；
- Meta options、managers、table comment；
- 字段重命名；
- index/constraint 的变更和删除；
- 字段删除、添加、修改；
- order_with_respect_to、unique_together、db_table 等。

`deep_deconstruct()` 把字段 path、args、kwargs 规范化，用于比较和 rename 推断。它不是读取数据库现有表来自动生成迁移；from_state 来自**已有迁移文件**。因此手工改数据库后，makemigrations 仍可能显示“无变化”。

`arrange_for_graph()` 再解决 FK/M2M 等跨 app 依赖并拆分 Migration。自动检测不是任意业务重构证明器：重命名与删旧加新、数据转换、约束上线步骤仍需人工审查。

## 6. MigrationLoader：磁盘 + 记录表 + 图

`MigrationLoader.build_graph()` 的顺序是：

1. `load_disk()` 导入每个 app 的 migrations 包和文件，实例化 `Migration(name, app_label)`；
2. `MigrationRecorder.applied_migrations()` 读取记录；
3. 把所有磁盘节点加入 `MigrationGraph`；
4. 先加 app 内依赖，再加跨 app 依赖与 `run_before`；
5. 根据 applied 状态处理 squash/replaced migrations；
6. `validate_consistency()` 检查 dummy 缺失节点；
7. `ensure_not_cyclic()` 检查环。

**编号不是隐式依赖**。`MigrationGraph` 注释明确指出 0001、0002 只是文件命名惯例，真正边来自 `dependencies` 和 `run_before`。两个分支即使编号连续，没有依赖也不能据此推断拓扑关系。

`MigrationRecorder.applied_migrations()` 返回 dict；`loader.applied_migrations` 是建图时保存的快照，不是实时查询视图。`MigrationExecutor.migrate()` 通过 recorder 写记录，并不会自动刷新该快照。同一个进程跨多个目标做迁移实验时，应在新阶段创建新的 Executor/Loader，或明确调用 `loader.build_graph()` 重新加载；后文实测使用新 Executor 验证回滚，另用显式 `build_graph()` 验证也能得到正确计划。

## 7. 本项目 0001～0004 逐文件精读

### 0001_initial.py

- `initial=True`，无 dependencies；
- `CreateModel(name="Task")`；
- 字段只有自动 BigAutoField id、title varchar(200)、is_done bool default False；
- 此时**没有 Project 模型，也没有 project/owner 列**。

本机 `sqlmigrate tasks 0001_initial` 输出 CREATE TABLE tasks_task，含 AUTOINCREMENT 主键和 NOT NULL 列。

### 0002_project.py

- 依赖 `('tasks', '0001_initial')`；
- `CreateModel(name="Project")`，含 id、name；
- 独立创建 tasks_project 表，没有改 Task。

### 0003_task_project.py

- 依赖 `('tasks', '0002_project')`；
- `AddField(model_name='task', name='project', field=ForeignKey(...))`；
- `to='tasks.project'` 使用字符串，`on_delete=SET_NULL`，`related_name='tasks'`，null/blank=True。

本机 SQL 是：

```sql
ALTER TABLE tasks_task ADD COLUMN project_id bigint NULL
REFERENCES tasks_project(id) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX ... ON tasks_task(project_id);
```

`blank=True` 主要服务表单校验，DDL 的 NULL 来自 `null=True`。

### 0004_task_owner.py

- 依赖 `('tasks', '0003_task_project')`；
- 另有 `migrations.swappable_dependency(settings.AUTH_USER_MODEL)`；
- 当前默认用户模型下，loader 解析为 `('auth', '__first__')` → auth.0001_initial；contenttypes 又因 auth 依赖进入前进计划；
- `AddField(owner)`，目标 `settings.AUTH_USER_MODEL`，SET_NULL、related_name='owned_tasks'、null/blank=True。

本机 SQL 添加 `owner_id integer NULL REFERENCES auth_user(id)` 和索引。它不是 status/priority/due_date 迁移；项目中没有这些字段或对应 0002/0003 文件，本讲按真实文件讲解。

最终 ProjectState 的 Task 字段为 `id,title,is_done,project,owner`；`StateApps` 中历史 Task 与全局 `tasks.models.Task` 是不同类对象。

## 8. Migration 与 Operation：双轨状态推进

### 8.1 一个 Operation 的两套接口

`Operation` 要求：

- `state_forwards(app_label, state)`：修改逻辑 ProjectState；
- `database_forwards(app_label, schema_editor, from_state, to_state)`：修改真实数据库；
- `database_backwards(...)`：反向数据库操作；
- `deconstruct()`：供迁移序列化；
- `reversible/reduces_to_sql/atomic`：声明能力边界。

`CreateModel.state_forwards()` 添加 ModelState；`database_forwards()` 从 to_state 取历史模型，调用 `schema_editor.create_model()`；backwards 调 `delete_model()`。

`AddField.state_forwards()` 调 `state.add_field()`；`database_forwards()` 从 to_state 取新字段、from_state 取旧模型，调用 `schema_editor.add_field()`；backwards 调 `remove_field()`。

这些操作会检查 `allow_migrate_model()`，结合 router、managed、proxy、swapped 决定当前数据库是否执行。

### 8.2 Migration.apply

`Migration.apply(project_state, schema_editor, collect_sql=False)` 对每个 operation：

1. collect_sql 时添加操作注释；`reduces_to_sql=False` 则标记不能写成 SQL；
2. `old_state = project_state.clone()`；
3. `operation.state_forwards()` 得到 new state；
4. 根据 migration/operation atomic 与后端能力决定额外 atomic；
5. `operation.database_forwards(app_label, schema_editor, old_state, project_state)`；
6. collect_sql 且未产生语句时标 no-op。

所以“状态更新”和“DDL 执行”是相邻但不同的动作，from/to state 对字段重命名、数据迁移等非常重要。

`Migration.unapply()` 先正向构建每个 operation 前后的状态快照并检查 `reversible`，再逆序调用 `database_backwards()`。不可逆操作抛 `IrreversibleError`；RunPython 只有 forward 没有 reverse 时不能假装可回滚。

## 9. SchemaEditor：真正生成/执行 DDL 的后端边界

`BaseDatabaseSchemaEditor` 提供 SQL 模板和 `create_model/add_field/remove_field/alter_field` 等方法；SQLite 等子类按能力覆写。

`__enter__()` 初始化 `deferred_sql`，若 `connection.features.can_rollback_ddl and atomic` 则进入 atomic；`__exit__()` 无异常时先执行 deferred SQL（索引、部分约束等），再退出 atomic。

`execute(sql, params)` 有两种模式：

- `collect_sql=False`：通过 connection cursor 执行；
- `collect_sql=True`：只追加到 `collected_sql`，把参数用 `quote_value()` 形成脚本展示，不执行。

`create_model()` 通过 `table_sql()` 生成 CREATE TABLE，并收集索引、M2M through 表等；`add_field()` 生成 ADD COLUMN 或 M2M 建表，处理 FK、默认值、索引；SQLite 某些 alter/remove 会走 `_remake_table()`，并不是所有数据库都相同。

迁移的 `atomic=True` 只在后端支持 transactional DDL 时才形成**整段迁移**事务；不支持时（例如 MySQL，`can_rollback_ddl = False`）`Migration.apply()` 仍会为每个 `atomic_operation` 包一层 `atomic()` 兜底，但 DDL 可能隐式提交，不能把整段迁移当可回滚。

## 10. MigrationExecutor：计划与调度

### 10.1 migration_plan

`migration_plan(targets)` 输出 `(Migration实例, backwards)`：

- 目标未应用：沿 `graph.forwards_plan(target)` 加入尚未应用的依赖，backwards=False；
- 目标已应用：以本 app 中目标的直接子迁移为起点（`n[0] == target[0]`），再沿 `backwards_plan()` 回滚这些起点及其全部依赖者；跨 app 的依赖迁移也会进入计划，`(app_label, None)` 同理；
- 直接 Executor target `(app_label, None)`：表示回滚该 app 所有已应用迁移；
- 命令行未指定具体迁移时，migrate 命令自行以 graph leaf nodes 为前进目标，不要把命令行为与手写 `(app,None)` 混淆。

源码明确不支持同一 plan 混合 forwards 和 backwards，会抛 `InvalidMigrationPlan`。

### 10.2 migrate

`MigrationExecutor.migrate()`：

1. 有计划时 `recorder.ensure_schema()`；
2. 若 plan 未显式传入，计算 migration_plan；
3. 计算从空库出发的 full_plan；
4. 前进：`_migrate_all_forwards()` 按 full_plan 顺序执行目标；
5. 回滚：先重建每个迁移之前的状态，再 `_migrate_all_backwards()`；
6. 处理替换迁移记录，返回最终 ProjectState。

`apply_migration()` 用 `connection.schema_editor(atomic=migration.atomic)` 调 `migration.apply()`；无 deferred SQL 时可先记录，最终确保 `record_migration()`。`fake=True` 不执行 migration.apply 的数据库操作，只记录；`fake_initial` 仅对符合条件的 initial CreateModel/AddField 做表/列存在性探测。

这些 fake 功能用于修复明确了解的部署状态，不是绕过失败迁移的通用按钮。

## 11. MigrationRecorder：记录，而非状态真相的全部

Recorder 内部定义一个独立 Apps 的 Migration 模型，表为 `django_migrations`，字段 app/name/applied。它自身不能用普通迁移来创建，所以 `ensure_schema()` 直接通过 schema editor 建表。

- `applied_migrations()`：有表则读出 `(app,name) → Migration实例`；
- `record_applied()`：确保表存在，create 一行；
- `record_unapplied()`：删除对应行；
- 回滚后状态由剩余记录表示。

`showmigrations` 将磁盘图与这些记录组合成 `[X]/[ ]`；它不是逐列 diff。记录缺失、手工表变更、迁移文件被删或部分失败都要单独排查。

## 12. sqlmigrate / showmigrations / plan 的边界

本讲实际执行：

```bat
python manage.py sqlmigrate tasks 0001_initial
python manage.py sqlmigrate tasks 0002_project
python manage.py sqlmigrate tasks 0003_task_project
python manage.py sqlmigrate tasks 0004_task_owner
python manage.py sqlmigrate tasks 0004_task_owner --backwards
python manage.py showmigrations tasks --plan
python manage.py makemigrations --check --dry-run
```

`sqlmigrate.Command.handle()` 用 loader 找迁移，构造仅含目标 migration 的 plan，调用 `loader.collect_sql()`；SchemaEditor 为 collect 模式，不执行 DDL。输出 BEGIN/COMMIT 由 migration.atomic 与后端 can_rollback_ddl 决定。

`showmigrations --plan` 展示所有相关节点的图顺序与已应用标记，不是“即将执行计划”的过滤列表；`migrate --plan` 才由 executor 根据目标与已应用状态显示 planned operations，仍不执行。本机当前 showmigrations 输出中 0001～0004 及其 auth/contenttypes 依赖均为 `[X]`。

常用只读检查组合：

```bat
python manage.py makemigrations --check --dry-run
python manage.py migrate --plan
python manage.py showmigrations tasks
python manage.py sqlmigrate tasks 0004_task_owner
python manage.py sqlmigrate tasks 0004_task_owner --backwards
```

`makemigrations --check --dry-run` 检查“代码是否缺迁移文件”；`migrate --plan` 检查“数据库目标计划是什么”。两者不可互相替代。

## 13. SQLite 回滚的真实边界

本机 `sqlmigrate tasks 0004_task_owner --backwards` 输出不是一条 DROP COLUMN，而是：

```text
CREATE TABLE new__tasks_task（不含 owner_id）
INSERT INTO new__tasks_task (...) SELECT ... FROM tasks_task
DROP TABLE tasks_task
ALTER TABLE new__tasks_task RENAME TO tasks_task
重建 project_id 索引
```

这揭示：

- “可逆”只表示 Django 有反向操作，不等于无数据损失、无锁或无停机；
- 回滚 0004 会丢失 owner_id 数据；
- 回滚 0003 会丢失 project_id 数据；
- 回滚 0002/0001 会 DROP 对应表；
- RunPython/RunSQL 是否可逆、是否能 sqlmigrate，要看 operation 的明确声明；
- SQLite 表重建会复制数据，必须评估磁盘、时间、索引、约束与并发访问。

不要为了看反向 SQL 而在开发库执行 `migrate tasks 0003`。`sqlmigrate --backwards` 已能离线展示；真实回滚实验使用隔离测试数据库。

## 14. 重要异常与边界

- 缺少依赖节点：`NodeNotFoundError`，loader 建图失败；
- 图有环：`CircularDependencyError`；
- 同 app 多叶冲突：makemigrations 提示 merge，编号不能解决；
- 已应用迁移的依赖未应用：`InconsistentMigrationHistory`；
- 同一计划混合前进/回滚：`InvalidMigrationPlan`；
- 不可逆 operation：`IrreversibleError`；
- `RunPython` 不能自动还原为 SQL，`sqlmigrate` 只给注释；
- managed=False/proxy/swapped 与 router 会改变是否对某库执行；
- loader 的 applied 是快照，长生命周期进程中重复 Executor 实验要重新加载；
- `--check --dry-run` 不写文件，但 makemigrations 仍可能读取数据库迁移历史，不等同于无数据库连接；
- fake/fake-initial 只改记录或按存在性跳过，不修复任意损坏 schema。

## 15. VS Code 断点与调用栈

| 顺序 | 模块与符号 | 观察重点 |
| --- | --- | --- |
| 1 | `makemigrations.Command.handle` | dry_run/check、from/to state |
| 2 | `ProjectState.from_apps` / `ModelState.from_model` | 字段 clone、original_attrs、bases |
| 3 | `MigrationAutodetector._detect_changes` | generated_operations、rename/field 分支 |
| 4 | `MigrationAutodetector.arrange_for_graph` | 迁移命名与跨 app dependencies |
| 5 | `MigrationLoader.load_disk/build_graph` | disk_migrations、applied snapshot、graph |
| 6 | `MigrationGraph.forwards_plan/backwards_plan` | DFS 输入与节点顺序 |
| 7 | `ModelState.render` / `StateApps` | `__fake__` 历史模型与独立注册表 |
| 8 | `MigrationExecutor.migration_plan` | targets、applied、backwards 标志 |
| 9 | `Migration.apply/unapply` | old/new state 与 operation 顺序 |
| 10 | `CreateModel/AddField.database_forwards` | from/to state 中的模型和字段 |
| 11 | `BaseDatabaseSchemaEditor.execute` | collect_sql 与真实 cursor 的分岔 |
| 12 | `MigrationExecutor.apply/unapply_migration` | recorder 与 schema editor 的先后 |
| 13 | `sqlmigrate.Command.handle` / `loader.collect_sql` | 只收集不执行 |

生成调用栈：

```text
makemigrations.Command.handle
→ MigrationAutodetector.changes → _detect_changes
→ generate_added_fields → AddField
→ arrange_for_graph → MigrationWriter
```

执行调用栈：

```text
migrate.Command.handle → MigrationExecutor.migrate
→ apply_migration → Migration.apply
→ AddField.state_forwards / database_forwards
→ SchemaEditor.add_field → SchemaEditor.execute
→ CursorWrapper.execute
```

回滚时在 `Migration.unapply()` 第一阶段观察 `to_run` 的状态快照，再进入第二阶段，不要只断 `remove_field()`。

## 16. 可重复的隔离测试数据库实验

### 16.1 图与状态（无 DDL）

在 `manage.py shell` 中只读：

```python
from django.db import connection
from django.db.migrations.loader import MigrationLoader

loader = MigrationLoader(connection)
print(sorted(k for k in loader.disk_migrations if k[0] == "tasks"))
print(loader.disk_migrations["tasks", "0004_task_owner"].dependencies)
state = loader.project_state()
print(list(state.models["tasks", "task"].fields))
print(state.apps.get_model("tasks", "Task"))
```

这会读取记录表，但不应用迁移。若要求连开发库也不读取，请先在 setup 前把数据库 NAME 改为 `:memory:`。

### 16.2 用 migrate --plan 学习，不执行

```bat
python manage.py migrate tasks 0003 --plan
python manage.py migrate --plan
```

注意第一条在 0004 已应用的库上是**回滚计划预览**，不是将 owner 保留并“升级”到 0003。

### 16.3 真实前进/回滚只在一次性内存库

学习者可写一个临时 Python 脚本，先设置 `DJANGO_SETTINGS_MODULE`，在 `django.setup()` 前把 `settings.DATABASES["default"]["NAME"] = ":memory:"`，再：

```python
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

# 全新内存库，执行全部 tasks 及依赖迁移。
forward_executor = MigrationExecutor(connection)
forward_executor.migrate([("tasks", "0004_task_owner")])

# 新 Executor 重新读取 recorder 快照。
rollback_executor = MigrationExecutor(connection)
plan = rollback_executor.migration_plan([("tasks", "0003_task_project")])
assert [(m.name, backwards) for m, backwards in plan] == [
    ("0004_task_owner", True)
]
rollback_executor.migrate([("tasks", "0003_task_project")], plan=plan)
assert ("tasks", "0004_task_owner") not in rollback_executor.recorder.applied_migrations()
```

只在 `NAME == ":memory:"` 且进程独立时运行。结束进程即销毁，不将脚本指向开发库。若只学习 SQL，优先 sqlmigrate，无需真实回滚。

## 17. 常见误区

1. **“makemigrations 比较数据库表。”** 它比较磁盘迁移状态与当前模型状态。
2. **“0004 自动依赖 0003 是因为数字。”** 真正依据 dependencies。
3. **“历史模型就是当前模型。”** StateApps 渲染的是独立 `__fake__` 类。
4. **“sqlmigrate 会执行打印出的 SQL。”** collect_sql 模式不执行。
5. **“showmigrations [X] 证明物理 schema 完全一致。”** 它读记录，不做全量 introspection diff。
6. **“回滚是可逆的，所以没有代价。”** 数据丢失、表重建和锁仍需评估。
7. **“fake 能修复任何失败迁移。”** 它只调整记录/特定初始迁移检测，不能修复任意结构。
8. **“同一 Executor 的记录永远实时。”** loader.applied_migrations 是加载时快照。

## 18. 熟练使用清单

- [ ] 修改模型后先 dry-run/check 并逐 operation 审查，不直接接受自动生成结果。
- [ ] 能解释 from_state/to_state 对 AddField 与数据迁移的作用。
- [ ] 发布前同时看迁移依赖图、当前数据库计划与正反向 SQL。
- [ ] 数据迁移使用历史模型并明确 reverse_code 或不可逆策略。
- [ ] 不在开发/生产库为学习而试回滚；使用测试数据库和备份恢复演练。
- [ ] 对长时间表重建、非原子 DDL 和数据回填设计独立部署步骤。

## 19. 自测与独立任务

自测：

1. `ProjectState.from_apps()` 与 `loader.project_state()` 分别来自哪里？
2. 为什么 ModelState 中关系目标不能直接绑定真实模型类？
3. `Migration.apply()` 为什么同时需要 old_state 和推进后的 project_state？
4. `sqlmigrate` 与 SchemaEditor.execute 的哪种模式配合？
5. 为什么当前 0004 的前进图会包含 contenttypes/auth？
6. `showmigrations` 的 `[X]` 能证明和不能证明什么？
7. SQLite 回滚 0004 为什么需要表重建？

独立任务：复制项目到 disposable 工作副本或使用完全独立的测试 settings，设计一个 nullable `Task.note` 字段迁移。只生成 dry-run、检查 operation、渲染正反向 SQL；再在内存库应用并回滚，比较 SQLite 与可用 PostgreSQL 测试后端 SQL 的差异，不提交迁移文件到本课程工作区。

## 20. 已执行验证与学习者待验证

### 本讲编写时已执行

- 实际读取迁移 state/autodetector/loader/graph/migration/operations/executor/recorder、base SchemaEditor 和四个管理命令源码。
- `makemigrations --check --dry-run --verbosity 2`：输出 `No changes detected`，退出码 0，未写迁移文件。
- 四个 `sqlmigrate` 均成功只输出 SQL；0003/0004 分别添加 project_id/owner_id 与索引。
- `sqlmigrate 0004 --backwards` 确认 SQLite 使用新表复制、DROP、RENAME，不执行这些语句。
- `showmigrations tasks --plan` 只读显示 0001～0004 及 contenttypes/auth 节点当前均 `[X]`。
- 在独立 `:memory:` 库真实执行 tasks 及依赖前进迁移，recorder 记录 0001～0004。
- 用**新的 Executor**重新加载后，回滚计划精确为 `[("tasks.0004_task_owner", True)]`；内存库执行后仅剩 0001～0003，并确认 owner_id 已移除。
- 中间实验曾复用旧 Executor，导致过期 applied 快照生成错误前进计划并尝试重复建表；该失败只发生在一次性内存库，随后通过重建 Executor 验证。另执行 `loader.build_graph()` 后，同一 Executor 也得到正确的 0004 回滚计划。课程脚本因此显式分阶段重建，不把 loader 快照当实时状态。

### 学习者待验证

- [ ] 在 `ModelState.render()` 中断点，比较历史 Task 与真实 Task 的模块、注册表和字段 identity。
- [ ] 对 `migrate tasks 0003 --plan` 只预览，说明为何目标是 0003 而回滚的是 0004。
- [ ] 在隔离测试后端比较 AlterField/RemoveField 是否都表重建。
- [ ] 为自定义 RunPython 写 reverse_code，验证不可逆与可逆两种路径。

## 下一讲

[第 13 讲：Form 与 ModelForm——从声明字段到可保存对象](13-forms-modelform.md)。

第 13 讲可进入表单与请求写入的完整生命周期：从 `TaskForm.is_valid()` 的字段/模型校验，到 `save(commit=False)`、owner 赋值、权限过滤和 POST/redirect/GET；本讲的历史模型与数据库约束知识将用于解释“表单通过不等于数据库一定保存成功”。