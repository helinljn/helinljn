# 第 14 讲：Sessions 与 Authentication——登录状态怎样跨越请求

## 目标与边界

本讲追踪两条时间线：注册请求中 `UserCreationForm.save() → login()` 做了什么，以及后续请求如何只凭 `sessionid` 恢复 `request.user`。同时解释密码不是如何“解密比较”的、会话 ID 为什么轮换、退出为何清空而非只删一个键。

环境为 Python 3.12.16 / Django 5.2.19；项目未覆盖 `SESSION_ENGINE` 和 `AUTHENTICATION_BACKENDS`，因此分别采用默认 `django.contrib.sessions.backends.db` 与 `ModelBackend`。本讲聚焦同步数据库会话，不展开缓存、签名 cookie、自定义用户模型和异步 API 的全部细节。

## 架构位置：认证、状态存储、中间件三层

```text
认证（证明“你是谁”）
  UserCreationForm / AuthenticationForm
    → authenticate() → 后端 → check_password()

登录（把身份绑定到本次会话）
  login() → 写 _auth_user_id/_auth_user_backend/_auth_user_hash
          → cycle_key() 或 flush() → rotate_token()

会话（在请求之间保存服务端状态）
  cookie 中只有 sessionid
    ↔ SessionStore ↔ django_session 表中的签名序列化数据

请求恢复
  SessionMiddleware → AuthenticationMiddleware → SimpleLazyObject
    → 首次访问 request.user → auth.get_user() → backend.get_user()
```

身份验证、权限判断、CSRF 是不同问题。`login()` 不等于授权；session cookie 也不等于密码或完整用户对象。

## 项目入口：从注册到下一次请求

`config/urls.py` 把 `/register/` 指向 `accounts.views.register`，把 `/accounts/` 包含到 `django.contrib.auth.urls`。`accounts/views.py` 的 POST 分支没有显式调用 `authenticate()`：新建用户已经由表单验证并保存，随后直接 `login(request,user)`。

项目 `MIDDLEWARE` 的顺序满足依赖：`SessionMiddleware` 在 `CsrfViewMiddleware` 前，后者又在 `AuthenticationMiddleware` 前。默认会话 cookie 名是 `sessionid`，有效期两周；默认数据库后端把数据存入 `django_session`，不是把整个会话字典明文塞进 cookie。

```text
第一次 POST /register/
  → SessionMiddleware.process_request：SessionStore(旧 cookie 或 None)
  → CsrfViewMiddleware.process_view：先校验注册 POST 的 CSRF
  → AuthenticationMiddleware：挂 request.user 惰性代理
  → register()
      → UserCreationForm(request.POST).is_valid()
      → form.save()：哈希密码、INSERT 用户
      → login(request,user)：修改会话、轮换标识、替换当前 request.user
      → 302 /tasks/
  ← SessionMiddleware.process_response：保存 session，Set-Cookie: sessionid=新键
  ← CsrfViewMiddleware.process_response：登录轮换后的新 CSRF cookie

随后 GET /tasks/
  → 从 sessionid 构造 SessionStore，但尚未加载数据
  → request.user 仍是 SimpleLazyObject
  → 模板或视图第一次访问用户属性
      → auth.get_user()：读会话、加载用户、校验会话认证哈希
  → 后续访问复用 request._cached_user
```

## 1. UserCreationForm：表单已经建立用户，但不会自动登录

实际继承主线是 `UserCreationForm → BaseUserCreationForm → SetPasswordMixin + ModelForm`。

`BaseUserCreationForm` 声明 `password1/password2`，模型字段只有 `username`。其 `clean()` 调用 `validate_passwords()` 检查两次输入；`_post_clean()` 先让 ModelForm 把用户名放入 `self.instance`，再以这个实例运行项目配置的四类密码验证器。`UserCreationForm.clean_username()` 还用 `username__iexact` 拒绝仅大小写不同的已有名字。

`BaseUserCreationForm.save()` 的顺序值得精读：

1. `super().save(commit=False)` 得到尚未保存的用户；
2. `set_password_and_save()` 调 `user.set_password(password1)`，再按 `commit` 保存；
3. 必要时保存 m2m，返回 user。

因此项目 `form.save()` 返回的是密码已哈希且已入库的 `User`，不是原始密码。`login()` 是视图显式执行的另一个动作。若只保存表单而不调用它，下一次请求不会仅凭“刚创建过用户”就自动登录。

## 2. 密码哈希：不可逆校验与透明升级

`AbstractBaseUser.set_password()` 调 `make_password(raw_password)`；默认 hasher 由 `PASSWORD_HASHERS` 第一项决定。数据库中的编码通常含算法、盐和工作参数，不应把它当可逆密文。

`AbstractBaseUser.check_password()` 委托 `django.contrib.auth.hashers.check_password(password, encoded, setter)`：

- `identify_hasher(encoded)` 识别旧格式，选择验证算法；
- `verify_password()` 比较原始输入的派生结果，并判断算法或工作参数是否需升级；
- 匹配且需升级时，`setter()` 调 `set_password()` 并只保存 `password` 字段；
- 不可用密码、未知格式等路径执行虚拟哈希工作，减少时间差泄露。

所以错误密码不会“解码出原文”；密码验证成功有时还会产生一次哈希更新写库。不要把 `user.password == request.POST["password"]` 当验证，也不要在断点输出或日志中展示原始密码。

## 3. authenticate：后端可插拔，而不是固定 User 查询

`django.contrib.auth.authenticate(request=None, **credentials)` 使用 `_get_compatible_backends()`：按 `AUTHENTICATION_BACKENDS` 动态实例化后端，并以签名绑定筛掉不接受这些凭证参数的后端。

每个后端返回：

- `User`：首个成功者被附加 `user.backend = 后端导入路径`，立即返回；
- `None`：继续尝试；
- 抛 `PermissionDenied`：停止尝试。

全部失败会发 `user_login_failed` 信号，凭证中的密码等键先被遮蔽，函数最终返回 `None`。

默认 `ModelBackend.authenticate()` 用 `get_by_natural_key(username)` 查用户，然后 `user.check_password(password)` 和 `user_can_authenticate(user)`。用户不存在时也执行一次默认哈希，降低枚举时间差。`is_active=False` 默认不能认证。

项目注册路径绕过 `authenticate()` 是合理的“已创建身份直接建立登录”，但 `login()` 仍需确定后端。这里项目只有一个默认后端，`_get_backend_from_user()` 可以自动选它；若配置多个后端，直接登录一个未经 `authenticate()` 标注的用户时必须传 `backend="完整导入路径"` 或给用户设置该属性。

## 4. login：保留数据地换键，还是完全换会话

`django.contrib.auth.login()`（约 153～197 行）是安全边界，核心不是简单写 `request.session["user"]`。

### 会话固定防护：cycle_key

若旧会话没有 `_auth_user_id`，执行 `request.session.cycle_key()`。`SessionBase.cycle_key()` 保存当前数据引用，调用后端 `create()` 生成并保存一个新键，再恢复数据缓存，删除旧键。**数据保留，标识变化**，阻止攻击者预先固定匿名会话 ID 后等受害者登录。

### 切换身份或认证哈希变化：flush

若已有认证身份但用户主键不同，或 `_auth_user_hash` 与当前用户密码哈希派生值不匹配，则 `flush()`：清缓存、删后端记录、把键设空。这里不保留另一个用户的会话数据。

### 写入当前请求状态

随后写入三个内部键：

| 键 | 内容 |
| --- | --- |
| `_auth_user_id` | 用户主键的字符串形式 |
| `_auth_user_backend` | 后端导入路径 |
| `_auth_user_hash` | 对当前密码字段计算的 HMAC，用于后续会话失效判断 |

`request.user` 被替换成真实用户，绕过先前代理的匿名缓存；`rotate_token(request)` 同时更换 CSRF secret，最后发送 `user_logged_in`。这些都是**当前请求内状态**，响应 cookie 尚未在这里发出。

## 5. SessionBase 与数据库 SessionStore

`SessionMiddleware.__init__()` 从 `SESSION_ENGINE` 导入 `SessionStore`，`process_request()` 只执行：

```text
request.COOKIES["sessionid"]（可能不存在） → SessionStore(session_key)
```

`SessionBase` 的 `_session` 属性首次访问才 `_get_session()`：有键则 `load()`，无键或加载失败为空字典，并设置 `accessed=True`。写入路径会设置 `modified=True`：不仅 `session[key]=value`，还包括 `delete/pop`（命中时）、`setdefault` 插入新键、`update`、`clear` 等；单纯读取不会。需要注意，通过已取出的嵌套可变对象做原地修改（例如 `session["ids"].append(x)`）不会被自动察觉，必须重新赋值或显式标记。

数据库 `django.contrib.sessions.backends.db.SessionStore`：

- `load()` 按 `session_key` 和未过期条件查询，再 `decode(session_data)`；无记录返回 `{}`，失效键置空。
- `encode()/decode()` 使用带 salt 的签名序列化。签名防伪不等于对数据库内容保密；不要把敏感明文当“加密存储”。
- `create()` 循环生成新键，`save(must_create=True)` 立即创建数据库记录，遇键冲突重试。
- `save()` 将字典编码，并构造含 `session_key/session_data/expire_date` 的模型实例，在事务中强制 insert/update。

### process_response 才保存和写 cookie

`SessionMiddleware.process_response()` 检查 `accessed/modified/is_empty()`：

- 请求带 cookie 且会话为空：删除浏览器 cookie。
- `(modified or SESSION_SAVE_EVERY_REQUEST) and not empty` 且状态码 `<500`：`session.save()`，再 `Set-Cookie` 写当前键及过期、Secure、HttpOnly、SameSite 属性。
- 只访问未修改通常不保存；访问过则补 `Vary: Cookie`。
- 并发请求删除了正在更新的会话时，`UpdateError` 转为 `SessionInterrupted`，避免静默创建异常状态。

所以 `login()` 后的新 cookie 是响应阶段结果；302 本身不会“自动带着 Python 字典跳转”。

## 6. 后续请求：两个中间件与 SimpleLazyObject

`AuthenticationMiddleware.process_request()` 先断言 `request.session` 存在，否则抛 `ImproperlyConfigured`，再挂：

```python
request.user = SimpleLazyObject(lambda: get_user(request))
```

这里的 `get_user` 是同模块的缓存包装：首次触发才调 `django.contrib.auth.get_user(request)`，结果存 `request._cached_user`。未访问用户时，不为匿名请求无条件查询用户表。

真正的 `auth.get_user()`：

1. 从会话读取主键与后端路径；缺失则匿名。
2. 后端路径必须仍在配置中，动态加载并 `backend.get_user(user_id)`。
3. 用户不存在或 inactive 时后端返回 `None`。
4. 对比当前 `get_session_auth_hash()` 与会话值；不匹配时尝试 fallback secrets，无法验证则 `flush()` 并匿名。
5. 最终返回真实用户或 `AnonymousUser`。

**惰性不等于永不查询，也不等于跨请求无查询。** 每个新请求都有新代理和缓存；模板里的 `user.is_authenticated` 同样能触发恢复。修改密码后旧会话通常因认证哈希失效，需要专门机制保留当前会话，不能靠手工保留 `_auth_user_id`。

## 7. logout：清除整个会话并换匿名身份

`auth.logout()` 先在仍有用户上下文时发 `user_logged_out`，再 `request.session.flush()`，最后把当前 `request.user` 设为 `AnonymousUser()`。

`flush()` 与 `cycle_key()` 不可混淆：退出是**删旧数据、清空、键置 None**，不是保留购物车的轮换。项目 `/accounts/logout/` 对应 `LogoutView`，5.2.19 只允许 POST/OPTIONS，模板中的退出表单含 `{% csrf_token %}`；这避免用可预取的 GET 触发状态变更。`LOGOUT_REDIRECT_URL="login"` 决定后续跳转，不负责清除会话。

## 异常与边界

- 调整中间件顺序，让 auth 先于 session：配置错误，而不是匿名用户。
- 多后端直接 `login(request,user)` 未指定 backend：`ValueError`。
- 伪造/过期 sessionid：加载为空，不应异常信任用户。
- 会话只读不写 cookie：默认未修改不必每次保存。
- 请求返回 5xx：响应中间件跳过会话保存，不能把视图内赋值等同已提交。
- `request.session["cart"] = {...}` 后原地改嵌套列表：可能未标记 modified。
- 注册成功不代表下一次请求复用旧 sessionid；它应收到轮换后的键。

## VS Code：断点、调用栈与变量操作

建议在测试数据库或一次性开发用户上操作，不记录真实密码。

| 顺序 | 源码位置 | 观察重点 |
| --- | --- | --- |
| 1 | `BaseUserCreationForm.save()` | commit 前后 `user.pk`、`user.password.startswith(...)`，不输出原文 |
| 2 | `authenticate()` 的后端循环 | `backend_path`、返回 `None/User`、`user.backend` |
| 3 | `ModelBackend.authenticate()` | `user_can_authenticate`，`check_password` 的 Step Into |
| 4 | `auth.login()` 的 `cycle_key/flush` 分支 | 旧 `session.session_key`、旧数据副本、三个 auth 键 |
| 5 | `SessionBase.cycle_key()` | `key`、`data`、新键、旧键删除；勿手动 `save()` |
| 6 | `SessionMiddleware.process_response()` | `accessed/modified/empty`、响应 cookie 的新值 |
| 7 | 下一请求的 `auth.middleware.get_user()` | `_cached_user` 前后、`SimpleLazyObject._wrapped` 状态 |
| 8 | `auth.get_user()` | session 主键、backend path、session hash 验证分支 |
| 9 | `auth.logout()` 与 `SessionBase.flush()` | 用户信号、清缓存、删记录、匿名替换 |

关键调用栈一：`register → login → cycle_key → SessionStore.create → save(must_create=True)`。关键调用栈二：`Variable.resolve → SimpleLazyObject → middleware.get_user → auth.get_user → ModelBackend.get_user`。调试控制台可安全观察 `request.session.session_key`、`request.session.modified`、`type(request.user._wrapped).__name__`；不要执行 `request.session.flush()` 作为“观察”。

## 可重复实验

### 作者已完成的静态验证

- 已阅读本机 `forms.py` 的创建用户实现、`hashers.py/base_user.py`、`auth/__init__.py/backends.py/middleware.py`、会话 `base.py/db.py/middleware.py` 和 `LoginView/LogoutView`。
- 已核对默认配置与本项目注册、中间件、重定向；未运行任何会写开发数据库的注册或登录脚本。

### 学习者在 Django TestCase 中验证

用测试 Client 和测试数据库完成以下断言（不要复制为开发库 shell 脚本）：

1. `Client(enforce_csrf_checks=True)` 先 GET 注册页，再带 token POST 合法注册；响应 302 到任务列表，新旧 session cookie 不相同。
2. 同一 client 再 GET 任务页，页面显示新用户名；数据库会话含三个 auth 键，cookie 值不等于用户主键。
3. 注册前在匿名会话放测试标记，注册后标记仍在、键已变；切换另一已登录用户则数据被 flush。此项应作为独立测试，避免污染共享 client 状态。
4. 错误密码 `authenticate()` 为 `None`，正确密码返回带 `.backend` 的用户；inactive 用户失败。
5. POST 退出后会话为空，后续 `request.user.is_authenticated` 为 False，GET 退出不被允许。

对纯哈希机制，可在测试中使用临时 `User` 实例验证 `set_password()` 后字符串不等于原文、`check_password()` 的真假分支；任何调用 `save()` 的实验必须留在测试库。

## 常见误区

1. “session cookie 里存了用户对象/密码”——默认只存随机会话键。
2. “request.user 在中间件阶段已查询数据库”——首次实际访问才解包。
3. “login 每次都 flush”——普通匿名转登录是 cycle_key，保留数据。
4. “logout 只删 `_auth_user_id`”——实际 flush 整个会话。
5. “form.save() 后已自动登录”——项目显式调用 `login()` 才建立状态。
6. “哈希升级与密码修改相同”——升级回调会清 `_password`，不是密码语义变更。

## 熟练使用清单

- [ ] 能画出注册请求与下一请求的会话状态图。
- [ ] 会解释 `cycle_key()` 与 `flush()` 的安全目标及数据差异。
- [ ] 会配置和使用自定义认证后端，并在多后端下显式传 backend。
- [ ] 能用测试 Client 验证 cookie 轮换、惰性用户恢复与退出。
- [ ] 知道会话字典修改、过期、保存条件和 5xx 边界。
- [ ] 不记录原始密码、会话认证哈希或生产 sessionid。

## 自测与独立任务

1. 为什么注册路径不必先 `authenticate()`，却不能省略 `login()`？
2. 在哪个函数里旧会话键删除，在哪个函数里新 cookie 写入？
3. 为什么更改密码可能让其它会话失效？
4. 为什么模板第一次显示用户名也可能触发数据库查询？
5. 独立任务：在测试库写一个不依赖页面文案的会话测试，分别断言“同请求 request.user 已替换”和“下一请求由后端恢复”。

## 待验证与下一讲

- [ ] 在你的 VS Code 调用栈确认响应中间件的反向顺序，以及 CSRF 与 session 两个 `Set-Cookie` 的写入点。
- [ ] 在测试库观察 `check_password()` 的哈希升级分支；不要为观察而修改生产 `PASSWORD_HASHERS`。
- [ ] 当前项目是注册即登录的产品选择；若需要邮箱验证，应另行设计 inactive/激活流程。

下一讲：[第 15 讲：Permissions 与 CSRF——身份、对象授权、请求来源三道边界](15-permissions-csrf.md)。把“已登录”与“能操作这个 Task”分开，并进入 CSRF 中间件：为什么合法 session 仍可能因来源或 token 校验得到 403。
