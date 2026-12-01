# 第 05 讲：URL 匹配、路径转换与反向解析

## 目标与边界

本讲从 `config/urls.py` 与 `tasks/urls.py` 的模块执行开始，解释 `path()/include()` 创建了什么对象，请求路径怎样递归匹配并变成视图参数，以及 `reverse()/redirect()` 怎样走相反方向。

- 环境：Python 3.12.16、Django 5.2.19；以本机源码符号为准，行号只作辅助。
- 主线：`path` 的 `RoutePattern`，必要时对比 `re_path`；不展开 i18n_patterns、Admin 全部 URL 与 `re_path` 正则技巧。
- **已执行**：静态读取 URL 配置、resolver、converter、reverse、shortcut redirect 及项目 URL/视图。
- **未执行**：没有发项目 HTTP 请求、运行 VS Code 或访问数据库。
- **已运行核对**：只读调用项目 `resolve('/tasks/7/edit/')`、`reverse('task_list')`、`reverse('task_detail', kwargs={'task_id': 7})`，以及实验 D 的内存 namespace 反解；得到 `task_id=7`、`/tasks/`、`/tasks/7/`、`/one/3/`、`/two/3/`。

## 一、架构位置与项目入口

URL 系统位于“中间件核心 `_get_response()`”与“视图调用”之间：

```text
BaseHandler.resolve_request(request)
  → get_resolver(urlconf)
  → URLResolver.resolve(request.path_info)
      → URLPattern.resolve / 嵌套 URLResolver.resolve
  → ResolverMatch(func, args, kwargs, ...)
  → request.resolver_match = resolver_match
  → callback(request, *args, **kwargs)
```

项目根 URLconf 由 `config/settings.py` 的 `ROOT_URLCONF='config.urls'` 指定。`BaseHandler.get_response()` 在每个请求设置当前 URLconf，请求结束时 `request_finished` 接收器重置它。

当前业务路由摘要：

```text
config.urls（按 config/urls.py 的声明顺序）
  'admin/' + admin.site.urls           另一棵嵌套路由树
  'accounts/' + include(auth.urls)     另一棵嵌套路由树
  ''                                   tasks.views.home（未命名）
  'health/'                            tasks.views.health（未命名）
  'projects/'                          project_list
  'projects/<int:project_id>/'         project_detail
  'tasks/' + include('tasks.urls')     嵌套 URLResolver
      ''                               task_list
      'create/'                        task_create
      '<int:task_id>/edit/'            task_update
      '<int:task_id>/delete/'          task_delete
      '<int:task_id>/'                 task_detail
  'register/'                          register
```

匹配输入是 `request.path_info`，不带 query string。比如 `/tasks/7/edit/?next=x` 只用 `/tasks/7/edit/` 匹配，`next` 留在 `request.GET`。

## 正常调用链总览

```text
BaseHandler.get_response()
  → _middleware_chain(request)
  → BaseHandler._get_response()
      → resolve_request(request)
          → get_resolver(request.urlconf 或 ROOT_URLCONF)
          → 根 URLResolver.resolve(request.path_info)
              → RoutePattern/RegexPattern.match()
              → URLResolver 递归或 URLPattern.resolve()
              → converter.to_python()
              → ResolverMatch
          → request.resolver_match = ResolverMatch
      → process_view 中间件
      → callback(request, *args, **kwargs)
  → response 返回外层中间件与 WSGI handler
```

反方向由 `reverse()` 从当前 urlconf、script prefix 和 namespace 开始，经 `_populate()` 查找表、converter.to_url 与候选校验生成 URL；`redirect()` 再把结果放进 Location。以下先讲路由对象的建立，再分别精读两条路径。

## 二、启动/导入阶段：`path()` 与 `include()` 建对象

### 2.1 不是注册到全局巨型字典

模块：`django.urls.conf`。

`path = partial(_path, Pattern=RoutePattern)`；`re_path` 同理但 Pattern 是 `RegexPattern`。

`_path(route, view, kwargs=None, name=None, Pattern=None)` 根据 view 分两类：

- **view 是 list/tuple**：视为 `include(...)` 的结果，创建 `RoutePattern(route, is_endpoint=False)` 和 `URLResolver(...)`；
- **view callable**：创建 `RoutePattern(route, name=name, is_endpoint=True)` 和 `URLPattern(...)`；
- 如果误传 `View()` 实例而非 `View.as_view()`，给出专门 TypeError；
- `kwargs` 非 dict 也立即 TypeError。

**对象职责**：

| 对象 | 保存的核心状态 |
| --- | --- |
| `RoutePattern` | 原 route、编译正则、converters、是否终端、name |
| `URLPattern` | pattern、callback、default_args、name；是叶子 |
| `URLResolver` | pattern、urlconf_name、默认 kwargs、namespace/app_name、反向缓存；可继续分枝 |
| `ResolverMatch` | 最终 callback、args/kwargs、route、名称与 namespace 元数据 |

设计上是组合模式：`URLResolver` 和 `URLPattern` 都提供 `resolve(path)`，父节点无需知道下一层是叶子还是子树。

### 2.2 `include()` 在模块导入时就做什么

`django.urls.conf.include(arg, namespace=None)`：

1. 若 arg 是二元 tuple，解出 `urlconf_module, app_name`；不支持的 tuple 长度抛 `ImproperlyConfigured`。
2. 若 URLconf 是字符串，立即 `import_module(urlconf_module)`。因此 `config.urls` 导入时会导入 `tasks.urls`。
3. 取得模块的 `urlpatterns`，并读取模块 `app_name`（若存在）。
4. 计算实例 namespace：显式 `namespace` 或 `app_name`。
5. 返回三元组 `(urlconf_module, app_name, namespace)`，供 `_path()` 构造 URLResolver。

当前 `include('tasks.urls')` 的 `tasks/urls.py` **没有 `app_name`**，也没有显式 namespace，所以这棵 tasks 子树的 app_name 和 namespace 都是 None。它的 `name='task_list'` 可直接 reverse；`tasks:task_list` 当前没有依据。

`include('django.contrib.auth.urls')` 等第三方 URLconf 是否带 namespace，要看对应模块；不能套用 tasks 的结论。

### 2.3 `is_endpoint` 为什么关键

终端叶子需要把剩余路径匹配完；include 分枝只消费前缀。因此：

- `path('', home)` 是 endpoint，根路径匹配后不应有剩余；
- `path('tasks/', include(...))` 不是 endpoint，匹配 `tasks/` 后把剩余 `7/edit/` 交给子 resolver；
- 在 include 的 `re_path` 上错误使用 `$` 会截断后续匹配，系统检查有对应警告。

`path()` 的路由通常**不写开头 `/`**，因为根 resolver 已处理开头斜杠，子 resolver 接收的是父模式消费后的剩余字符串。

## 三、`RoutePattern`：route 怎样变成正则和 Python 参数

### 3.1 `_route_to_regex()`：编译带缓存

模块：`django.urls.resolvers`。

`RoutePattern.__init__()` 调 `_route_to_regex(str(route), is_endpoint)`，保存：

```text
self._route        原始可读 route
self._regex        正则字符串
self.converters    参数名 → converter 实例
self._is_endpoint  是否叶子
self.name          URL 名称
```

`_route_to_regex` 用 `functools.lru_cache` 缓存相同 route/endpoint 的转换结果。它扫描 `<converter:parameter>`：

- 未写 converter 时默认 `str`；
- 参数名必须是合法 Python identifier；
- converter 名未注册则 `ImproperlyConfigured`；
- 普通 route 片段用 `re.escape()`，不把用户文字当正则；
- 参数变为命名捕获 `(?P<参数名>converter.regex)`；
- endpoint 末尾追加 `\Z`，确保完整结束。

例如：

```text
'<int:task_id>/edit/'
→ '^<...>' 的概念形式为：
  ^(?P<task_id>[0-9]+)/edit/\Z
```

实际源码会将普通片段 escape，调试时以 `pattern.regex.pattern` 为准，不要手写近似正则替代它。

### 3.2 惰性正则编译

`RoutePattern.regex` 是 `LocaleRegexRouteDescriptor`：

- 普通 str route 第一次访问时 `re.compile(instance._regex)`，并放入实例 `__dict__`，后续不再走描述符计算；
- lazy translation route 可按 active language 缓存不同编译结果；
- `RegexPattern` 使用的 `LocaleRegexDescriptor` 会把 `re.error` 包装为 `ImproperlyConfigured`；`RoutePattern` 的此描述符则直接 `re.compile()`，其 route 结构、参数名和 converter 名主要在 `_route_to_regex()` 预检，不能笼统声称所有编译错误都被同样包装。

路由声明阶段生成 regex 字符串，首次使用时编译 regex 对象；这两个“编译”不要混淆。

### 3.3 `RoutePattern.match(path)` 的返回值

【逐行精读】

1. `self.regex.search(path)`，正则自身以 `^` 开头，因此是当前剩余路径的前缀匹配；
2. 无 match 返回 None；
3. `match.groupdict()` 得到原始字符串 kwargs；
4. 对每个捕获值调用 `converter.to_python(value)`；
5. converter 抛 `ValueError` 时，本 pattern 返回 None，让 resolver 继续尝试其他模式；
6. 成功返回 `(path[match.end():], (), kwargs)`。

**输出含义**：剩余路径、位置参数、转换后的关键字参数。RoutePattern 不允许非命名捕获，因此 args 总是空 tuple。

### 3.4 converter 的双向契约

模块：`django.urls.converters`。

内置：

| 名称 | regex 概要 | `to_python()` | `to_url()` |
| --- | --- | --- | --- |
| int | `[0-9]+` | `int(value)` | `str(value)` |
| str | `[^/]+` | 原字符串 | 原值 |
| slug | `[-a-zA-Z0-9_]+` | 继承 str | 继承 str |
| uuid | 固定小写十六进制 UUID 形状 | `uuid.UUID()` | `str()` |
| path | `.+` | 可含 `/` 的字符串 | 原值 |

**正向**：请求字符串 → regex 筛选 → `to_python` → view kwargs。

**反向**：Python 参数 → `to_url` → 候选 URL → 再用 regex 校验。

`int` 不保证“数据库中存在该 id”，只保证路径段是非负十进制数字形状；`task_id='abc'` 是路由不匹配，而 `task_id=999` 可能匹配路由后在视图中 404。这是两个层次。

自定义 converter 用 `register_converter(converter_class, type_name)` 注册实例，同时清理 converter 和 route-to-regex 缓存；应放在应用初始化会被导入的位置，而不是请求中临时反复注册。

### 3.5 `RegexPattern` 的必要差异

`re_path()` 不解析 `<int:...>`，直接使用给定 regex：

- 有命名组时只传命名 kwargs，忽略非命名组；
- 没有命名组时把非命名 groups 作为位置 args；
- endpoint 且 regex 以 `$` 结尾时用 `fullmatch()`，否则 `search()`；
- 不做 converter.to_python，捕获值仍是字符串。

不要混用 path route 语法和 raw regex 语法；选一种并明确参数类型。

## 四、`URLPattern` 与 `URLResolver` 的匹配递归

### 4.1 叶子：`URLPattern.resolve(path)`

若 `self.pattern.match(path)` 成功：

```text
new_path, args, captured_kwargs = match
kwargs = {**captured_kwargs, **self.default_args}
return ResolverMatch(
    callback, args, kwargs, pattern.name,
    route=str(pattern),
    captured_kwargs=captured_kwargs,
    extra_kwargs=default_args,
)
```

`path(..., kwargs={'x': ...})` 的 default args 与 URL 捕获合并时，default_args 在展开顺序上覆盖同名捕获值；应避免重名以保持可读性。正常项目没有这种冲突。

`URLPattern` 本身不检查 `new_path`：`path()` 的 endpoint 靠 `_route_to_regex()` 追加的 \Z 保证消费到结尾；但 `re_path()` 只有 endpoint 且正则以 `$` 结尾时才走 `fullmatch()`，否则走 `search()`——`re_path(r'^foo')` 会匹配 `foobar/` 并把尾部剩余丢弃，视图照常调用，不会报错。

### 4.2 分枝：`URLResolver.resolve(path)`

这是本讲核心算法。以根 resolver 为例：

1. `path=str(path)`；调用根 `self.pattern.match(path)`，根 pattern 是 `RegexPattern(r'^/')`，消费开头的 `/`。
2. `tried=[]`，按 `self.url_patterns` **声明顺序**遍历。
3. 对每个 `pattern.resolve(new_path)`：
   - 返回 `ResolverMatch`：合并父级捕获/default kwargs 与子 match，优先子 kwargs；若完全没有命名参数才拼接位置 args；
   - 合并父/子 route，生成完整可读路由；
   - 累积 app_names、namespaces；
   - 返回新的 ResolverMatch。
   - 子 resolver 抛 `Resolver404`：把它记录的 tried 合并进父 tried，继续兄弟模式。
   - 返回 None：记录该 pattern 已尝试，继续。
4. 所有模式失败：抛 `Resolver404({'tried': tried, 'path': new_path})`。
5. 根 pattern 自身不匹配：抛仅含 path 的 Resolver404。

`Resolver404` 在 `django.urls.exceptions` 中继承 `Http404`。因此它不是最终 HTTP response，而是路由阶段的可携带诊断信息的异常；外层异常转换在第 06 讲处理。

`tried` 解释 DEBUG 404 页面为什么能列出 attempted patterns。生产环境不能把这页当公开 API 文档。

### 4.3 URLconf 的懒加载与对象缓存

`get_resolver(urlconf=None)`：

- None 时读取 `settings.ROOT_URLCONF`；
- 委托 `_get_cached_resolver(urlconf)`；
- `_get_cached_resolver` 用 `@functools.cache`，按 urlconf 返回同一个根 `URLResolver(RegexPattern(r'^/'), urlconf)`。

`URLResolver.urlconf_module` 与 `url_patterns` 是 cached_property：

- 字符串 urlconf 第一次访问时才 import；
- 读取其 `urlpatterns`；
- 不可迭代时抛 `ImproperlyConfigured`，并提示循环导入可能性。

include 字符串所指的子模块在根 URLconf import 时就可能被导入，而**根 urlconf 本身**由 resolver 首次使用时加载；这两种“何时 import”要分清。

### 4.4 ResolverMatch 不只是 callback

`ResolverMatch.__init__()` 保存：

- `func/args/kwargs`：可直接解包给 `_get_response()`；
- `url_name/route/tried`：名称、完整路由、匹配诊断；
- `app_names/app_name` 与 `namespaces/namespace`：列表及冒号连接字符串；
- `captured_kwargs/extra_kwargs`：区分 URL 捕获与额外默认参数；
- `_func_path`：CBV 用 view_class，否则函数模块与名称；
- `view_name`：namespace + url_name，若未命名则回退到 `_func_path`。

它实现 `__getitem__()`，使 `callback, args, kwargs = resolver_match` 可用；但请求对象上保留的是完整实例。项目 `home` 未命名时 `url_name=None`，`view_name` 可为 `tasks.views.home`，这不等于能写 `reverse('home')`。

## 五、当前项目的实际匹配过程

### 5.1 `/projects/42/`

```text
request.path_info = '/projects/42/'
根 '^/' 消费 '/'
  依次尝试 admin/、accounts/、''、health/、projects/ ...
  'projects/' 未命中完整 endpoint，继续
  'projects/<int:project_id>/' 命中
    captured kwargs = {'project_id': '42'}
    IntConverter.to_python → 42
    new_path = ''
  ResolverMatch.func = tasks.views.project_detail
  ResolverMatch.kwargs = {'project_id': 42}
调用 project_detail(request, project_id=42)
```

视图里 `get_object_or_404(Project, id=project_id)` 才开始数据库存在性检查。

### 5.2 `/tasks/`

```text
根 '^/' → 剩余 'tasks/'
根 URLResolver('tasks/') 前缀命中 → 剩余 ''
  子 URLPattern('') endpoint 命中 ''，name='task_list'
  func = tasks.views.task_list, kwargs={}
```

`task_create`、`task_update`、`task_delete` 有 `@login_required`；resolver 返回的是装饰后的 callable，登录处理在视图调用边界，不是路由匹配条件。路由只选 callable，不知道用户是否能访问。

### 5.3 `/tasks/7/edit/` 与 `/tasks/7/`

`tasks/` 后子树按声明顺序：

```text
''             不匹配 '7/edit/'
'create/'      不匹配
'<int:task_id>/edit/'
               匹配 7/edit/，to_python(7)，先于 detail 命中
'<int:task_id>/delete/'
'<int:task_id>/'
               对 /tasks/7/ 才最终命中 detail
```

edit/delete 放在通用 detail 前让结构直观；本例 detail 的 `\Z` 也使它不能吞掉 `7/edit/`。不要泛化成“Django 自动选择最具体路由”：它按列表顺序，首个成功者胜出。

### 5.4 失败示例

- `/tasks/abc/`：edit/delete/detail 的 int regex 均失败，最终 Resolver404；不会因为 view 类型标注 `task_id:int` 再自动转换。
- `/tasks`：当前路径无末尾 `/`，tasks include 本身不命中；`CommonMiddleware` 的 APPEND_SLASH 响应逻辑可能另行重定向，不是 `URLResolver` 自动补斜杠。
- `/health/?x=1`：query 不参与匹配，仍命中 health。

## 六、反向解析、namespace 与缓存

### 6.1 正向和反向的数据结构不同

正向 resolve 按路由树扫描；reverse 使用 `URLResolver._populate()` 构建查找结构：

- `_reverse_dict[language_code]`：MultiValueDict，key 为 URL name 或 callback，value 保存候选 pattern、defaults、converters；
- `_namespace_dict[language_code]`：namespace → prefix 与子 resolver；
- `_app_dict[language_code]`：app_name → 实例 namespace 列表；
- `_callback_strs`：可用 callback 路径集合；
- `_populated` 与执行上下文本地 `populating`：避免无意义重复及递归 populate。

`_populate()` **逆序遍历** url_patterns 来建立查找表，使 reverse 对同名模式的候选顺序有确定规则；不要把这个逆序和正向 `resolve()` 的声明顺序混为一谈。

它递归展开无 app_name 的子 resolver，把父 prefix、默认参数、converter 合并进查找项；namespace 分枝则保存在专门字典中。

### 6.2 `reverse()` 的整体流程

模块：`django.urls.base.reverse()`。

1. 未显式传 urlconf 时使用当前 `get_urlconf()`，取得缓存 resolver。
2. `viewname` 可以是名称或 callable；字符串按 `:` 拆 namespace 路径与最后的 view name。
3. 对每个 namespace 查询 `app_dict` 和 `namespace_dict`，处理 `current_app` 与实例 namespace；不存在则 `NoReverseMatch`。
4. 有 namespace prefix 时用 `get_ns_resolver()` 构造缓存的反向 resolver。
5. 调 `resolver._reverse_with_prefix(view, prefix, *args, **kwargs)`。
6. 可选 `query` 用 `urlencode(..., doseq=True)` 或 QueryDict.urlencode 添加；`fragment` 直接附 `#...`。
7. `get_script_prefix()` 提供部署前缀；默认 `/`。

`reverse_lazy` 是 `lazy(reverse, str)`，用于模块加载时尚不能立即 reverse 的声明式场景；它不是另一种路由算法。

### 6.3 `_reverse_with_prefix()`：候选不是“格式化字符串就完事”

- args 与 kwargs 不能同时提供，否则 ValueError；
- 遍历 `reverse_dict.getlist(lookup_view)` 的 possibilities；
- 参数个数、名称集合和 defaults 不匹配就跳过；
- 对 converter 参数调用 `to_url()`；ValueError 使该候选失败；
- 先不 URL-quote 替换候选，再用正则校验它确实能匹配该 route；
- 成功后 `quote(..., safe=RFC3986_SUBDELIMS + '/~:@')` 生成编码 URL，并防止构造 scheme-relative 开头；
- 所有候选失败时抛 `NoReverseMatch`，错误区分“不是有效 name/view”与“name 存在但参数不匹配”。

当前可用示例：

```python
reverse('task_list')                          # '/tasks/'
reverse('task_detail', kwargs={'task_id': 7}) # '/tasks/7/'
reverse('project_detail', args=[42])          # '/projects/42/'
reverse('task_list', query={'status': 'todo'})# '/tasks/?status=todo'
```

错误示例：

- `reverse('home')`：项目根 home 未命名；
- `reverse('tasks:task_list')`：tasks include 无 app_name/namespace；
- `reverse('task_detail')`：缺少 task_id；
- `reverse('task_detail', kwargs={'id': 7})`：参数名不匹配；
- 同时传 args 与 kwargs：ValueError，而不是 NoReverseMatch。

### 6.4 namespace 是实例定位，不只是字符串前缀

`app_name` 表示应用名称；`namespace` 表示该 include 实例。两者默认可相同，但同一应用能被 include 多次，实例 namespace 可不同。

反向查找先用 app 名和 `current_app` 选择实例，再通过 `namespace_dict` 拼 prefix。嵌套 namespace 用 `:` 表示，例如 `outer:inner:detail`。

当前 tasks 没有 namespace，若未来需要，正确设计涉及在 URLconf 设置 `app_name` 并 include 时选择实例 namespace；本讲不修改业务文件，只在临时 URLconf 实验验证。

### 6.5 URL 相关缓存清单

| 缓存 | 内容 | 生命周期/清理 |
| --- | --- | --- |
| `_get_cached_resolver` | urlconf → 根 URLResolver | functools.cache；`clear_url_caches()` 清理 |
| `get_ns_resolver` | namespace prefix/resolver/converters → 反解 resolver | functools.cache |
| `urlconf_module/url_patterns` | 已导入模块和 patterns | cached_property，随 resolver 复用 |
| `LocaleRegex...Descriptor` | 编译正则 | 实例或按语言缓存 |
| `_route_to_regex` | route → regex 字符串/converters | lru_cache；注册 converter 时清理 |
| `_reverse_dict/_namespace_dict/_app_dict` | 反解查找表 | resolver 内按语言构建 |

`clear_url_caches()` 清理 callable、根 resolver 和 ns resolver 缓存。`override_settings(ROOT_URLCONF=...)` 会通过 `setting_changed` 接收器清缓存并重置当前 URLconf；直接改模块全局变量或运行中硬改 settings 不会自动获得同样语义。

**生产运行期**：URLconf 通常在进程中稳定，缓存是性能设计；动态修改 `urlpatterns` 不是常规业务做法，需要谨慎失效相关缓存并考虑并发。

## 七、`reverse → redirect → response` 的边界

`django.shortcuts.redirect(to, *args, permanent=False, preserve_request=False, **kwargs)`：

1. 调 `resolve_url(to, *args, **kwargs)`；
2. 选择 `HttpResponsePermanentRedirect` 或 `HttpResponseRedirect`；
3. 构造响应并设置 `Location`。

`resolve_url()` 依次：

- 有 `get_absolute_url` 的 model：调用它；
- lazy Promise 转 str；
- `./` 或 `../` 相对 URL 原样返回；
- 尝试 `reverse(to, args=args, kwargs=kwargs)`；
- NoReverseMatch 时：callable 必须重抛；若字符串不含 `/` 和 `.`，也重抛；否则把原字符串视为 URL 回退。

因此 `redirect('task_list')` 走 reverse，而 `redirect('/tasks/')` 在反解失败后作为 URL 使用。回退不是鼓励硬编码：写错一个看似 URL 的 name 时，有时会成为外部/相对地址，排错要看 `resolve_url` 分支。

`HttpResponseRedirectBase` 还限制 scheme（默认 http/https/ftp）、最大长度并做 IRI→URI 编码。默认 302；permanent 为 301；preserve_request 时对应 307/308。

视图 `task_update()` 成功后 `redirect('task_detail', task_id=task.id)`，因此将 reverse 的 kwargs 正确传为 `{'task_id': ...}`。`NoReverseMatch` 通常说明开发期 URL 声明/参数错误，不应转成“对象不存在 404”。

## 八、异常与边界速查

| 情形 | 典型异常/结果 | 所在层 |
| --- | --- | --- |
| route converter 名非法、参数名非法 | `ImproperlyConfigured` | pattern 构造 |
| URL 路径无匹配 | `Resolver404`（Http404 子类） | resolver |
| int 路径段形状不对 | 当前 pattern None，最终可 Resolver404 | converter 前的 regex |
| `to_python()` ValueError | 当前 pattern None，继续匹配 | RoutePattern.match |
| 数据库无该 id | 视图 `get_object_or_404` 抛 `Http404` | view/ORM |
| URL name/namespace 不存在 | `NoReverseMatch` | reverse |
| URL name 存在但参数错 | `NoReverseMatch`，带 tried patterns | reverse |
| 同时 args/kwargs | `ValueError` | `_reverse_with_prefix` |
| include namespace 无 app_name | `ImproperlyConfigured` | include 构造 |

另外，反向解析成功不代表当前用户有权限访问，也不执行视图；正向匹配成功也不代表业务对象存在。

## 九、VS Code 断点、调用栈与 Step Into 策略

用 `runserver --noreload`，先请求 `/projects/42/` 或 `/tasks/7/edit/`。后者可能被登录装饰器重定向；观察 resolver 时已能验证匹配，进入数据库操作应使用测试数据/测试环境。

| 顺序 | 模块 + 符号 | 观察重点 |
| --- | --- | --- |
| 1 | `django.urls.conf._path()` | `is_endpoint`、URLPattern 与 URLResolver 的分支 |
| 2 | `django.urls.conf.include()` | tasks 的 `urlconf_module/app_name/namespace` |
| 3 | `RoutePattern.__init__()` 与 `_route_to_regex()` | `_regex/converters/_route`；缓存命中前后 |
| 4 | `BaseHandler.resolve_request()`，约 300 行 | `request.path_info`、urlconf、resolver |
| 5 | `URLResolver.resolve()`，约 660 行 | `new_path/tried/pattern` 每层变化 |
| 6 | `RoutePattern.match()`，约 324 行 | regex match、to_python 前后 kwargs、剩余 path |
| 7 | `URLPattern.resolve()`，约 461 行 | ResolverMatch 的构造参数 |
| 8 | `ResolverMatch.__init__()` | `func/kwargs/url_name/view_name/namespaces` |
| 9 | `django.urls.base.reverse()` | namespace path、script prefix、query |
| 10 | `URLResolver._populate()` | reverse_dict 与正向列表的差异 |
| 11 | `URLResolver._reverse_with_prefix()` | possibilities、candidate_subs、to_url、最终 quote |
| 12 | `django.shortcuts.resolve_url()/redirect()` | name reverse 与 URL 回退的分支 |

预期 `/tasks/7/edit/` 核心栈：

```text
BaseHandler.get_response
... middleware ...
BaseHandler._get_response
BaseHandler.resolve_request
URLResolver.resolve                  根 config.urls
URLResolver.resolve                  tasks/ include 子树
URLPattern.resolve                   <int:task_id>/edit/
RoutePattern.match
IntConverter.to_python
ResolverMatch.__init__
```

返回后 `_get_response()` 调 callback，才进入 login_required 包装和业务 view。栈里可能还有 functools/cache 或 import 帧，应以本机为准。

**Step Into 策略**：

- URLconf 对象构造可在断点 1/2 单独观察一次；请求主线从 `resolve_request()` 开始。
- 在根 resolver 对 admin/accounts 等无关分枝 Step Over；在 tasks include 分枝 Step Into。
- 在 `RoutePattern.match()` 内 Step Into `to_python()`；转换后用调用栈回父帧看 `new_path`。
- reverse 是另一条入口，不要在 HTTP 请求里等它自动发生；直接在 `python manage.py shell` 调 `reverse()` 后调试。
- 不建议一开始 Step Into `normalize()` 和全部 regex helper；先理解查找表输入输出，只有反解候选异常时深入。

## 十、可复现实验（已做部分只读核对，完整清单待复现）

### 实验 A：只读 resolve 当前路由

在 `python manage.py shell`：

```python
from django.urls import resolve
from django.urls.exceptions import Resolver404
for path in ['/projects/42/', '/tasks/', '/tasks/7/edit/', '/tasks/7/', '/tasks/abc/']:
    try:
        m = resolve(path)
        print(path, m.func.__module__, m.func.__name__, m.kwargs,
              m.url_name, m.view_name, m.route, m.namespaces)
    except Resolver404 as exc:
        print(path, type(exc).__name__, exc.args)
```

它不调用视图、不查数据库。重点验证 int 已转为 Python int、include route 拼接、tasks namespace 为空。编写时已运行 `/tasks/7/edit/` 这一条，得到 `task_update`、`{'task_id': 7}`、`route='tasks/<int:task_id>/edit/'` 和空 namespaces；其余路径待学习者完整复现。

### 实验 B：只读 reverse 与错误分类

```python
from django.urls import reverse
from django.urls.exceptions import NoReverseMatch
cases = [
    ('task_list', (), {}),
    ('task_detail', (), {'task_id': 7}),
    ('project_detail', (42,), {}),
    ('home', (), {}),
    ('tasks:task_list', (), {}),
    ('task_detail', (), {}),
]
for name, args, kwargs in cases:
    try:
        print(name, reverse(name, args=args, kwargs=kwargs))
    except NoReverseMatch as exc:
        print(name, type(exc).__name__, str(exc))
print(reverse('task_list', query={'status': 'todo'}))
```

预期前三种成功，后三种分别暴露未命名、未注册 namespace、缺参。编写时已运行前三种与 query 示例，输出与源码一致；错误案例待学习者运行并保存实际错误文本，不把静态阅读当运行证据。

### 实验 C：独立构造 pattern，不调用项目视图

```python
from django.urls.conf import _path
from django.urls.resolvers import RoutePattern
from django.http import HttpResponse

def dummy(request, item_id):
    return HttpResponse(str(item_id))
p = _path('<int:item_id>/', dummy, name='dummy', Pattern=RoutePattern)
print(type(p).__name__, p.pattern._regex, p.pattern.converters)
print(p.pattern.match('12/'))
print(p.pattern.match('abc/'))
m = p.resolve('12/')
print(m.kwargs, type(m.kwargs['item_id']), m.url_name)
```

该实验只操作内存对象。注意直接调用 `URLPattern.resolve()` 时传入的是“当前层剩余路径”，所以是 `12/` 而非 `/12/`。

### 实验 D：临时 URLconf 验证 namespace

在临时测试模块使用内存 patterns 和显式 `(patterns, app_name)`：

```python
from django.http import HttpResponse
from django.urls import clear_url_caches, include, path, reverse
from django.urls.resolvers import URLResolver, RegexPattern

def detail(request, pk):
    return HttpResponse(str(pk))
app_patterns = ([path('<int:pk>/', detail, name='detail')], 'labapp')
patterns = (path('one/', include(app_patterns, namespace='one')),
            path('two/', include(app_patterns, namespace='two')))
resolver = URLResolver(RegexPattern(r'^/'), patterns)
print(reverse('one:detail', kwargs={'pk': 3}, urlconf=patterns))
print(reverse('two:detail', kwargs={'pk': 3}, urlconf=patterns))
clear_url_caches()
```

这展示同 app 多实例 namespace；不需要、也不应修改项目 `tasks/urls.py`。编写时已运行，得到 `/one/3/` 与 `/two/3/`。若在同一进程多次做动态 URLconf 实验，结束清缓存以免污染后续实验。

## 十一、常见误区

1. **“path 路由应该写 `/tasks/`。”** 通常写 `tasks/`，根 resolver 消费前导 `/`。
2. **“include 只是 Python 列表展开。”** 它建立 URLResolver 子树并携带 namespace。
3. **“路由匹配包含 query。”** 不匹配，query 在 GET。
4. **“int converter 查询数据库并验证 id。”** 它只转换路径文本。
5. **“路径参数类型来自 view 类型标注。”** 来自 converter，标注不是转换器。
6. **“Django 找最具体/正则最强的路由。”** 按声明顺序取首个成功匹配。
7. **“404 全是数据库对象不存在。”** 也可能是 Resolver404，阶段不同。
8. **“tasks.urls 有 name 就自动有 tasks namespace。”** 当前无 app_name/namespace。
9. **“未命名 home 可 reverse('home')。”** 不能，view_name 回退不是这个短名。
10. **“reverse 只做字符串插值。”** 还验证参数、to_url、regex 与 quoting。
11. **“redirect(name) 与 redirect(path) 完全同一条分支。”** resolve_url 会尝试 reverse，并有 URL 回退规则。
12. **“运行中修改 URL patterns 后所有缓存自动更新。”** 缓存有多层，动态变更不是默认玩法。

## 十二、熟练使用清单

- [ ] 能说明 path/include 分别创建 URLPattern/URLResolver 的条件。
- [ ] 能解释 endpoint 与 include 前缀匹配的差别。
- [ ] 能画出 `/projects/42/` 和 `/tasks/7/edit/` 的逐层 `new_path`。
- [ ] 能列出 converter 的 regex、to_python、to_url 三个职责。
- [ ] 能读懂 ResolverMatch 的 func/kwargs/route/view_name/namespace。
- [ ] 能区分 Resolver404、Http404、NoReverseMatch 的发生阶段。
- [ ] 能正确 reverse 当前 task/project 路由并传 query。
- [ ] 能解释 app_name 与实例 namespace，不为 tasks 臆造前缀。
- [ ] 能说出至少三类 URL 缓存及 `clear_url_caches()` 的边界。
- [ ] 能解释 redirect 的 name 反解、URL 回退、301/302/307/308。

## 十三、自测与独立任务

### 自测

1. 为什么根 resolver 用 `RegexPattern(r'^/')`，而项目 `path()` 用 RoutePattern？
2. `URLResolver.resolve()` 为什么既接收 None 又捕获 Resolver404，二者分别代表什么？
3. 当前 `/tasks/7/edit/` 的 kwargs 在哪一步由字符串变 int？
4. 为什么 `request.resolver_match.view_name` 的存在不能保证 `reverse('home')` 成功？
5. `_populate()` 与正向匹配都遍历 URL patterns，为什么数据结构和遍历方向不同？
6. 为什么缺 task_id 是 NoReverseMatch，而路径 `/tasks/abc/` 是路由 404？

### 独立任务

不改业务文件，在临时测试模块构造两棵路由树：

1. 一个带父子 converter 的 include，例如 `org/<int:org_id>/` 下 `task/<slug:slug>/`；验证 kwargs 合并和完整 route。
2. 同 app_name 的两个实例 namespace；验证 reverse/current_app 与各自 prefix。
3. 自定义一个 converter，故意让 `to_python` 对某值抛 ValueError，观察是否继续后续 pattern，再验证 `to_url` 失败如何形成 NoReverseMatch。
4. 用 mock 包装 `_get_cached_resolver` 或观察对象 identity，比较重复 get_resolver 与 clear_url_caches 前后差异。

实验只用内存 resolver/Test Client；记录预期与实际，不把调试器展开 lazy 对象造成的副作用混入结论。

## 十四、验证记录、待验证与下一讲

### 编写时已执行

- 静态读取 `django.urls.conf`、`resolvers.py`、`converters.py`、`base.py`、`exceptions.py`。
- 静态读取 `django.shortcuts.redirect/resolve_url` 与 `django.http.response.HttpResponseRedirectBase`。
- 静态读取 `django.test.signals.root_urlconf_changed()`，核对 override ROOT_URLCONF 的缓存清理。
- 对项目根 URL 和 tasks URL 逐条手工走查匹配顺序，确认 `/`、projects、tasks 的视图与参数名。
- 用本机 Python 做无数据库运行核对：`/tasks/7/edit/` 得到 `task_update` 和整数 `task_id=7`，项目 task 反解得到 `/tasks/`、`/tasks/7/`、带 query 的 `/tasks/?status=todo`；实验 D 得到 `/one/3/`、`/two/3/`。

### 学习者待验证

- [ ] 实际 ResolverMatch 输出、converter 类型和 tried 诊断。
- [ ] tasks/auth/admin include 的 app_name/namespace 差异。
- [ ] reverse_dict 的实际 key/value 及同名候选顺序。
- [ ] APPEND_SLASH 对 `/tasks` 的真实响应与本机 DEBUG 下方法边界。
- [ ] VS Code 嵌套 resolver 调用栈和 reverse 独立入口栈。

## 下一讲

[第 06 讲：视图调用、快捷函数、TemplateResponse 与异常响应](06-views-shortcuts-exceptions.md)。

进入路由返回的 callback：看视图调用如何与 `render()`、`redirect()`、`get_object_or_404()` 汇合；再比较 `TemplateResponse` 的延迟渲染，并把 `Http404`、`PermissionDenied` 和未知异常一路跟踪到 `response_for_exception()`、技术 500/生产 500 与 Host 校验。
