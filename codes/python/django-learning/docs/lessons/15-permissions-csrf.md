# 第 15 讲：Permissions 与 CSRF——身份、对象授权、请求来源三道边界

## 目标与边界

本讲把三个常被混为一谈的问题拆开：用户是否登录、用户是否允许操作某个 Task、携带合法 cookie 的请求是否确实由本站意图发起。

读者将能解释 `login_required` 的跳转与 `PermissionDenied` 的区别、`ModelBackend` 权限字符串为何不等于 owner 授权、为何当前更新视图用带 owner 条件的 404，以及 CSRF 从 `process_view()` 到 token 比较的真实分支。

范围是 Django 5.2.19 的函数视图装饰器、默认权限后端和 `CsrfViewMiddleware`。不展开第三方行级权限库、OAuth/API token 认证或所有部署代理配置。

## 架构位置：三个独立判定

```text
Authentication：request.user 是谁？
  → login_required：只检查 is_authenticated

Authorization：这个身份能否执行这个动作？
  → ModelBackend：全局/模型权限字符串（默认不支持 obj）
  → 业务对象边界：Task.owner、queryset 过滤、服务层规则

CSRF：这个会触发状态变更的请求是否可信地来自允许来源？
  → CsrfViewMiddleware：safe method / exempt / Origin / Referer / token
```

CSRF 不是权限系统，owner 过滤也不能代替 CSRF。一个所有者本人浏览器里的跨站伪造请求，可能同时带有有效 session cookie 和合法用户身份。

## 项目入口：当前任务视图的真实边界

`tasks/views.py` 的 `task_create/task_update/task_delete` 均有 `@login_required`。更新和删除还执行：

```python
get_object_or_404(Task, id=task_id, owner=request.user)
```

`tasks/templates/tasks/task_detail.html` 只在 `user.is_authenticated and task.owner_id == user.id` 时显示编辑/删除链接。它改善界面，但**直接构造 URL 仍可达视图**，真正的服务端查询才阻止越权。

创建时 owner 由 `request.user` 写入；更新的 instance 已按 owner 过滤；删除只接受 POST 并有 CSRF token。另一方面，`task_detail` 本身无登录/owner 限制，任务列表默认也不只显示本人数据；这是当前项目行为，不应误写成“所有任务数据均已隔离”。

```text
POST /tasks/<id>/edit/
  → Session/Auth middleware：恢复 request.user
  → CsrfViewMiddleware.process_view：校验来源与 token
  → login_required._view_wrapper：is_authenticated
  → task_update：get_object_or_404(Task, id=..., owner=request.user)
  → TaskForm(request.POST, instance=task)
  → 有效则保存，无效则重新渲染
```

## 1. login_required 与 user_passes_test

`django.contrib.auth.decorators.login_required()` 只是：

```python
user_passes_test(lambda u: u.is_authenticated, ...)
```

`user_passes_test()` 返回装饰器，生成的 `_view_wrapper` 调用 `test_func(request.user)`：

- `True`：调用原视图；
- `False`：解析 login URL，并调用 `redirect_to_login()`；同源时把当前完整路径作为 `next`；
- `wraps(view_func)` 保留函数元数据，同时保存 `login_url/redirect_field_name` 给可选 `LoginRequiredMiddleware` 使用。

`permission_required()` 在同一装饰器之上构造 `check_perms()`：先 `user.has_perms(perms)`；`raise_exception=True` 且失败时抛 `PermissionDenied`，否则按未通过测试重定向登录页。

这里有两个容易误判的语义：

1. 普通 `user_passes_test` 对“已登录但测试失败”的用户仍可能跳登录页，不自动变 403。
2. 函数装饰器与 CBV 访问 mixin 并非所有失败策略都相同；第 17 讲的 `PermissionRequiredMixin/UserPassesTestMixin` 经 `AccessMixin` 处理失败时，已认证用户会被抛 `PermissionDenied`。`LoginRequiredMixin` 本身仍只检查登录。

装饰器位置也重要：本项目 `@login_required` 紧贴视图函数，因此 CSRF 中间件通常仍先运行。不要把装饰器理解成替代整个请求管线。

## 2. ModelBackend 权限：模型能力，不是 Task.owner

默认 `ModelBackend` 从用户 `user_permissions` 和 groups 对应 `Permission` 记录生成 `"app_label.codename"` 集合，例如 `tasks.change_task`。

`_get_permissions(user_obj, obj, from_name)` 的真实条件：

- 非 active、匿名用户：空集合；
- `obj is not None`：空集合；
- superuser：全部 Permission；
- 否则读取用户/组权限，并缓存到当前 user 对象的 `_user_perm_cache` 或 `_group_perm_cache`。

`get_all_permissions()` 再合并集合并缓存 `_perm_cache`，`has_perm()` 检查 active 及字符串成员关系。默认 `ModelBackend` **不提供对象级权限**：即便写 `user.has_perm("tasks.change_task", task)`，`obj` 非空使权限集为空，也不会自动比较 `task.owner_id`。

全局权限回答“这个角色是否可执行某类管理动作”，owner 条件回答“这条记录是否属于当前主体”。可以把全局权限用于管理员入口，把 owner/团队规则用于业务对象；二者可组合但不可互换。缓存意味着同一请求中动态改权限后，旧 user 对象可能仍持旧集合，测试时应重新获取用户或清缓存，而不是生产代码随意操作私有属性。

## 3. get_object_or_404：把对象存在性与归属合成一次查询

`django.shortcuts.get_object_or_404()` 先 `_get_queryset()`：模型类转成 `_default_manager.all()`，Manager/QuerySet 也可传入。然后 `queryset.get(*args, **kwargs)`，只捕获 `queryset.model.DoesNotExist` 并抛 `Http404`。

当前条件形成类似：

```sql
WHERE id = <task_id> AND owner_id = <request.user.id>
```

因此不存在与他人所有都返回 404，避免通过状态差异枚举“存在但不属于你”的对象。它不是先 `get(id)` 再 Python if 的包装，owner 条件真正进入数据库查询。

多结果不会被这个快捷函数吞掉，`MultipleObjectsReturned` 仍传播；`id + owner` 因主键唯一通常只有一个结果。`task.owner` 允许 NULL，匿名或未分配 owner 的记录不会因为“未登录”就自动匹配当前用户。

更稳健的查询起点也可写 `Task.objects.filter(owner=request.user)`，再按 id 取对象。重要的是：**每个读、写、删入口都使用同一授权范围**，不要只保护模板或更新而漏掉另一个端点。

## 4. PermissionDenied 与 Http404：语义和响应不同

| 机制 | 来源 | 通常结果 | 合适语义 |
| --- | --- | --- | --- |
| `login_required` 失败重定向 | `is_authenticated=False` | 302 到登录页，带 next | 尚未建立身份 |
| `PermissionDenied` | `django.core.exceptions` | 403，经异常处理渲染 | 身份已知但明确拒绝 |
| `Http404` | 对象查询/路由等 | 404 | 资源在该可见范围内不存在 |
| CSRF `_reject()` | CSRF 中间件直接生成失败响应 | 403，含具体内部 reason | 请求来源/token 不可信 |

`permission_required(..., raise_exception=True)` 可以抛 403；`PermissionRequiredMixin/UserPassesTestMixin` 检查失败且用户已认证时，`AccessMixin.handle_no_permission()` 也会抛 403。当前 `get_object_or_404(..., owner=...)` 则有意把“他人对象”藏在 404 后。选择 403 还是 404 是信息泄露与 API 语义决策，不是框架自动决定。

不要在业务代码里返回一个字面写“403”的 `HttpResponse` 就以为等价于抛 `PermissionDenied`：异常处理、自定义 `handler403`、日志与中间件路径可能不同。

## 5. CsrfViewMiddleware.process_view：先看来源，再看 token

项目启用了 `django.middleware.csrf.CsrfViewMiddleware`。`process_request()` 先把现有 secret 规范到 `request.META["CSRF_COOKIE"]`；格式损坏则生成新的。真正的拒绝判断在 `process_view()`（约 414～469 行）：

1. `request.csrf_processing_done`：已处理则直接放行，避免中间件与装饰器重复。
2. `callback.csrf_exempt`：豁免则返回；但仍可能保留 token 生成能力。
3. GET/HEAD/OPTIONS/TRACE：接受，不做 token 验证。
4. 测试专用 `_dont_enforce_csrf_checks`：接受；普通 Client 默认会设置，所以 CSRF 测试要显式 `enforce_csrf_checks=True`。
5. 若有 `HTTP_ORIGIN`：`_origin_verified()` 不通过立即拒绝，**不会再退化为 Referer 检查**。
6. 无 Origin 且 HTTPS：调用 `_check_referer()`；普通 HTTP 当前不走这个分支。
7. `_check_token()`：secret、POST token/header、格式和常量时间比较。
8. 全部通过 `_accept()` 设置 `request.csrf_processing_done=True`；失败 `_reject()` 调配置的 CSRF failure view 并记录日志。

### Origin 关键分支

`_origin_verified()` 先构造当前 scheme + `request.get_host()` 的 `good_origin`，要求完整字符串相等；不等再查：

- `CSRF_TRUSTED_ORIGINS` 中无 `*` 的精确 origin；
- 按 scheme 分组的通配子域规则，`is_same_domain()` 检查 netloc。

恶意或解析失败的 Origin 会 403。可信跨域前端必须配置 scheme 完整的 trusted origin，不能只写裸主机名碰碰运气。生产环境若代理解析 HTTPS，还要正确配置安全代理解析，否则 good_origin 可能与实际外部来源不符。

### Referer 关键分支

仅在“不安全方法 + 无 Origin + HTTPS”时运行：缺失、畸形、scheme/netloc 不完整、非 HTTPS Referer 都拒绝；然后允许 trusted origins 主机、相应 cookie domain，或未配置 domain 时当前 host:port 的同域匹配。HTTPS 页面收到 HTTP Referer 会判为 insecure，不将网络中间人视同可信来源。

## 6. Cookie、masked token 与比较：不是简单比较两个 cookie

项目默认 `CSRF_USE_SESSIONS=False`，secret 来自 `csrftoken` cookie；若开启会话存储，则从 `request.session["_csrftoken"]` 取，且要求 SessionMiddleware 在前。

`_get_secret()` 对 cookie 做格式检查。secret 标准长度为 32 个字母数字；为兼容旧版，64 长度的存储值可先 unmask。`get_token(request)` 每次都通过 `_mask_cipher_secret(secret)` 生成**新 mask + cipher**，返回 64 字符 token，所以同一 secret 的两个表单 token 字符串可以不同。

校验 `_check_token()`：

1. 无 secret：拒绝 `CSRF cookie not set`；注册/登录 POST 也需要，防 login CSRF。
2. POST 优先读 `request.POST["csrfmiddlewaretoken"]`；缺失才回退到默认 `X-CSRFToken` 请求头（META 键 `HTTP_X_CSRFTOKEN`）。
3. token 仅允许 32 或 64 长度及字母数字；错误长度/字符有具体 reason。
4. 64 长度 token 通过 `_unmask_cipher_token()` 还原 secret；再与 cookie/session secret 做 `constant_time_compare()`。

因此不要断言“表单 token 必须与 csrftoken cookie 逐字相同”，也不要把 token 当密码学密文或登录凭证。mask 是编码机制，真正比较的是还原后的 secret。

模板 `{% csrf_token %}` 经由惰性 context processor 调 `get_token()`，并标记 `CSRF_COOKIE_NEEDS_UPDATE`。`process_response()` 才 `_set_csrf_cookie()`：默认写 cookie 并加 `Vary: Cookie`；session 模式则把 secret 存 session。第 14 讲的 `login()` 会 `rotate_token()`，因此登录前后的 token 不应强行复用。

## 7. 隐藏按钮、隐藏 input、disabled 都不是安全边界

- `task_detail.html` 不显示编辑/删除链接：只是 UI。
- `<input type="hidden" name="owner">`：客户端可任意修改；TaskForm 不接受 owner 才有效。
- HTML `disabled`：浏览器不提交只是前端行为；服务器仍须检验。
- JavaScript 禁止点击/校验：完全可绕过。
- 只有 POST + session cookie：仍可能有 CSRF，必须 token/来源检查和对象授权。

安全审查应从直接 HTTP 请求出发，假设攻击者能控制方法、URL、全部表单字段、header 和 cookie，而不是从“正常用户看不到按钮”出发。

## 异常与边界速查

- 匿名访问创建：通常 302 登录页；已登录访问他人更新：当前 404；无 CSRF token 的 POST：403。三者不要混测成一个结果。
- 普通 Django 测试 Client 会绕开强制 CSRF，造成“明明没 token 却成功”；安全测试必须开启 enforcement。
- `CSRF_TRUSTED_ORIGINS` 配置错误、Host 不被允许、反向代理 scheme 错误，可能表现为 Origin/Referer 403。
- `csrf_exempt` 不是关闭 owner 校验；反之登录与 owner 通过也不能让 CSRF 失败请求执行。
- GET 视图若实际修改数据，safe method 分支不会做 CSRF 防护；应把状态修改限定到适当的不安全方法。
- 权限集合缓存、会话缓存、表单缓存是不同生命周期，不要相互推断。

## VS Code：断点、调用栈与变量操作

| 顺序 | 源码位置 | 观察重点与操作 |
| --- | --- | --- |
| 1 | `user_passes_test._view_wrapper()` | `test_pass`、同源 next 的完整路径；Step Over 未授权跳转 |
| 2 | `ModelBackend._get_permissions()` | `obj` 是否 None、缓存名、权限字符串集合 |
| 3 | `get_object_or_404()` | `queryset.query`、SQL 中 owner 条件；分别用本人/他人对象测试 |
| 4 | `CsrfViewMiddleware.process_view()` | method、exempt、Origin 是否存在、`is_secure()` |
| 5 | `_origin_verified()` | `request_origin/good_origin`、精确与通配匹配 |
| 6 | `_check_referer()` | 缺 Referer、非 HTTPS、trusted host 三个分支 |
| 7 | `_check_token()` 与 `_does_token_match()` | cookie secret、64 token unmask 前后、常量时间比较 |
| 8 | `process_response()` | `CSRF_COOKIE_NEEDS_UPDATE` 和 Set-Cookie，勿在控制台调 `rotate_token()` |

典型拒绝栈：`process_view → _check_token → _reject → csrf_failure`。典型越权栈：`login_required._view_wrapper → task_update → get_object_or_404 → QuerySet.get → Http404`。在调试控制台只打印布尔匹配和主机，不把 sessionid、CSRF secret 当普通日志贴出。

## 可重复实验

### 作者已完成的验证（无写库）

- 已逐段核对本机 `decorators.py`、`backends.py`、`shortcuts.py`、`middleware/csrf.py`、`core/exceptions.py` 及项目所有任务模板与视图。
- 纯内存只读实验已验证：两个 64 字符 masked token 不相同，unmask 均还原原 secret，比较为真；`ModelBackend` 对传入 `obj=Task()` 的权限集合为空。以下 HTTP/数据库实验留给学习者在测试环境执行；作者未发请求、未改开发数据库。

### 学习者测试矩阵（TestCase + 测试数据库）

准备两个用户与各自 Task，使用 `Client(enforce_csrf_checks=True)`。每项独立 arrange，避免 cookie 状态串扰：

| 场景 | 预期 | 证明的边界 |
| --- | --- | --- |
| 匿名 GET 创建页 | 302 登录 | 认证 |
| 已登录 GET 他人编辑页 | 404 | 对象范围 |
| 已登录 POST 自己编辑，带有效 token | 302/成功更新 | 三层均通过 |
| 同上但无 token | 403，数据不变 | CSRF |
| 伪造 Origin 且其他 token 正确 | 403，数据不变 | 来源优先 |
| 带 `tasks.change_task` 权限但非 owner | 仍 404 | 全局权限不替代 owner |
| 隐藏链接不存在时直接 POST 他人删除 URL | 403 或 404 且对象仍在 | UI 非边界 |

纯函数实验可在 `python manage.py shell` 做，不写库：用固定 32 字符 secret 调 `_mask_cipher_secret()` 两次，断言 token 不同、unmask 结果相同，再 `_does_token_match(token, secret)`。这是内部 API 的学习实验，不应成为业务依赖。

## 常见误区

1. “登录了就有权限”——认证只是授权输入之一。
2. “有 change_task 就能改任何 Task”——默认 ModelBackend 不懂 owner，业务仍须过滤。
3. “404 一定是 URL 没配”——也可能是带授权条件的对象查询失败。
4. “token 字符串必须等于 cookie”——64 字符 masked token 先还原再比较。
5. “Origin 不合法还能靠 Referer 通过”——存在 Origin 且失败会立即拒绝。
6. “HTTP 无 Origin 时总会查 Referer”——源码只对 HTTPS 走该分支。
7. “普通测试 Client 没 token 成功说明 CSRF 未启用”——测试模式默认关闭强制检查。

## 熟练使用清单

- [ ] 能为每个修改入口列认证、对象范围、CSRF 三层断言。
- [ ] 会区分模型权限、对象归属和角色策略。
- [ ] 会用带 owner 的 QuerySet 获取对象并解释 404/403 选择。
- [ ] 能用 enforced Client 测有效、缺失、错误 token 与 Origin。
- [ ] 会排查同源 Origin、HTTPS Referer、代理 scheme 和 trusted origins。
- [ ] 不把模板条件、隐藏字段、前端校验计入安全证明。

## 自测与独立任务

1. 为什么 `ModelBackend.has_perm(user, perm, obj=task)` 不是默认对象权限方案？
2. 当前更新视图为什么不存在和他人任务都返回 404？
3. 有 Origin 与无 Origin 的 HTTPS POST 各走哪条来源检查？
4. 为什么两个有效 CSRF token 可以不相等？
5. 独立任务：只新增测试，证明“无权限用户即使猜到他人 Task id 也不能编辑”，并分别验证 GET 与 POST 后数据库未变。

## 待验证与下一讲

- [ ] 在项目测试库运行上述矩阵，记录 302/403/404 以及 CSRF failure reason。
- [ ] 当前任务详情/列表是否应限制为 owner 是产品规则问题，不能由源码臆断；如有需要单独设计并覆盖所有查询。
- [ ] 生产 HTTPS 代理、可信跨域与 SameSite/Secure cookie 需按部署拓扑实测，本讲未作部署验证。

下一讲：[第 16 讲：Template System——从文件查找到节点树与惰性响应](16-template-system.md)。进入模板系统：这些 `{% if user... %}`、`{% csrf_token %}` 与 `{{ task.project.name }}` 如何被编译和执行，以及看似无害的属性访问为何可能发 SQL。
