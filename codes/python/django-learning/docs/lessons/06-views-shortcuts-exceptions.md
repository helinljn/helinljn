# 第 06 讲：视图调用、快捷函数、TemplateResponse 与异常响应

## 目标与边界

本讲从第 05 讲得到的 `callback, args, kwargs` 出发，解释视图怎样被调用，`render()/redirect()/get_object_or_404()` 的完整源码链，以及 `Http404/PermissionDenied/未知异常` 怎样成为响应。

- 环境：Python 3.12.16、Django 5.2.19；以本机源码为准。
- 主线：同步函数视图与 WSGI；CBV 只讲与函数视图的统一 callable 边界，不展开全部 generic view。
- 模板编译、ORM QuerySet 编译、认证权限体系留到后续专题；本讲聚焦接口与状态。
- **已执行**：静态读取 handler、shortcuts、模板响应、异常转换、默认错误视图、debug reporter、Host 校验及 Test Client 相关源码。
- **未执行**：没有修改项目制造异常、运行 VS Code、写数据库或执行完整 Test Client 场景。
- **已运行核对**：纯内存执行 redirect、TemplateResponse、直接异常映射与 Host 校验示例；确认 302/308、未渲染保护、404/403/500 状态及 Host 白名单分支。这些不是完整请求或数据库测试。

## 一、架构位置与项目入口

```text
BaseHandler._get_response(request)
  → resolve_request(request)
  → process_view 中间件
  → make_view_atomic(callback)
  → callback(request, *callback_args, **callback_kwargs)
      → login_required 等装饰器（若有）
      → 项目函数视图
          → ORM/Form 等业务
          → render / redirect / get_object_or_404 / HttpResponse
  → check_response(response, callback)
  → process_template_response + response.render()（若支持）
  → 向外层中间件返回

若 view/render 抛异常：
  → process_exception_by_middleware()
      → 有自定义 response：回到响应路径
      → 否则重抛
  → convert_exception_to_response.inner()
  → response_for_exception(request, exc)
  → 技术 4xx/500 或默认/自定义 error handler
```

项目代表入口：

| 视图 | 本讲关注点 |
| --- | --- |
| `home()` / `health()` | 直接构造 `HttpResponse`，不渲染模板 |
| `project_list()` / `task_list()` | `render(request, template, context)` 的立即渲染 |
| `project_detail()` / `task_detail()` | `get_object_or_404()` 将 DoesNotExist 转成 Http404 |
| `task_create()` | Form 保存后 `messages.success()`，再 `redirect('task_list')` |
| `task_update()` / `task_delete()` | `owner=request.user` 查询约束 + redirect；不是抛 PermissionDenied 的示例 |

`task_update/task_delete` 对“不存在或不属于当前用户”的对象都会得到 Http404，这是**查询收窄**的语义；不要把它讲成已经做了 403 权限响应。

## 二、正常视图调用链：callback 返回之前与之后

### 2.1 `resolve_request()` 的输出怎样进入 callback

第 05 讲的 `ResolverMatch` 可解包为：

```text
callback        URLPattern.callback，可能是装饰器包装后的函数
callback_args   位置捕获参数；path() 通常为空 tuple
callback_kwargs converter 转换后的命名参数 + 默认 kwargs
```

例如 `/projects/42/` 最终等价于：

```python
tasks.views.project_detail(request, project_id=42)
```

`/tasks/7/edit/` 的 callback 是 `login_required` 产生的 `_view_wrapper`，它先求值 `request.user.is_authenticated`，通过后才调用原始 `task_update(request, task_id=7)`；未通过时返回登录重定向 response。这条分支不是异常，也不是 `PermissionDenied`。

### 2.2 `make_view_atomic()`：调用前的可选事务包装

`BaseHandler.make_view_atomic(view)` 检查每个数据库配置的 `ATOMIC_REQUESTS`：

- 开启且 view 不在 `_non_atomic_requests` 中，就用 `transaction.atomic(using=alias)(view)` 包装；
- 异步 view 与 ATOMIC_REQUESTS 的该组合会 RuntimeError；
- 当前项目数据库的有效配置为 `ATOMIC_REQUESTS=False`（已用本机设置只读核对），所以这条主链不增加事务包装；在其他环境仍应检查实际 settings。

这说明 resolver 返回的 callback 还可能被事务边界再次包装；函数视图不是“裸函数指针调用”就结束全部框架职责。

### 2.3 同步 WSGI 对异步 view 的适配

`_get_response()` 在调用前用 `iscoroutinefunction(wrapped_callback)` 检查；异步 view 在同步路径中通过 `async_to_sync()` 执行。异步 `_get_response_async()` 则会把同步 view 用 `sync_to_async(thread_sensitive=True)` 包装。

这与第 04 讲中间件模式适配是同一架构目标：在边界统一 callable 形式。它不意味着同步 ORM 自动变异步，也不消除跨线程成本。

### 2.4 view 异常与返回值的两个检查点

【逐层理解】

```text
try:
    response = wrapped_callback(...)
except Exception as e:
    response = process_exception_by_middleware(e, request)
    if response is None:
        raise
self.check_response(response, callback)
```

- `process_exception` 首个 truthy response 会替换异常；后续正常执行 check_response。
- 若 view 返回 None，抛 `ValueError("The view ... didn't return ... None")`。
- 若返回未 await coroutine，抛专门 ValueError；不是把它当 WSGI iterable。
- 其他非 HttpResponse 对象不一定在这里被严格拒绝；协议层最终要求响应接口，所以视图契约仍应返回合法 response。
- 只有带可调用 `render` 属性的对象才进入模板响应处理；普通 HttpResponse 没有此方法。

快捷函数 `render()` 名字虽然带 render，但返回的是已经渲染的 HttpResponse；`TemplateResponse.render()` 才是这里的延迟渲染接口。

## 三、`render()`：从模板名到已填充 HttpResponse

### 3.1 完整源码链

模块：`django.shortcuts.render()`：

```text
render(request, template_name, context=None,
       content_type=None, status=None, using=None)
  → django.template.loader.render_to_string(
        template_name, context, request, using=using)
      → template_name 是 list/tuple：
           select_template(...) 按候选顺序找到首个模板
         否则：
           get_template(...)
      → template.render(context, request)
      → 返回 str
  → HttpResponse(content, content_type, status)
  → content setter 编码成 bytes
  → 返回 response
```

位置传参对应 `HttpResponse(content, content_type, status)`，因此 `status=201` 等值会进入响应状态校验。`using` 选择模板引擎；`request` 让 DjangoTemplates 后端能应用 request context processors。

### 3.2 对象状态与“立即”的准确含义

调用返回后：

- `type(response)` 是 `HttpResponse`；
- 模板已生成 str，response `_container` 已保存编码后的 bytes；
- 可以重复读取 `.content`、迭代；
- **没有** `TemplateResponse.is_rendered` 状态，也没有等待 `_get_response()` 再渲染；
- `process_template_response` 不会因它而执行。

但 context 里传入的 QuerySet 仍可能惰性：`project_list()` 构造 `Project.objects.annotate(...).order_by(...)` 时没有立刻因快捷函数而查询；模板若迭代 `projects` 才求值。因此“立即渲染”指模板执行发生在 view 内，不等于所有业务对象早已物化。

### 3.3 异常边界

- 模板不存在：`TemplateDoesNotExist` 通常不是 Http404，未处理时成为 500；
- 模板语法/渲染异常：发生在 view 的 `render()` 调用内，可由 view 的 try/except 边界进入 `process_exception`；
- context processor 访问 session/user/messages：依赖对应中间件，直接 RequestFactory 调 view 时可能缺属性；
- HttpResponse 初始化后仍可被外层中间件改 headers/cookies，但业务模板不会被 `process_template_response` 再执行。

## 四、`redirect()`：反解与响应构造，不自动发起新请求

### 4.1 完整源码链

```text
django.shortcuts.redirect(to, *args,
                          permanent=False, preserve_request=False, **kwargs)
  → resolve_url(to, *args, **kwargs)
      1 model 有 get_absolute_url：调用并返回
      2 Promise：str() 求值
      3 './' 或 '../'：原样返回
      4 尝试 django.urls.reverse(to, args=args, kwargs=kwargs)
      5 NoReverseMatch：
          callable → 重抛
          字符串不含 '/' 且不含 '.' → 重抛
          否则回退，把原字符串作为 URL
  → permanent=False：HttpResponseRedirect
     permanent=True：HttpResponsePermanentRedirect
  → HttpResponseRedirectBase.__init__()
      → self['Location'] = iri_to_uri(redirect_to)
      → 长度限制与 scheme 白名单
      → preserve_request 可替换状态码
  → 返回 response
```

项目：

- `redirect('task_list')` → `reverse('task_list')` → `/tasks/` → 302 Location；
- `redirect('task_detail', task_id=task.id)` → `/tasks/<id>/`；
- `redirect('/health/')` → 反解失败后 URL 回退；
- `permanent=True` → 301；`preserve_request=True` 默认临时分支为 307，永久分支为 308。

### 4.2 常见安全与语义边界

- `HttpResponseRedirectBase.allowed_schemes=['http','https','ftp']`，危险 scheme 与超长 URL 会 `DisallowedRedirect`；后者是 `SuspiciousOperation` 子类。
- 接受外部 URL 不代表做了“允许跳转域名”的业务校验；开放重定向仍需应用层策略。
- redirect response 的默认 body 不是本讲重点，客户端是否跟随 Location 由客户端决定；Django 服务端不会自己再请求一次目标 view。
- Test Client 默认只返回 302，`follow=True` 才是测试客户端额外跟随，并记录 `redirect_chain`。
- `NoReverseMatch` 是开发期路由/参数错误，通常成为 500；不要捕获后一律当对象 404。

### 4.3 登录重定向与 shortcut redirect 的关系

`login_required` 使用 `resolve_url(login_url)` 和 `django.contrib.auth.views.redirect_to_login()`，不是简单调用项目的 `redirect('task_list')`。它会构造 `next` 参数并考虑同 scheme/host 时使用相对 full path。二者都最终形成 HttpResponseRedirect，但输入处理职责不同。

## 五、`get_object_or_404()`：只翻译 DoesNotExist

### 5.1 `_get_queryset()`：鸭子类型入口

```text
get_object_or_404(klass, *args, **kwargs)
  → _get_queryset(klass)
      若 klass 有 _default_manager：
          return klass._default_manager.all()
      否则 return klass
  → 若结果没有 .get：ValueError
  → return queryset.get(*args, **kwargs)
  → 只捕获 queryset.model.DoesNotExist：
       raise Http404('No <ModelName> matches the given query.')
```

输入可以是 Model、Manager、QuerySet，甚至满足协议的类似对象；Model 类并不直接调用 `.get()`，而是先取默认 manager 的 `.all()`。

### 5.2 项目三条不同约束

```text
project_detail: get_object_or_404(Project, id=project_id)
task_detail:    get_object_or_404(Task, id=task_id)
task_update:    get_object_or_404(Task, id=task_id, owner=request.user)
```

第三个查询把“存在但非本人”与“不存在”合并为同一查询失败。它可避免通过响应差异直接探测对象存在性，但也意味着不能据此给用户显示“你无权限”的 403 语义；若产品需要区分，应明确设计查询和权限检查。

### 5.3 不被翻译的异常

- `MultipleObjectsReturned`：查询返回多个时仍向外传播，通常 500；
- 数据库连接/SQL 错误：不翻译为 404；
- 字段名错误、类型转换错误：按原异常传播；
- 第一个参数无 `.get`：ValueError，不是 Http404；
- 找到对象：原样返回，response 尚未创建。

`Http404` 本身在 `django.http.response` 定义，是 `Exception` 子类，不是 `HttpResponseNotFound` 子类。**异常与响应是两种对象**；从异常到响应需要外层转换。

## 六、`TemplateResponse`：延迟渲染的状态机

### 6.1 与 `render()` 快捷函数并列比较

| 维度 | `django.shortcuts.render()` | `django.template.response.TemplateResponse` |
| --- | --- | --- |
| 返回类型 | HttpResponse | TemplateResponse（HttpResponse 子类） |
| 模板执行时刻 | view 内立即 | 构造后延迟 |
| 初始内容 | 已编码响应 bytes | 先传空串给父类，再将 `_is_rendered=False` |
| 保存的渲染输入 | 不保留模板状态供后续钩子 | `template_name/context_data/using/_request` |
| process_template_response | 不执行 | 执行，顺序为配置逆序 |
| 未渲染 `.content`/迭代 | 正常 | `ContentNotRenderedError` |
| 主要价值 | 简单直接 | 中间件可改模板/context，延迟到响应阶段 |

`TemplateResponse` 额外保存 `_request`；`SimpleTemplateResponse` 可接受模板对象、模板名或名称列表。

### 6.2 构造与 `rendered_content`

`SimpleTemplateResponse.__init__()`：

1. 保存 `template_name`、`context_data`、`using`；
2. 初始化 `_post_render_callbacks=[]`、`_request=None`；
3. 调 `HttpResponse.__init__('')`，父类暂时把 content 设为空；
4. 再显式 `_is_rendered=False`，纠正父类“空串已经是内容”的假设。

`rendered_content` property：

- `resolve_template()`：字符串 `get_template`，list/tuple `select_template`，否则当模板对象；
- 这里的“模板对象”需实现后端模板的 `render(context, request)` 协议；低层 `django.template.Template.render(context)` 不是同一接口，不能未经适配直接传入；
- `resolve_context()`：默认原样返回；
- `template.render(context, self._request)`；
- **只返回新 str，不设置最终 content，也不切换 is_rendered**。

### 6.3 `render()` 与 post-render callback

【逐行精读】

```text
retval = self
if not _is_rendered:
    self.content = self.rendered_content
        → content setter 调 HttpResponse.content.fset
        → _is_rendered=True
    for post_callback in _post_render_callbacks:
        newretval = post_callback(retval)
        若非 None，retval = newretval
return retval
```

再次调用时已渲染则跳过渲染块，通常直接返回 self。`add_post_render_callback()` 若已经渲染则立即调用，否则入队。

**返回值不可忽略**：callback 可以返回替代 response，所以应写 `response = response.render()`，与 `_get_response()` 和 `response_for_exception()` 一致。调试变量时重点看 `_is_rendered`、`.content` 访问前后、`retval is self`。

### 6.4 handler 中渲染和异常路径

`_get_response()`：

1. 对 `process_template_response` 逐个赋值 `response = middleware_method(request, response)`；
2. 每次 `check_response()`，防 None；
3. `try: response = response.render()`；
4. render 异常先给 `process_exception`，无人处理再重抛。

`response_for_exception()` 最后还有兜底：如果错误 handler 返回未渲染且带 render 的 response，也强制 render，避免 WSGI 迭代未渲染 TemplateResponse 时 `ContentNotRenderedError`。

## 七、`convert_exception_to_response()`：真正的外边界

模块：`django.core.handlers.exception`。

`load_middleware()` 围绕核心和每个 middleware callable 使用它。同步版本：

```text
try:
    response = get_response(request)
except Exception as exc:
    response = response_for_exception(request, exc)
return response
```

异步版本 await callable，再通过 `sync_to_async(response_for_exception, thread_sensitive=False)` 转换。

**设计原因**：每一层向内调用时，可以预期“要么返回 response，要么本边界转换”，避免异常随意穿透整个协议栈。内层已转换的 500 对外层就是普通 response；外层不会再次进入同一个异常分支。

边界之外的错误仍可能存在：构造 WSGIRequest 前、response 内容网络迭代中、自定义 handler 严重错误等，不能承诺此装饰器覆盖所有故障。

## 八、`response_for_exception()`：分派表必须精确

### 8.1 `Http404`（含 `Resolver404`）

```text
DEBUG=True：
  debug.technical_404_response(request, exc)
DEBUG=False：
  get_exception_response(request, resolver, 404, exc)
    → resolver.resolve_error_handler(404)
    → 当前 urlconf.handler404 或默认 django.views.defaults.page_not_found
```

技术 404 尝试从 `exc.args[0]['path'/'tried']` 或 `request.resolver_match.tried` 提取诊断；无匹配的 Resolver404 与视图主动 Http404 的可用信息不同。

默认 `page_not_found` 返回 `HttpResponseNotFound`，context 有 quote 后的 request_path 与 exception 表示；若没有 `404.html`，使用内置简单页面。DEBUG=False 才使用项目自定义 handler404 的正常分支。

普通 Http404 分支默认**不发送** `got_request_exception`；它不是未捕获 500。

### 8.2 `PermissionDenied`

不区分 DEBUG：

```text
get_exception_response(..., 403, exc)
  → handler403 / django.views.defaults.permission_denied
→ log_response('Forbidden (Permission denied): ...')
```

默认返回 `HttpResponseForbidden`。有 `403.html` 时，模板 context 包含 `exception=str(exc)`；没有则内置简单 403 页面。

**生产注意**：不要把敏感授权细节写进异常消息又直接展示；自定义 403 模板应遵循最小披露。未登录访问 `login_required` 视图通常是 302 登录页，不等于自动 403。

### 8.3 400 家族不是都走同一条件

| 异常 | DEBUG=True | DEBUG=False | 其他动作 |
| --- | --- | --- | --- |
| `MultiPartParserError` | handler400 | handler400 | log_response |
| `BadRequest` | `technical_500_response(..., status_code=400)` | handler400 | log_response |
| `SuspiciousOperation` | `technical_500_response(..., status_code=400)` | handler400 | `django.security.<类名>` logger |

对 `RequestDataTooBig/TooManyFieldsSent/TooManyFilesSent`，还会 `request._mark_post_parse_error()`，避免错误页再次访问 POST 触发同一解析异常。

**函数名不决定 HTTP 状态**：技术 `technical_500_response(..., status_code=400)` 最终是 400，不是 500。

### 8.4 未知异常：技术 500 与生产 500

```text
signals.got_request_exception.send(sender=None, request=request)
response = handle_uncaught_exception(request, resolver, sys.exc_info())
log_response(..., exception=exc)
```

`handle_uncaught_exception()` 顺序：

1. `settings.DEBUG_PROPAGATE_EXCEPTIONS=True`：裸 `raise`，不重包装，异常向外传播；
2. `settings.DEBUG=True`：`debug.technical_500_response(request, *exc_info)`；
3. 否则 `resolver.resolve_error_handler(500)` 并调用 callback(request)。

默认 handler500 是 `django.views.defaults.server_error`：

- 尝试加载 `500.html`，用**无 context** 的 `template.render()`；
- 模板不存在则内置简单 `HttpResponseServerError`；
- 不把 request/异常栈直接传给默认 500 模板，减少泄露面。

### 8.5 错误 handler 自己也失败

`get_exception_response()` 包住 error callback：

- 自定义 400/403/404 handler 抛异常：发送 `got_request_exception`，转入 `handle_uncaught_exception()`；
- 500 handler 失败没有同样的一层无限递归兜底，异常会继续向外；
- 错误响应若是未渲染 TemplateResponse，最后统一 render；render 再失败仍可能向外。

因此自定义错误页也应保持简单、可靠，避免依赖容易再次失败的数据库和复杂业务服务。

## 九、技术 500、生产差异与敏感信息

### 9.1 技术 500 的输入与输出

`django.views.debug.technical_500_response(request, exc_type, exc_value, tb, status_code=500)`：

- `get_exception_reporter_class(request)` 创建 reporter；
- `request.accepts('text/html')` 为真时 `get_traceback_html()`，返回 HTML HttpResponse；
- 否则 `get_traceback_text()`，content type 为 text/plain UTF-8；
- 状态默认 500，也可被 400 分支覆盖。

reporter 能遍历异常链、traceback frame、源码上下文、局部变量、settings 和请求元数据。它是本地排错工具，不是生产 UI。

### 9.2 默认过滤不是 DEBUG 页的安全担保

`SafeExceptionReporterFilter`：

- 对含 API/AUTH/TOKEN/KEY/SECRET/PASS/SIGNATURE/HTTP_COOKIE 等名称的设置和 META 有清理规则；
- 支持 sensitive variables/post parameters 标注；
- 但 `is_active()` 为 `settings.DEBUG is False`，DEBUG=True 时敏感变量清理便利不激活。

所以：

- 当前项目 `DEBUG=True` 只能用于受控本机学习；
- 不要把 debug 页截图随意分享：命中敏感名的设置与 META 项（含 SECRET_KEY、`HTTP_COOKIE`）会被 `cleanse_setting()` 掩码成 `********************`，但局部变量、GET 参数、POST 值与 Cookie 值会**原样显示**，`DATABASES` 的 NAME/USER 也会露出；
- 生产 DEBUG=False 使客户端响应友好，但日志、邮件、APM 仍需访问控制和脱敏；
- `DEBUG_PROPAGATE_EXCEPTIONS` 是调试传播开关，不应拿它替代生产错误处理。

## 十、`DEBUG` 与 `ALLOWED_HOSTS`：两套不同防线

### 10.1 Host 在哪里校验

`django.http.request.HttpRequest.get_host()`：

1. `_get_raw_host()` 依次考虑受配置的 `X-Forwarded-Host`、`HTTP_HOST`，或由 SERVER_NAME/PORT 重组；
2. `split_domain_port()` 校验并拆分 host；
3. `validate_host(domain, allowed_hosts)` 做模式匹配；
4. 失败抛 `DisallowedHost`。

`DisallowedHost` 是 `SuspiciousOperation` 子类，因此进入第八节 400 家族，不是 404/500 的一般未知异常。

当前项目 `CommonMiddleware.process_request()` 会调用 `request.get_host()`；此外 `build_absolute_uri()`、登录重定向等也可能间接触发。**不是 WSGIRequest 构造时就必然校验完 Host**。

### 10.2 DEBUG 下空白的特殊许可

当 `DEBUG=True and not ALLOWED_HOSTS`，`get_host()` 临时允许：

```text
.localhost
127.0.0.1
[::1]
```

这是有限的本地开发便利，不是允许任意 Host。`testserver` 不在这三个内置本地变体中，手工 RequestFactory/Test Client 实验可显式 override ALLOWED_HOSTS 包含它，或指定合适的 Host。

### 10.3 生产配置

- `DEBUG=False` 时，`runserver.handle()` 若发现 `ALLOWED_HOSTS` 为空会直接拒绝启动；生产 WSGI 入口也应正确设置，不依赖这条命令检查。
- 应列出真实域名/IP 模式，避免图省事长期使用 `'*'`；Host 影响绝对 URL、重定向、缓存与密码重置链接等安全边界。
- 仅在可信代理架构下配置 `USE_X_FORWARDED_HOST/PORT` 与 `SECURE_PROXY_SSL_HEADER`，否则客户端 header 可能被误信。
- DEBUG 控制技术错误页与部分开发行为；ALLOWED_HOSTS 控制 Host 接受范围。两者相关但不可互相替代。

## 十一、异常到响应的总速查

| 源异常/情况 | 状态与分支 |
| --- | --- |
| URL Resolver404 | Http404 分支；DEBUG 技术 404，生产 handler404 |
| get_object_or_404 未找到 | 同上；异常消息为模型未匹配 |
| PermissionDenied | handler403 → 403，DEBUG 不改变这一主分支 |
| DisallowedHost | SuspiciousOperation → 400；DEBUG 是技术 400 |
| NoReverseMatch | 非特殊 4xx → got_request_exception → 500 主链 |
| TemplateDoesNotExist | 通常同上 500，不是自动 404 |
| MultipleObjectsReturned | 通常同上 500，不被快捷函数吞掉 |
| view return None | check_response ValueError → 500 主链 |
| 任意未处理 Exception | DEBUG_PROPAGATE 优先；否则 DEBUG 技术 500/生产 handler500 |
| process_exception 返回 response | 不再走标准转换，以该 response 回到正常外层 |
| response 流迭代中异常 | 可能已发 header，通常不能重新生成完整技术页 |

## 十二、VS Code 断点、调用栈与 Step Into 策略

继续使用 `runserver --noreload`。正常快捷函数可选 `/projects/<存在的id>/`，但请用测试数据；异常路径优先临时测试 URLconf，不改项目 views。

| 顺序 | 模块 + 符号 | 观察重点 |
| --- | --- | --- |
| 1 | `BaseHandler._get_response()`，约 174 行 | wrapped_callback、callback_kwargs、response |
| 2 | `BaseHandler.make_view_atomic()` | 当前 ATOMIC_REQUESTS 与 view 是否被包装 |
| 3 | 项目 `project_detail()` | project_id 类型、查询返回/异常、render 返回类型 |
| 4 | `django.shortcuts._get_queryset/get_object_or_404` | Model→Manager.all→get；只捕获 DoesNotExist |
| 5 | `django.shortcuts.render()` 与 `loader.render_to_string()` | content str、request/using、HttpResponse 构造 |
| 6 | `django.shortcuts.resolve_url()/redirect()` | name reverse 或 URL 回退、redirect class |
| 7 | `HttpResponseRedirectBase.__init__()` | Location、scheme、状态码 |
| 8 | `SimpleTemplateResponse.__init__/rendered_content/render()` | `_is_rendered` 与 callback retval |
| 9 | `BaseHandler.process_exception_by_middleware()` | 自定义处理是否返回 response |
| 10 | `convert_exception_to_response.inner()` | 异常跨越哪个 callable 边界 |
| 11 | `response_for_exception()`，约 63 行 | `exc` 精确类型与 DEBUG 分支 |
| 12 | `handle_uncaught_exception()`，约 173 行 | DEBUG_PROPAGATE、技术/生产 500 |
| 13 | `debug.technical_500_response()` / `views.defaults.server_error()` | reporter 输入、生产无 context 渲染 |
| 14 | `HttpRequest.get_host()` | raw host、allowed_hosts、DisallowedHost |

正常 `render()` 预期核心栈：

```text
BaseHandler._get_response
tasks.views.project_detail
django.shortcuts.get_object_or_404
QuerySet.get
django.shortcuts.render
django.template.loader.render_to_string
backend Template.render
HttpResponse.__init__ / content.setter
```

未找到对象的异常栈：

```text
BaseHandler._get_response
tasks.views.project_detail
django.shortcuts.get_object_or_404       捕获 DoesNotExist 后 raise Http404
BaseHandler.process_exception_by_middleware
（若无处理）重抛
convert_exception_to_response.inner
response_for_exception
technical_404_response 或 get_exception_response(404)
views.defaults.page_not_found            生产默认路径
```

**Step Into 策略**：

1. 正常请求先 Step Into `get_object_or_404()` 和 shortcuts.render()；ORM `QuerySet.get()` 首轮只观察输入/异常类型，SQL 后续专题再深入。
2. `loader.render_to_string()` 第一轮 Step Over backend 内部，确认 request 和 context 传递即可。
3. 调试异常时在 `response_for_exception()` 入口先看 `type(exc)`，再只进入对应 if 分支；不要顺着所有错误 handler 跑。
4. TemplateResponse 在 content setter 与 `render()` 返回处各停一次，证明状态变化和 retval。
5. Test Client 调试 500 时，若异常在 `Client.check_exception()` 被重抛，先区分“框架已经生成 500 response”与“测试客户端选择重抛”。需要观察响应使用 `Client(raise_request_exception=False)`。

## 十三、可复现实验（A～C 已做只读核对，D 待学习者）

### 实验 A：redirect 与 TemplateResponse 状态，无数据库写入

在 `python manage.py shell` 中：

```python
from django.shortcuts import redirect
from django.template.response import TemplateResponse, ContentNotRenderedError
from django.test import RequestFactory

class MemoryTemplate:
    """符合后端模板协议，而不是低层 django.template.Template。"""
    def render(self, context=None, request=None):
        return 'Hello ' + context['who']

r = redirect('task_detail', task_id=7)
print(type(r).__name__, r.status_code, r['Location'])
r = redirect('task_list', permanent=True, preserve_request=True)
print(type(r).__name__, r.status_code, r['Location'])

request = RequestFactory().get('/', HTTP_HOST='127.0.0.1')
t = TemplateResponse(request, MemoryTemplate(), {'who': 'Django'})
print(t.is_rendered)
try:
    print(t.content)
except ContentNotRenderedError as exc:
    print(type(exc).__name__)
t2 = t.render()
print(t2 is t, t.is_rendered, t.content)
```

预期前两个响应分别为 302 `/tasks/7/`、308 `/tasks/`；TemplateResponse 初始不可读 content，render 后得到 `b'Hello Django'`。编写时已用本机解释器运行修正后的纯内存示例并得到这些结果。低层 `django.template.Template.render(context)` 与后端模板 `render(context, request)` 签名不同，不能直接替换这里的 MemoryTemplate。

### 实验 B：直接观察异常映射，不修改项目路由

```python
from django.core.exceptions import PermissionDenied
from django.core.handlers.exception import response_for_exception
from django.http import Http404
from django.test import RequestFactory, override_settings

request = RequestFactory().get('/', HTTP_HOST='testserver')
for debug in (False, True):
    with override_settings(DEBUG=debug, ALLOWED_HOSTS=['testserver'],
                           DEBUG_PROPAGATE_EXCEPTIONS=False):
        for exc in (Http404('lab missing'), PermissionDenied('lab denied')):
            response = response_for_exception(request, exc)
            print(debug, type(exc).__name__, response.status_code,
                  response.headers.get('Content-Type'), len(response.content))
        try:
            raise RuntimeError('lab boom')
        except RuntimeError as exc:
            response = response_for_exception(request, exc)
            print(debug, type(exc).__name__, response.status_code,
                  len(response.content))
```

这是直接调用转换函数，不经过中间件或 Test Client 重抛；预期 404/403/500 状态不变，但 DEBUG 改变 404 与 500 页面实现，403 主 handler 不随 DEBUG 切换。不要打印或分享完整技术页面。

### 实验 C：Host 校验，纯请求对象

```python
from django.core.exceptions import DisallowedHost
from django.test import RequestFactory, override_settings

for debug, allowed, host in [
    (True, [], '127.0.0.1'),
    (True, [], 'testserver'),
    (False, ['example.com'], 'example.com'),
    (False, ['example.com'], 'evil.test'),
]:
    with override_settings(DEBUG=debug, ALLOWED_HOSTS=allowed):
        request = RequestFactory().get('/', HTTP_HOST=host)
        try:
            print(debug, allowed, host, request.get_host())
        except DisallowedHost as exc:
            print(debug, allowed, host, type(exc).__name__)
```

它只验证 get_host，不经过完整中间件；完整请求还应验证最终 400 和安全日志。

### 实验 D：真实 ORM 与错误响应，放测试数据库

在临时 Django `TestCase` 中执行，不在普通 shell 创建/删除业务数据：

```python
from django.test import Client, TestCase
from tasks.models import Project

class LabTests(TestCase):
    def test_missing_project_becomes_404(self):
        response = self.client.get('/projects/999999999/', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 404)
```

再在**临时测试 URLconf**定义分别抛 Http404、PermissionDenied、RuntimeError 和返回 TemplateResponse 的视图，用 `override_settings(ROOT_URLCONF=...)` 指向它；使用 `Client(raise_request_exception=False)` 比较 DEBUG True/False。测试运行器负责测试数据库创建与销毁；不要在生产库运行写入任务。

## 十四、常见误区

1. **“resolver 返回的就是原始业务函数。”** 可能是 login_required、事务和同步异步适配包装。
2. **“shortcuts.render 与 TemplateResponse.render 相同。”** 一个立即返回 HttpResponse，一个管理延迟状态。
3. **“render 立即执行说明 QuerySet 早已求值。”** 模板迭代才可能是求值点。
4. **“redirect 会由 Django 服务端调用目标视图。”** 只返回 Location，跟随由客户端决定。
5. **“get_object_or_404 捕获所有查询错误。”** 只捕获模型 DoesNotExist。
6. **“对象无权限一定应该 403。”** 当前项目 owner 查询收窄会产生 404，这是具体实现语义。
7. **“Http404 是 HttpResponseNotFound。”** 它是 Exception，需外层转换。
8. **“DEBUG=True 时 PermissionDenied 也显示技术 500。”** 它仍走 403 handler。
9. **“technical_500_response 函数一定返回 500。”** BadRequest/SuspiciousOperation 可传 status_code=400。
10. **“生产 500 也使用 technical_500_response。”** 默认走 handler500 和无 context 的 500.html。
11. **“DEBUG_PROPAGATE_EXCEPTIONS 在 DEBUG 判断之后。”** 它最先判断并裸 raise。
12. **“ALLOWED_HOSTS 在 DEBUG 下为空就允许所有 Host。”** 只有三种本地变体。
13. **“Host 一定在 WSGIRequest 构造时校验。”** 在 get_host() 调用点校验。
14. **“Test Client 抛 RuntimeError 说明 Django 没生成 500。”** 默认客户端会根据信号重抛，需区分。

## 十五、熟练使用清单

- [ ] 能从 ResolverMatch 解包复述到 check_response 和模板响应钩子。
- [ ] 能解释 login_required 包装、ATOMIC_REQUESTS 与 async 适配在调用链的位置。
- [ ] 能写出 shortcuts.render 的 loader→template→HttpResponse 链。
- [ ] 能解释 redirect 的 resolve_url 三种输入与 301/302/307/308。
- [ ] 能准确说出 get_object_or_404 的 Manager.all/get/DoesNotExist 边界。
- [ ] 能演示 TemplateResponse 的未渲染保护、render 状态切换和 post callback。
- [ ] 能背出 Http404、PermissionDenied、SuspiciousOperation、未知异常的分派差异。
- [ ] 能解释 got_request_exception、DEBUG_PROPAGATE_EXCEPTIONS 和自定义 handler 失败。
- [ ] 能配置生产 DEBUG/ALLOWED_HOSTS，并理解技术页/日志泄露风险。
- [ ] 能在 Test Client 中区分响应生成与异常重抛。

## 十六、自测与独立任务

### 自测

1. 为什么 `render()` 返回后不会进入 process_template_response，而 TemplateResponse 会？
2. 为什么 TemplateResponse 的 `rendered_content` 与 `render()` 不能视为同一个操作？
3. `get_object_or_404(Task, id=7, owner=request.user)` 为什么可能同时代表“不存在”和“非本人”？
4. Http404 与 PermissionDenied 在 DEBUG=True 下分别走哪个响应函数？
5. 为什么 BadRequest 的技术响应函数名含 500，客户端却收到 400？
6. 生产 500 handler 自己再次抛异常时，为什么错误页设计要极简？
7. 当前 DEBUG=True、ALLOWED_HOSTS=[] 时，为什么 testserver 与 127.0.0.1 结果不同？
8. 默认 Test Client 的 raise_request_exception 如何影响你对 500 链的判断？

### 独立任务

在临时测试模块建立四个视图：快捷 render、TemplateResponse、Http404、PermissionDenied，再加一个 RuntimeError 视图。使用内存模板或最小临时模板配置，完成：

1. 对两种 render 方式记录 response 类型、view 返回时 is_rendered/content、process_template_response trace；
2. 给 TemplateResponse 添加一个返回替代 response 的 post-render callback，验证为什么必须接收 render() 返回值；
3. 对三种异常分别比较 DEBUG True/False、DEBUG_PROPAGATE_EXCEPTIONS 两种取值；
4. 用 `got_request_exception` 临时 receiver 记录哪些异常触发信号，并及时 disconnect；
5. 在测试数据库创建 Project，对照存在、不存在、多结果 QuerySet 三类 get_object_or_404 行为；
6. 用 Test Client 的 raise_request_exception True/False 对照响应和异常，写清证据边界。

所有测试仅存在于临时测试代码/测试数据库，不修改 Django 或项目业务文件。

## 十七、验证记录、待验证与后续

### 编写时已执行

- 静态读取 `django.core.handlers.base/exception`、`django.shortcuts`、`django.template.loader/response`、`django.http.response/request`。
- 静态读取 `django.views.defaults/debug`、`django.conf.urls`、`django.core.exceptions`。
- 静态读取 `django.test.client` 的 got_request_exception 保存与重抛逻辑，以及 login_required 包装入口。
- 对当前项目 `project_list/project_detail/task_create/task_update/task_delete` 的快捷函数参数与异常语义逐项核对。
- 用本机 Python 做无数据库运行核对：实验 A 修正后的后端协议内存模板、302/308 与 TemplateResponse 状态；实验 B 的 DEBUG 开/关下 404/403/500；实验 C 的四种 Host 组合。另行确认项目 `ATOMIC_REQUESTS=False`、`DEBUG_PROPAGATE_EXCEPTIONS=False`。

### 学习者待验证

- [ ] 项目实际模板文件与 context processor 对 render 链和数据库求值的影响。
- [ ] TemplateResponse post-render callback 返回替代对象的真实 retval。
- [ ] DEBUG True/False 的实际响应类型、Content-Type 与生产自定义错误页。
- [ ] Test Client 重抛前后的 response.exc_info 与调用栈。
- [ ] Host 校验在完整中间件链中的实际触发点及安全日志。
- [ ] 临时测试 URLconf/测试配置下的 ATOMIC_REQUESTS 与 DEBUG_PROPAGATE_EXCEPTIONS 行为，而不是只读项目当前有效值。

## 下一讲

[第 07 讲：ModelBase、字段与模型类是怎样被组装出来的](07-model-metaclass-fields.md)。

本阶段 A2～B3 主链已闭合：服务启动 → WSGI 请求 → 中间件 → URL resolver → view/shortcut → response/exception → close。下一专题可回到项目模型，进入 C1“模型元类、字段、描述符与模型注册”；随后 C2/C3 再解释本讲暂时 Step Over 的 `QuerySet.get()` 和模板迭代触发的 SQL。
