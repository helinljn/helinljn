# 第 18 讲：分页、一次性消息与 Admin 的协作结构

> 环境：Python 3.12.16、Django 5.2.19。本讲先读取本机 `site-packages/django` 源码，再结合项目代码说明。行号只用于定位这一版本，升级后按模块和符号重新查找。

## 1. 目标与边界

本讲回答四组问题：

1. `Paginator` 怎样把“页码”变成 QuerySet 的 `LIMIT/OFFSET`，为什么还执行一次 `COUNT`？
2. `messages.success()` 写入的到底是什么，为什么基础模板显示过一次后通常不再显示？
3. `TaskAdmin` 的几项配置怎样进入 Admin 的列表查询，Admin 表单与 `AdminForm` 是不是同一个概念？
4. 模型注册、自动发现、URL 包装和权限检查在哪一层衔接？

本讲不实现无限滚动、游标分页，不自定义消息后端或 AdminSite，也不修改任何业务代码。Admin 的 inline、自定义 action、对象级权限只给入口，不全面展开。

## 2. 架构位置与项目入口

```text
HTTP 请求
  ├─ 普通任务页：tasks.views.task_list
  │    ├─ django.core.paginator.Paginator/Page
  │    └─ tasks.task_list.html + tasks.base.html
  ├─ 任务创建/更新/删除：messages.success
  │    ├─ MessageMiddleware → request._messages
  │    ├─ FallbackStorage → CookieStorage + SessionStorage
  │    └─ messages context processor → base.html
  └─ /admin/：config.urls → AdminSite.urls
       ├─ django.setup → AdminConfig.ready → autodiscover
       ├─ tasks.admin 注册 Project、TaskAdmin
       └─ ModelAdmin → ChangeList / ModelForm / AdminForm
```

项目事实：`task_list` 先构造 `Task.objects.select_related("project").order_by("-id")`，再按 `mine`、`status` 筛选，最后 `Paginator(tasks, 2)` 和 `get_page(request.GET.get("page"))`。模板里的 `tasks` 与 `page_obj` 是同一个 `Page`。

`TaskAdmin.list_display` 是 `title/project/is_done`，`list_filter` 是 `is_done/project`，`search_fields` 是 `title/project__name`，`list_select_related = ("project",)`。后台页面由 Django Admin 自己的模板渲染，不使用项目的 `tasks/base.html`；但二者都使用全局消息系统。

## 3. Paginator 与 Page：分页器不是结果列表

### 3.1 对象状态与严格分页

`django.core.paginator.Paginator.__init__` 保存 `object_list`、整数化的 `per_page/orphans`、`allow_empty_first_page` 和错误消息，并调用 `_check_object_list_is_ordered()`。它不会在这一步读取全部任务。

`validate_number(number)` 的规则是：先转成 `int`，非整数抛 `PageNotAnInteger`；小于 1 或大于 `num_pages` 抛 `EmptyPage`。这两种异常都继承 `InvalidPage`。`1.0` 这样的整值 float 可以通过，`1.5` 不行；页面请求通常传字符串，所以重点还是 `int(str)` 的结果。

`page(number)` 先严格验证，然后计算：

```text
bottom = (number - 1) * per_page
top = bottom + per_page
若 top + orphans >= count，则 top = count
Page(object_list[bottom:top], number, self)
```

`Page` 实现 `Sequence`，只保存 `object_list/number/paginator`。`__len__` 委托给本页对象；`__getitem__` 在首次需要时下级对象转 list，避免每次索引都重复查库。`has_next()` 比较页码和总页数，`next_page_number()` 会再次验证，所以在最后一页调用它不是返回原页，而是抛异常。

### 3.2 count 缓存与 QuerySet 切片

`Paginator.count` 是 `cached_property`。若对象的 `count` 可调用、不是内建函数且可以无参调用，就调用它；否则退到 `len(object_list)`。对未求值 QuerySet，`QuerySet.count()` 进入 `self.query.get_count(using=self.db)`，通常是单独的 `SELECT COUNT(...)`；若结果已经完整缓存，则返回缓存长度。`num_pages` 也缓存，由 count、orphans 和每页数量共同决定。

对 QuerySet 的 `object_list[bottom:top]`，进入 `django.db.models.query.QuerySet.__getitem__`：若原 QuerySet 已有 `_result_cache`，直接切缓存；否则克隆查询，调用 `qs.query.set_limits(start, stop)`，返回仍是惰性的新 QuerySet。SQL 编译阶段，`django.db.models.sql.compiler.SQLCompiler.as_sql()` 检查 `query.is_sliced`，调用后端 `connection.ops.limit_offset_sql(low_mark, high_mark)`；基础后端生成 `LIMIT` 和 `OFFSET`。

因此要区分三个时间点：

```text
Paginator(tasks, 2)             构造对象，不等于查任务
paginator.count / page(...)     计算数量；page 内会读取 count
list(page) / 模板 for 循环       求值本页 QuerySet
```

`task_list` 的 `select_related("project")` 会留在克隆查询中，模板访问 `task.project.name` 不再为每行额外查 Project。分页只能限制返回行数，不能代替关联查询优化。

### 3.3 get_page 的容错不是消灭异常

`get_page` 捕获 `PageNotAnInteger` 后取第 1 页，捕获 `EmptyPage` 后取最后一页，再调用 `page(number)`。所以：

- `page=None`、空串、无法转整数的值：到第 1 页。
- `page=0`、负数或超过最大页：到最后一页；0 和负数也属于 `EmptyPage`。
- 默认 `allow_empty_first_page=True`：空 QuerySet 有一页，内容为空的第 1 页。
- `get_page` 不等于 `page`；后者保留严格异常，前者用于面向用户的导航。

默认 `orphans=0`。若以后启用 orphans，最后一页可能吸收不足指定数量的尾页记录，`Page.end_index()` 因此不能一律按 `number * per_page` 计算。

无序 QuerySet 在构造分页器时触发 `UnorderedObjectListWarning`。当前 `order_by("-id")` 消除了这一警告，但“有排序”不等于绝对稳定的游标：若排序字段不唯一，通常还应追加唯一键；新增、删除发生在两次请求之间时，基于 OFFSET 的记录仍可能移动。

## 4. 可重复实验 A：在隔离测试库看 SQL

不要向开发库插入演示数据。在 VS Code 中运行测试命令 `python manage.py test tasks accounts --noinput --verbosity 2`；本机已实际发现并运行 14 项，全部通过，后端使用 `file:memorydb_default?mode=memory&cache=shared` 的内存测试库。这个基线不是下文每个实验都已执行的证明。

**学习者实验：**

1. 在 `tasks.tests.TaskListTests.test_task_list_paginates_by_two` 中，分别把两个 `self.client.get()` 放进 `with CaptureQueriesContext(connection) as ctx:`，打印每次请求独立捕获的 SQL；取得基线后，再用 `self.assertNumQueries()` 固定各请求的预期条数。不要套两层捕获后重复执行同一个请求。
2. 在 `Paginator.page()` 的切片处断点，看 `bottom/top` 和原 QuerySet 的 `_result_cache`。
3. Step Into `QuerySet.__getitem__()`，观察克隆后的 `query.low_mark/high_mark`；Step Into `SQLCompiler.as_sql()` 和后端 `limit_offset_sql()`。
4. 分别请求 `page=abc`、`page=0`、`page=999`，记录页码、内容长度和异常是否离开 `get_page()`。
5. 给 `page=1` 与 `page=2` 记录 SQL，辨认 `COUNT`、主查询、LIMIT/OFFSET，以及迁移/会话等与该断点区间无关的语句。

预期核心语句形式是“统计总数 + 排序后带 OFFSET 的本页 SELECT”，具体 SQL 文本以实际捕获为准，不把日志中参数替换后的样式误认为数据库收到的原始参数协议。

## 5. Messages：请求内排队、响应时持久化、显示后清理

### 5.1 add 与对象状态

`django.contrib.messages.api.success()` 是便捷函数，最终调用 `add_message()`；后者取得 `request._messages` 并调用 `messages.add(level, message, extra_tags)`。若没有 `_messages`：普通 HttpRequest 默认抛 `MessageFailure`，`fail_silently=True` 才不抛；连 `META` 都没有则抛 `TypeError`。

`MessageMiddleware.process_request()` 用 `default_storage(request)` 创建存储。默认设置是 `FallbackStorage`，它按 `CookieStorage`、`SessionStorage` 创建两个后端，并保存到 `request._messages`。

`BaseStorage` 的关键状态：

- `_queued_messages`：本次请求新增、尚未进入读取列表的 `Message`。
- `_loaded_data`：第一次访问 `_loaded_messages` 时从 cookie/session 加载。后端 `_get()` 还返回 `all_retrieved` 标志；FallbackStorage 用它决定是否继续读取下一个后端，但 BaseStorage 属性本身只保存消息列表，不保存这个标志。
- `used`：是否已迭代读取；`added_new`：是否新增过消息。
- `level`：默认最低记录级别为 `INFO`；级别不足或空消息不会入队。

`Message` 保存 `level/message/extra_tags`，`str(message)` 返回文本；序列化前 `_prepare()` 把懒翻译等转成字符串。消息不是直接写进响应对象，也不是立即写数据库。

### 5.2 一次显示的状态变化

`BaseStorage.__iter__()` 把 `used=True`，把队列并入 `_loaded_messages`，然后返回列表迭代器。项目的 `base.html` 中 `{% if messages %}` 会做长度判断，`{% for message in messages %}` 才真正迭代。`MessageMiddleware.process_response()` 再调用 `update(response)`：

- 若 `used=True`，只把尚未显示的 `_queued_messages` 存入响应，旧消息不再保存。
- 若没有读过但 `added_new=True`，把旧消息和新消息一起保存，避免重定向前入队的消息被丢掉。
- 若完全没有使用也没有新增，通常不做无意义存储。

这就是“显示后消失”的真实机制：不是模板删除数据库行，也不是 `Message.__str__` 自动清理，而是迭代标志影响响应阶段的后端写入。若同一请求在第一次迭代后又添加消息，新消息可以保留给下一次请求。

### 5.3 FallbackStorage 的容量退路

`FallbackStorage._get()` 按顺序加载，记录使用过的后端；`_store()` 先尝试 Cookie，装不下的部分再交给 Session。Cookie 后端签名、压缩并限制大小，超大时把未存下的列表交给下一个后端；Session 后端能完整保存传入列表，并在空列表时移除 session 中的 `_messages`。响应阶段仍须清理曾经用过的旧后端，所以空消息列表也会继续遍历后端。

边界包括：签名失败或编码损坏的 cookie 被丢弃并标记清理；消息过大、cookie 头容量、代理总头大小都可能相关；`DEBUG=True` 时若还有无法保存的消息，MessageMiddleware 会抛 `ValueError`。SessionStorage 要求 `request.session`，因此 SessionMiddleware 必须在前。消息设计用于短小通知，不应搬运任意对象或敏感数据。

当前项目的 `task_create/update/delete` 都是“写入 → 加消息 → redirect”；下一次 GET 的 base.html 显示它，再下一次 GET 通常为空。当前测试尚未专门断言这一完整序列。

## 6. 可重复实验 B：消息生命周期

**学习者实验：**

1. 在 `MessageMiddleware.process_request()`、`BaseStorage.add()`、`BaseStorage.__iter__()`、`BaseStorage.update()` 和 `FallbackStorage._store()` 设置断点。
2. 用测试 Client 登录后创建任务。第一次 POST 停在 `add()`，观察 level、队列、`used/added_new`；响应阶段看 cookie 内容只观察键与大小，不在课程记录真实密钥或私有消息。
3. 对重定向后的 GET，在模板迭代前后看 `_loaded_messages/_queued_messages/used`。
4. 再 GET 一次，解释为何旧消息消失；再构造“首次响应不迭代 messages”的视图测试，验证消息为什么保留。
5. 为课程扩展测试写三条断言：POST 后 `get_messages(response.wsgi_request)`、跟随重定向后的页面包含文本、再次 GET 不包含该文本。注意实际响应是否已消费消息，以源码状态而非字符串猜想来判断。

## 7. Admin 注册与自动发现

`django.setup()` 调用各 AppConfig 的 `ready()`。`django.contrib.admin` 默认选择 `AdminConfig`，其 `ready()` 先注册检查，再执行 `self.module.autodiscover()`。`django.contrib.admin.autodiscover()` 调用 `autodiscover_modules("admin", register_to=site)`，按应用导入 `<app>.admin`。

`tasks/admin.py` 的两种写法最终都到 `AdminSite.register()`：

```text
admin.site.register(Project)             → 默认 ModelAdmin 实例
@admin.register(Task)                    → decorators.register 包装器
class TaskAdmin(admin.ModelAdmin)        → 默认 site.register(Task, TaskAdmin)
```

`AdminSite._registry` 的键是模型类，值是已实例化的 `ModelAdmin`，不是 Admin 类。`TaskAdmin(model, site)` 初始化时保存 `model/opts/admin_site`。重复注册抛 `AlreadyRegistered`；抽象模型、当前版本不支持的复合主键会抛 `ImproperlyConfigured`。传 `**options` 时可以动态创建 Admin 子类，但当前项目没有使用。

`autodiscover_modules()` 只忽略“应用本来没有 admin 模块”的情况；若 `tasks/admin.py` 内发生导入错误，它会恢复导入前的注册表并重新抛出。不要为绕过重复注册而捕获所有异常。

## 8. Admin URL、权限与表单的分层

`config.urls` 的 `path("admin/", admin.site.urls)` 中，`AdminSite.urls` 返回 `(get_urls(), "admin", self.name)`。`AdminSite.get_urls()` 建立 index/login/logout 等路由，再为注册模型 include `model_admin.urls`。`ModelAdmin.get_urls()` 提供 changelist/add/history/delete/change。

大多数后台视图被 `AdminSite.admin_view()` 包装：先检查 `request.user.is_active and request.user.is_staff`，不满足时转向后台登录页；默认 `never_cache`，并对非 exempt 视图加 CSRF 保护。通过 staff 门只是“至少能访问后台”，不是拥有全部模型操作权限。

`ModelAdmin` 默认把 `add/change/delete/view` 映射到 `request.user.has_perm()`；`view` 权限也可由 change 权限满足。`changelist_view()` 首先要求 view 或 change，否则 `PermissionDenied`。对象级权限钩子接收 `obj`，但默认实现不检查它；若扩展对象级控制，应同时考虑 `get_queryset()`，不能仅隐藏一个按钮。

**AdminForm 不是表单类工厂。** `ModelAdmin.get_form()` 通过 `modelform_factory()` 返回真正的 ModelForm 类，并处理 fieldsets、exclude、readonly 和权限。`_changeform_view()` 实例化 ModelForm，校验后执行 `save_form/save_model/save_related`；再把表单实例、fieldsets、预填充字段和只读字段包装为 `django.contrib.admin.helpers.AdminForm`。后者迭代时产生 Fieldset，供后台模板组织显示。

另外，Admin 的 `changeform_view()` 对非安全 HTTP 方法在调用 `_changeform_view()` 时使用 `transaction.atomic()`，列表批量编辑也有事务；这不能反推项目前台 task_create/update/delete 自动有事务。

## 9. TaskAdmin 列表查询的完整调用链

```text
AdminSite.admin_view(ModelAdmin.changelist_view)
  → 检查 has_view_or_change_permission
  → ModelAdmin.get_changelist_instance
  → ChangeList.__init__
       root_queryset = TaskAdmin.get_queryset(request)
       queryset = ChangeList.get_queryset(request)
       get_results(request)
```

`ModelAdmin.get_queryset()` 从 `_default_manager.get_queryset()` 开始并套用后台排序；没有默认包含前台的 `mine` 规则，也没有 owner 过滤。`ChangeList.get_queryset()` 依次：

1. `get_filters()` 创建 filter specs，让每个 filter 修改 QuerySet。
2. 将允许的剩余 lookup 参数构造成 `Q` 并过滤；非法参数转换为 `IncorrectLookupParameters`，外层重定向到带错误标志的列表页。
3. 必要时 `apply_select_related()`，然后排序。
4. 调用 `get_search_results()`。
5. 若筛选或搜索可能产生重复行，则 `distinct()`。

当前 `list_select_related=("project",)` 在 `apply_select_related()` 中成为 `qs.select_related("project")`；`True` 表示自动跟随允许的关系，`False` 仅在 list_display 含关系字段时自动选择，元组则明确限定字段。

`get_search_results()` 为普通字段生成 `icontains`，当前得到 `title__icontains` 和 `project__name__icontains`。`smart_split()` 拆分关键词，同一词对字段使用 OR，不同词的条件再 AND；`^`、`=`、`@` 分别选择前缀、精确和后端全文搜索入口。跨关系搜索可能引入 JOIN，也因此有去重逻辑。Admin 的 `show_full_result_count` 默认开启，可能在过滤后总数之外再统计 root QuerySet，总数查询不应被忽略。

## 10. VS Code 源码调试路线

以 `python manage.py runserver --noreload` 启动调试，先建立本机专用 staff/superuser 的手段由学习者按安全流程执行，不在课程脚本中创建生产账号。优先断点：

| 顺序 | 模块与符号 | 查看变量 / 操作 |
| --- | --- | --- |
| 1 | `AdminConfig.ready()` | Step Into autodiscover，确认 tasks.admin 导入 |
| 2 | `AdminSite.register()` | `model_or_iterable/admin_class/self._registry` |
| 3 | `AdminSite.admin_view()` 的 inner | `request.user`、staff/active、跳转前路径 |
| 4 | `ModelAdmin.changelist_view()` | 权限；Step Into `get_changelist_instance()` |
| 5 | `ChangeList.__init__/get_queryset()` | `root_queryset/params/query/filter_specs` |
| 6 | `ChangeList.apply_select_related()` | 元组如何转成 `select_related("project")` |
| 7 | `ModelAdmin.get_search_results()` | `orm_lookups/term_queries/may_have_duplicates` |
| 8 | `ChangeList.get_results()` | 两次 count 的可能来源、result_list |
| 9 | `_changeform_view()` | ModelForm 实例与 `helpers.AdminForm` 的区别 |

CALL STACK 中应能区分 URL wrapper、AdminSite 门控、ModelAdmin 视图、ChangeList 查询和 SQL 编译。模板显示 N+1 时先抓 SQL，再断 `list_display` 的关系字段，不要直接改源码。

## 11. 常见误区与熟练使用清单

- 误区：分页自动去重、保证跨请求无重复。实际必须考虑排序唯一性、数据变化和 OFFSET 成本。
- 误区：`count` 每读一次都查库。实际是 cached_property，但原 QuerySet 改变后不应复用旧 Paginator 期待新计数。
- 误区：`get_page` 对所有非法页都回第一页。实际越界回最后一页。
- 误区：`{% if messages %}` 就等于完成消费。迭代与 `used=True` 才是关键，响应阶段负责存储/清理。
- 误区：CookieStorage 装不下就丢失。默认 Fallback 会交给 Session，但仍有必要控制消息体积。
- 误区：is_staff 就是所有模型权限。它只是 AdminSite 入口条件。
- 误区：后台列表自动按前台 owner 权限过滤。当前 TaskAdmin 没有这种过滤。
- 误区：`AdminForm` 负责模型校验。真正校验的是 ModelForm；AdminForm 是展示适配器。

熟练使用时应能独立做到：给稳定排序的分页写边界测试；解释一次列表请求的两类核心 SQL；用测试 Client 验证消息只显示一次；用 resolver 名称定位 Admin URL；配置受限的搜索和 select_related；用真实用户权限验证匿名、非 staff、只读 staff 和可编辑 staff；用 `assertNumQueries` 给后台列表建立 SQL 预算。

## 12. 自测、独立任务与待验证

### 自测

1. 为什么 `Page` 是 Sequence，而 `Paginator.page()` 不立即等于模型列表？
2. `Paginator.count` 的 cached_property 与 QuerySet `_result_cache` 分别缓存什么？
3. 默认空列表、`page=999`、`page=abc` 各得到什么？
4. 消息为何适合 PRG（POST/Redirect/GET），第一次不渲染时为何不丢？
5. `AdminSite._registry` 中保存类还是实例？注册发生在哪个启动阶段？
6. `TaskAdmin.search_fields` 中跨关系条件如何组合，为什么可能 distinct？
7. Admin 表单与 `AdminForm` 的输入输出分别是什么？

### 独立任务（不替你修改业务）

设计一个 Admin 验收实验：准备两个项目及跨项目同名任务，对比无搜索、标题搜索、项目名搜索、筛选加搜索；记录每步 QuerySet、JOIN、COUNT、LIMIT/OFFSET 和结果行数。再给只读 staff 用户分别验证 index、changelist、change GET 与 change POST。提交 SQL 日志和断言，不修改 Django 源码。

### 待学习者验证

- [ ] 实际捕获第 2 页的 SQL 与查询条数；当前文档未替你执行此捕获。
- [ ] 断点走完消息两次 GET 的 `used` 与后端清理。
- [ ] 验证空数据、大页码和非法页码的页面表现。
- [ ] 验证后台搜索多词与跨关系 JOIN 的真实 SQL。
- [ ] 验证 staff 与模型权限矩阵；不要只用 superuser 测试。

## 13. 课程恢复点 / 后续

- 当前完成：静态读取分页、ORM 切片/编译、消息 middleware/storage、Admin 注册/URL/表单/ChangeList；14 项基线测试通过；部署检查仅记录，与本讲无修改关联。
- 下一动作：先做隔离库分页 SQL 实验，再跟消息 PRG 和 Admin 权限调用栈。
- 后续第 19 讲：解释这 14 项测试如何创建内存库、逐用例回滚，以及 Client 为什么没有真实 socket。

## 下一讲

[第 19 讲：测试运行器、事务隔离与进程内 Client](19-testing.md)。
