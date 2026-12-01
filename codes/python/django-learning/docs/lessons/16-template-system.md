# 第 16 讲：Template System——从文件查找到节点树与惰性响应

## 目标与边界

本讲将模板从“HTML 里插几个变量”还原为一条源码管线：配置产生 `Engine`，Loader 找到源码，`Template` 在加载时编译为节点树，渲染时 `Context + Node` 产生字符串；`TemplateResponse` 则把渲染推迟到视图返回之后。

读者还应能解释 `{{ task.project.name }}` 的查找顺序和 ORM 副作用、自动转义发生在哪一层、为什么 `user` 没有在视图中显式传入也能用，以及 `extends/include` 不是文本替换。

范围是 Django 5.2.19 自带的 DjangoTemplates 后端，不展开 Jinja2、自定义 tag/filter 编写和所有内置节点实现。

## 架构位置：两套 Template 与两个阶段

先区分同名类：

- `django.template.base.Template`：核心对象，持有 `source/nodelist/engine/origin`。
- `django.template.backends.django.Template`：后端适配包装，持有上述核心对象及 backend，统一 `render(context, request)` API。

再区分阶段：

```text
配置/加载/编译（可缓存）
  settings.TEMPLATES → DjangoTemplates → Engine → cached.Loader
    → filesystem.Loader / app_directories.Loader
    → base.Template.__init__() → compile_nodelist()
    → Lexer → Token[] → Parser → NodeList

请求渲染（每次使用当前 Context）
  view → render() 或 TemplateResponse
    → backend.Template.render() → make_context()
    → RequestContext.bind_template() → context processors
    → base.Template.render()/_render() → NodeList.render()
    → Variable/Filter/Extends/Include 等节点 → SafeString
```

这类似脚本虚拟机的“字节码/AST 编译”和“虚拟机执行”，不是每次输出变量都用正则替换模板文件。

## 项目入口：任务详情与表单页

`tasks/views.py` 的 `task_detail()` 调 `render(request, "tasks/task_detail.html", {"task": task})`。`django.shortcuts.render()` 先 `loader.render_to_string()`，然后构造普通 `HttpResponse`，所以在视图返回前已经渲染完成。

该模板 `extends "tasks/base.html"`，覆盖 `content` block，使用 `task.title`、`task.project.name`、`user.is_authenticated` 和 `task.owner_id`。`config/settings.py` 配置：

- 后端 `django.template.backends.django.DjangoTemplates`；
- `DIRS=[BASE_DIR / "templates"]`，放项目级 `registration/*.html`；
- `APP_DIRS=True`，发现 `tasks/templates/tasks/*.html`；
- `request/auth/messages` 三个 context processors。

```text
task_detail()
  → loader.get_template("tasks/task_detail.html")
      → DjangoTemplates.get_template()
      → Engine.get_template()/find_template()
      → Loader 按候选 origin 读文件并编译
  → backend.Template.render(context, request)
      → RequestContext + 显式 {"task": task}
      → base.Template.render()
      → ExtendsNode → base.html 的 NodeList
      → BlockNode(content) → VariableNode(task.title...)
  → HttpResponse(完整字符串)
```

## 1. Engine 与 Loader：目录如何变成候选 Origin

`django.template.backends.django.DjangoTemplates.__init__()` 读取 backend 参数，默认 `autoescape=True`、`debug=settings.DEBUG`，构造核心 `Engine`。

`Engine.__init__()` 在未显式提供 loaders 时依次设置 filesystem 和 app directories loader，并在外层默认包 `django.template.loaders.cached.Loader`。显式配置 `loaders` 时不能再同时设 `app_dirs=True`，否则 `ImproperlyConfigured`。

`filesystem.Loader.get_template_sources()` 对每个目录执行 `safe_join(template_dir, template_name)`，产出带绝对路径的 `Origin`；越界路径会被排除。`app_directories.Loader.get_dirs()` 则返回各已安装应用的 `templates` 目录。外层 cached loader 按名称及 extends skip 历史缓存编译模板或找不到的异常，避免每次重复读盘/解析；开发自动重载有缓存重置机制，不要自行全局清缓存当常规业务逻辑。

`base.Loader.get_template()` 按 origin 顺序 `get_contents()`，第一个成功者成为核心 `Template`。`DIRS` 优先于 app dirs，因此项目级同名模板可遮蔽应用模板；`tasks/` 子目录的命名空间能降低不同应用互相覆盖的概率。缓存 loader 的 `get_template_sources()` 顺序是外层 file system（DIRS）再 app dirs。

## 2. get_template 与 select_template：遍历顺序不同

`django.template.loader.get_template(name, using=None)`：对配置的每个 engine 尝试同一个名字，第一个成功即返回，否则抛出聚合 `TemplateDoesNotExist`。

`select_template(names)`：外层先遍历模板名，内层再遍历 engine，返回第一个可加载者；传入字符串会 `TypeError`，避免把字符串当字符序列。`TemplateResponseMixin.get_template_names()` 返回列表，因此 CBV 最终常走这里。

核心 `Engine.select_template()` 也按名称顺序逐个 `get_template()`，全部失败才报错。`TemplateDoesNotExist.tried/chain` 是定位候选路径和后端链的重要信息，不要只看异常第一行就猜加载目录。

## 3. Template 编译：Lexer、Token、Parser、NodeList

`django.template.base.Template.__init__()` 保存 source 后立即 `compile_nodelist()`。本讲标题中的“compile”对应真实符号 `compile_nodelist()`，不是虚构的 `Template.compile()`。

### Lexer 与 Token

`Lexer.tokenize()` 用 `tag_re` 将源码拆成文本、`{{...}}`、`{%...%}`、`{#...#}`，生成 `Token(token_type, contents, lineno, position)`。`TokenType` 是 `TEXT/VAR/BLOCK/COMMENT`。`DebugLexer` 还记录位置，便于模板错误定位；默认 `DEBUG=True` 时当前项目走它。

Token 只标记语法片段，不知道 `task.project` 如何查询数据库，也不执行 `url/if`。

### Parser 与节点

`Parser.parse()` 顺序消费 token：

- TEXT → `TextNode`；
- VAR → `compile_filter()` 创建 `FilterExpression`，包装成 `VariableNode`；
- BLOCK → 取首词作为命令，从 `self.tags` 找编译函数，生成 `IfNode/ForNode/ExtendsNode/BlockNode` 等；
- `parse_until` 支持 `endif/endfor/endblock` 的递归嵌套，未闭合/未知 tag 产生带 token 的 `TemplateSyntaxError`。

`Node` 定义 `render(context)` 接口，`NodeList.render()` 逐个 `node.render_annotated(context)` 并拼接为 `SafeString`。节点树保存可复用结构；Context 才是每次请求的数据和局部状态。`extends` 必须是首个非文本节点，这个约束由 `Parser.extend_nodelist()` 检查。

## 4. Template.render 与 _render：Context 绑定不是装饰动作

核心 `Template.render(context)`：

1. `context.render_context.push_state(self)` 设置本次模板状态；
2. 若 `context.template is None`，进入 `context.bind_template(self)`，设置 template_name 后 `_render(context)`；
3. 若已经绑定（例如继承/包含内部），直接 `_render()`，不重复绑定。

`_render()` 仅一行主线：`self.nodelist.render(context)`。`Context.bind_template()` 在 finally 中恢复 `template=None`；重复绑定会 `RuntimeError`。`RenderContext` 则保存节点渲染期状态，如 block/extends/include 缓存，其局部作用域与普通变量字典不是一回事。

### Context 是字典栈

`BaseContext.dicts` 从内置 `True/False/None` 开始，`push()` 压入局部层，`__getitem__` 反向查找，离开后 `pop()`。`flatten()` 仅用于合并视图，不表示运行时只有一层。for/include/block 可利用它制造局部变量，避免循环变量永久污染外层。

## 5. Variable 与 FilterExpression：点号背后的算法

`Variable.__init__()` 区分数字、引号字面量、翻译值与点号 lookups；以下划线开头的变量/属性会被拒绝。`FilterExpression` 在编译时解析基础变量、过滤器及参数，并通过 `parser.find_filter()` 验证过滤器存在和参数数量。

运行时 `FilterExpression.resolve(context)` 先 `Variable.resolve()`，再顺序执行 filter，处理 `needs_autoescape/is_safe/expects_localtime` 等属性。`VariableNode.render()` 最后才调用 `render_value_in_context()` 转成输出字符串。

`Variable._resolve_lookup()` 对每一段点号依次尝试：

1. **字典查找** `current[bit]`；
2. **属性查找** `getattr(current, bit)`；
3. **整数索引** `current[int(bit)]`；
4. 得到 callable 时，在不需参数且未禁用时自动调用；`alters_data=True` 或 `do_not_call_in_templates=True` 有专门防护。

缺失通常转成 `VariableDoesNotExist`，再由 `string_if_invalid`（默认空字符串）处理；property 主动抛出的异常并非都被吞掉。不要依赖“模板找不到变量总会静默”来掩盖编程错误，调试时开启模板 logger 并观察具体 token。

### ORM 副作用在哪里发生

`{{ task.project.name }}` 先取 `task.project`。若 Task 是刚由数据库读取且未 `select_related("project")`，ForeignKey 描述符会按 `project_id` 发一次查询，再取 Project.name。模板只是触发者，SQL 来自模型字段描述符，不是 `Variable` 自己生成 ORM 查询。

`task_list` 已使用 `select_related("project")`，每条任务的 project 通常随主查询取出；`task_detail` 当前只用 `get_object_or_404(Task,id=...)`，访问非空 project 时可能额外查询。`{% if task.project %}` 本身就可能加载关系，不是只有 `.name` 才查询。

同理，无参数方法在模板里可以自动执行，QuerySet 在 for/if 中求值也可能发 SQL。性能排查要同时看视图和模板，而不是只数视图函数里的 ORM 调用。

## 6. 自动转义：输出边界，而非输入消毒

`render_value_in_context(value, context)` 做本地化和字符串转换；当 `context.autoescape=True`，调用 `conditional_escape(value)`。普通 `<b>` 会输出为 `&lt;b&gt;`，`SafeString/SafeData` 则保留安全标记。

- `NodeList.render()` 把节点已经处理好的片段拼成 `SafeString`，不等于把所有用户输入标安全。
- `|safe` 是显式信任该值；`|escape` 是**条件转义**（`conditional_escape`），已标记 `SafeData` 的值不会再被转义，真正强制转义要用 `|force_escape`；`{% autoescape off %}` 改变局部 Context 状态。
- 过滤器的 `is_safe` 只在输入为 SafeData 等条件下传播安全标记，不是任意 HTML 的净化器。
- 自动转义针对 HTML 输出上下文，不自动保证 JavaScript、URL、CSS 或 SQL 安全。

正确心理模型是“最后输出节点按上下文转义”，不是“POST 一进来 Django 已把数据改成安全字符串”。

## 7. context processors：user/messages/request 从哪里来

`make_context(context, request)` 有 request 时创建 `RequestContext`，显式业务字典后 push 到更高层；无 request 则只是普通 `Context`，不会运行项目 processors。

`RequestContext.bind_template()` 在核心 Template 首次 render 时执行：收集 `Engine.template_context_processors`，逐个传 request，要求返回 dict 并合并到预留层。显式 `{"task": task}` 位于更高层，可覆盖 processor 同名键。

项目 processors：

- `django.template.context_processors.request` → `request`；
- `django.contrib.auth.context_processors.auth` → `user` 和 `perms`；user 可继续是惰性代理；
- `django.contrib.messages.context_processors.messages` → `messages` 等。

另外 `_builtin_context_processors` 总是包含 `csrf`，它返回惰性 `csrf_token`，只有 `{% csrf_token %}` 等实际求值时才 `get_token(request)`。这就是 `task_detail.html` 没有显式传 user 也能判断登录，以及注册页有 CSRF hidden input 的原因。若直接 `Template(...).render(Context(...))` 而不传 request，不能期待这些变量自动存在。

## 8. extends 与 include：节点协作，不是字符串粘贴

当前项目所有任务页均 extends `tasks/base.html`。`ExtendsNode` 在编译时收集自身 `BlockNode`，渲染时：

1. `get_parent()` 解析并加载父模板，记录 origin 历史防递归；
2. 在 `RenderContext` 的 `BlockContext` 登记子模板 blocks；
3. 调父模板 `_render(context)`，父模板 `BlockNode.render()` 从 block context 选择最具体覆盖；
4. `block.super` 可渲染父 block，但必须存在相应上下文。

因此最终输出以父模板骨架为主，不是先渲染子模板全文再插入父模板某个变量。

`IncludeNode` 独立加载被包含模板，可在 render_context 缓存它。默认在当前 Context 上 push `with` 附加变量后渲染；`only` 使用 `context.new(values)` 隔离外层业务变量，适用于定义清晰的组件接口。include 共享或隔离的是 Context，extends 共享的是 block 覆盖结构，二者用途不同。

## 9. TemplateResponse：为什么视图返回后还可以改 context

`django.template.response.TemplateResponse` 继承 `SimpleTemplateResponse`，保存 `template_name/context_data/_request`，构造时 content 先为空，`_is_rendered=False`。`rendered_content` 才 resolve template/context 并 render；`render()` 将其赋给 `self.content`，使 `_is_rendered=True`，重复 render 不重复执行。

未渲染直接访问 `.content` 或迭代会 `ContentNotRenderedError`。`django.core.handlers.base.BaseHandler._get_response()` 在视图后先应用 `process_template_response` 中间件，再 `response.render()`，所以 middleware 可在渲染前调整 context/template。

普通 `render()` 返回的 `HttpResponse` 没有这段惰性过程。CBV 的 `TemplateResponseMixin.render_to_response()` 默认创建 `TemplateResponse`，这是第 17 讲的重要衔接。

## 异常与边界速查

- 文件不存在：`TemplateDoesNotExist` 带候选 origin；语法错误：`TemplateSyntaxError` 带 token/debug 信息。
- 变量缺失：常变空字符串，但 property/方法内部异常可能继续传播。
- Context 不是 dict：后端 `make_context()` 会 `TypeError`；已传 `Context` 的主要入口需按 API 使用，不能任意互换 request 语义。
- 直接读未渲染 TemplateResponse.content：主动异常，不是空响应。
- 同名模板覆盖：DIRS/应用顺序与缓存决定，不只取决于编辑器打开了哪个文件。
- 自动调用模板方法：可能产生隐藏 SQL 或其它副作用；`alters_data` 是重要防线，不是权限系统。

## VS Code：断点、调用栈与变量操作

| 顺序 | 位置 | 观察重点与操作 |
| --- | --- | --- |
| 1 | `DjangoTemplates.__init__()` / `Engine.__init__()` | dirs、app_dirs、autoescape、实际 loaders |
| 2 | `cached.Loader.get_template()` | cache hit/miss；子 loader 与 cache_key |
| 3 | `base.Loader.get_template()` | origin 顺序、实际选择文件 |
| 4 | `Template.compile_nodelist()` | tokens、`nodelist` 类型，子节点递归 |
| 5 | `Parser.parse()` | TEXT/VAR/BLOCK 分支；`compile_func` |
| 6 | `base.Template.render()` | bind_template 前后 `context.template` 与 processors 层 |
| 7 | `Variable._resolve_lookup()` | `bit`、dictionary→attribute→index；`task.project` 时 Step Into ORM descriptor |
| 8 | `VariableNode.render()` | FilterExpression 输出与 conditional_escape |
| 9 | `ExtendsNode.render()/BlockNode.render()` | BlockContext 的覆盖选择 |
| 10 | `BaseHandler._get_response()` 的 `response.render()` | TemplateResponse `_is_rendered` 从 False 到 True |

典型详情调用栈：`task_detail → shortcuts.render → loader.render_to_string → backend.Template.render → base.Template.render → NodeList.render → VariableNode.render → Variable._resolve_lookup`。在核心 `base.Template` 的断点处可执行 `[(n.__class__.__name__, getattr(n, "token", None)) for n in template.nodelist]` 观察节点结构。若变量是 `get_template()` 返回的后端包装对象，应访问 `project_t.template.nodelist`；包装对象本身没有 `nodelist`。不要调用模型 `delete/save` 来测试模板自动调用。

## 可重复实验

### 作者已完成的验证（无写库）

- 已阅读本机 `engine.py`、三层 loader、`backends/django.py`、`base.py`、`context.py`、`loader_tags.py`、`response.py` 以及请求 handler 的渲染点。
- 已核对项目全部任务模板、注册/登录模板和视图查询；只读运行确认了节点类型、自动转义结果与 `tasks/project_list.html` 的实际 origin，未执行会修改数据库的实验。

### 学习者只读/内存实验

在 `python manage.py shell`：

```python
from django.template import Engine, Context
from django.template.loader import get_template

engine = Engine()
t = engine.from_string("Hello {{ name }}|{{ html }}")
assert [type(n).__name__ for n in t.nodelist] == [
    "TextNode", "VariableNode", "TextNode", "VariableNode"
]
assert t.render(Context({"name": "A&B", "html": "<b>x</b>"})) == (
    "Hello A&amp;B|&lt;b&gt;x&lt;/b&gt;"
)

project_t = get_template("tasks/project_list.html")
print(project_t.origin)  # 应为 tasks/templates/tasks/project_list.html
print(type(project_t.template).__name__)  # 后端包装内的核心 Template
```

数据库相关实验放入 `TestCase`：用 `CaptureQueriesContext` 分别捕获 detail 与 list 渲染；断言 detail 的 project 访问是否额外一条、list 的 `select_related` 是否避免每行一条。QuerySet 求值、context processor 和 auth 恢复也会影响总数，应逐条看 SQL，不写死跨环境总数。

## 常见误区

1. “模板每次渲染都正则替换全文”——先编译 NodeList，loader 可缓存。
2. “变量查找就是 getattr”——先 dict，再 attribute，再索引，随后可能自动调用。
3. “模板没 ORM 代码就没 SQL”——ForeignKey/QuerySet 求值都可查询。
4. “context processor 在所有 Template.render 都执行”——需 request/RequestContext 与绑定过程。
5. “SafeString 来自拼接所以原始输入也安全”——各 VariableNode 已分别转义。
6. “TemplateResponse 构造好就有 content”——真正渲染在 handler/显式 render 时。

## 熟练使用清单

- [ ] 能解释 backend Template 与 base Template 的职责。
- [ ] 会从异常 tried/chain 和 origin 定位模板加载问题。
- [ ] 能读 NodeList 并指出变量、block、extends 对应节点。
- [ ] 能用 SQL 捕获定位模板触发的 N+1，并用 select_related/prefetch_related 修正数据获取。
- [ ] 能区分 Context/RenderContext、显式 context/processors、extends/include。
- [ ] 能安全使用 autoescape/safe，并选择普通 HttpResponse 或 TemplateResponse。

## 自测与独立任务

1. `select_template()` 为什么拒绝字符串？它和 `get_template()` 的遍历顺序是什么？
2. `bind_template()` 为什么触发 context processors，而 `_render()` 不触发？
3. 为什么 `task_list` 与 `task_detail` 的 project 查询行为不同？
4. `render()` 与 `TemplateResponse` 的渲染时机差多少，谁能利用这个间隔？
5. 独立任务：仅在测试里构造带 `<script>` 的 Task.title，分别验证默认转义和显式 safe 的输出，不保存到开发库。

## 待验证与下一讲

- [ ] 用 VS Code 确认 DEBUG 下实际为 DebugLexer，并观察缓存命中后的断点是否还进入文件读取。
- [ ] 用测试库记录详情页真实 SQL，判断是否为查询集/用户/消息之外的 project 查询。
- [ ] `include ... only` 对内置 csrf processor 的具体需求，应在自定义组件实验中单独验证，不凭空推广。

下一讲：[第 17 讲：Class-Based Views——as_view、MRO 与可组合请求流程](17-class-based-views.md)。用 CBV 重新组织 GET/POST：`View.as_view()` 每请求新建实例，Mixin 通过 MRO 合作，`TemplateResponseMixin` 则复用本讲的延迟渲染。
