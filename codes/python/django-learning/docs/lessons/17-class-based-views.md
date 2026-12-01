# 第 17 讲：Class-Based Views——as_view、MRO 与可组合请求流程

## 目标与边界

本讲从 `View.as_view()` 返回的一个函数出发，说明类视图最终仍接入普通 URL callable；再追踪 `setup/dispatch`、每请求实例状态、Template/Form/ModelForm mixins，以及 CreateView/UpdateView 的 GET/POST 流程。

读者应能阅读真实 MRO 而不是背诵“CBV 很魔法”，选择一个合适的 `super()` 扩展点，并为 owner 边界和成功消息补齐函数视图已有行为。最后给出**不修改业务、不注册 URL** 的 Task CBV 等价示例与测试点。

范围是 Django 5.2.19 的同步通用编辑视图。日期/List/Delete 通用视图、异步 handler 与所有第三方 CBV 库不展开。

## 架构位置：类负责组织，函数负责接入

```text
URLconf 导入时
  TaskCreateView.as_view(form_class=TaskForm)
    → 校验 initkwargs → 创建闭包 view(cls, initkwargs) → 返回函数

每次 HTTP 请求
  view(request, *args, **kwargs)
    → self = cls(**initkwargs)        # 新实例
    → self.setup(...)                 # request/args/kwargs/head
    → self.dispatch(...)              # LoginRequiredMixin → View.dispatch
    → self.get/post(...)              # BaseCreateView/BaseUpdateView
    → FormMixin.get_form() → is_valid()
    → form_valid()/form_invalid()
    → HttpResponseRedirect 或 TemplateResponse
```

类属性是配置，实例属性是本次请求状态。不要把 CBV 实例当游戏服务器里跨连接共享的长期 service 对象；`as_view()` 闭包长期存在，但每请求的 `self` 都是新的。

## 项目入口：函数视图现有约定

`tasks/urls.py` 当前把 `task_create/task_update` 直接注册为函数视图。本讲**不改这些 URL 或业务文件**。

要保留的行为：

| 行为 | 创建 | 更新 |
| --- | --- | --- |
| 认证 | `@login_required` | 同左 |
| 对象范围 | 新建内存 Task | `id + owner=request.user` 查询，失败 404 |
| GET | 空 TaskForm | 带 instance 的 TaskForm |
| POST 无效 | 原表单重渲染 | 同左 |
| POST 有效 | `commit=False` 补 owner 再 save | `form.save()` |
| 消息 | “任务创建成功。” | “任务更新成功。” |
| 跳转 | `task_list` | `task_detail(task_id=task.id)` |
| 模板 context | form | form + task |

如果 CBV 只写 `model=Task; fields=[...]`，可能会自动造表单，但 owner、查询约束、模板名、消息和 URL 参数名都未必符合项目。因此“使用 CreateView”不是“行为自动等价”。

## 1. View.as_view：配置期校验，请求期实例化

`django.views.generic.base.View.as_view()`（约 81～124 行）由 `@classonlymethod` 标记。`django.utils.decorators.classonlymethod` 继承 `classmethod`，从实例访问会抛 `AttributeError`：意图是 URL 配置从类构造 callable，而非从某次请求实例继续造视图。

### as_view 调用时做什么

- 遍历 `initkwargs`：键不能是 `get/post` 等 HTTP 方法名，且类必须已有同名属性，否则 `TypeError`。这是配置错误快速失败。
- 定义闭包 `view(request,*args,**kwargs)`，捕获 `cls/initkwargs`。
- 给闭包附加 `view_class/view_initkwargs`，复制 doc/module/annotations 和 `cls.dispatch.__dict__`。`csrf_exempt/login_required` 等 dispatch 装饰器属性因此能传到底层函数。
- 若 handler 全部同步/异步一致则标记 async；混用会 `ImproperlyConfigured`。

`TaskCreateView.as_view()` 返回的不是类实例，而是函数；URL resolver、CSRF 中间件和测试工具仍可把它当普通 view callable。可通过 `callback.view_class` 检查实际类。

### 每请求做什么

```python
self = cls(**initkwargs)
self.setup(request, *args, **kwargs)
return self.dispatch(request, *args, **kwargs)
```

`View.__init__()` 把 initkwargs 赋为实例属性。`setup()` 若有 get 无 head，则 `self.head=self.get`，再保存 `request/args/kwargs`。覆盖 setup 忘记 `super()` 会缺 request，as_view 会主动抛 `AttributeError`。

`View.dispatch()` 以 `request.method.lower()` 在 `http_method_names` 中找 handler，不存在则 `http_method_not_allowed()` 返回 405 和 Allow。它不是按 URL 名或类名分发。

## 2. Mixin 与 MRO：super() 是链，不是“直接父类”

CBV 的组合依赖 Python C3 MRO。类声明左边的 mixin 先获得扩展机会，再通过 `super()` 把调用交给链上的下一个类。

以项目更新示例的简化为：

```python
class TaskUpdateView(LoginRequiredMixin, UpdateView):
    ...
```

其关键顺序为：

```text
TaskUpdateView
  → LoginRequiredMixin → AccessMixin
  → UpdateView → SingleObjectTemplateResponseMixin → TemplateResponseMixin
  → BaseUpdateView → ModelFormMixin → FormMixin
  → SingleObjectMixin → ContextMixin
  → ProcessFormView → View → object
```

完整精确顺序请以 `TaskUpdateView.__mro__` 为准，重点不是背列表，而是：

- `LoginRequiredMixin.dispatch()` 先检查用户，再 `super().dispatch()` 到 View；
- `BaseUpdateView.get/post()` 先设 `self.object=self.get_object()`，再进入 ProcessFormView；
- `ModelFormMixin.get_form_kwargs()` 在 FormMixin 的 data/files 基础上补 instance；
- `ModelFormMixin.form_valid()` 先 `self.object=form.save()`，再进入 FormMixin 的 redirect；
- `get_context_data()` 沿链逐层补 form/object/view/extra_context。

`LoginRequiredMixin` 必须放在最左侧。放到 `UpdateView` 右边时，MRO 先解析到 `View.dispatch`，而 `View.dispatch()` 不调用 `super()`，`LoginRequiredMixin.dispatch()` 完全不会执行——不是“检查不在外层”，而是登录检查根本没有发生；覆盖方法不调 `super()` 同样会跳过对象、instance 或消息链。MRO 是调用拓扑，不是装饰性的类名列表。

## 3. ContextMixin 与 TemplateResponseMixin

`ContextMixin.get_context_data(**kwargs)` 默认只补 `view=self` 和 `extra_context`。它不自动放 form/task，后面的 mixin 才补。

`FormMixin.get_context_data()` 若调用方没有传 form，则 `get_form()`；`SingleObjectMixin.get_context_data()` 在 `self.object` 真值时补 `object` 和模型小写名 `task`。更新模板可继续用 `task`，创建时 `self.object=None`，模板中的 `{% if task %}` 走新建分支。

`TemplateResponseMixin` 保存 `template_name/response_class=TemplateResponse/template_engine/content_type`。`render_to_response()` 调 `get_template_names()` 并返回惰性 TemplateResponse；模板文件直到第 16 讲所述 handler 阶段才渲染。

`SingleObjectTemplateResponseMixin` 在显式 template_name 为空时可推导 `<app_label>/<model_name><suffix>.html`。Create/Update 的 suffix 是 `_form`，所以本例恰好能推导 `tasks/task_form.html`；显式写出更清晰，也防止重构模型/应用时悄悄改路径。

`form_invalid()` 返回 `render_to_response(get_context_data(form=form))`，HTTP 状态默认 200。这与项目函数视图相同，不应擅自断言无效表单是 400/422。

## 4. FormMixin：GET/POST 数据绑定集中化

`FormMixin.get_form()` 用 `get_form_class()` 和 `get_form_kwargs()` 创建表单。

- `get_form_class()` 默认返回 `form_class`；项目应显式 `TaskForm`，避免重复声明 fields。
- `get_initial()` 返回 `initial.copy()`，避免直接改共享类字典。
- `get_form_kwargs()` 始终给 initial/prefix；请求方法为 POST/PUT 时补 `data=request.POST, files=request.FILES`。
- `form_valid()` 普通版本只重定向 `get_success_url()`；`form_invalid()` 重渲染。
- 没配置成功 URL 时 `ImproperlyConfigured`，不能在运行时才返回 `None` 给 redirect。

这和函数视图的 `if POST: TaskForm(request.POST) else: TaskForm()` 是同一状态机的通用化，但 CBV 的 GET 并不是在 `get()` 里直接 new form，而是经 `get_context_data()` 惰性调用 `get_form()`。

## 5. ModelFormMixin：对象、instance 与保存

`ModelFormMixin` 同时继承 `FormMixin` 与 `SingleObjectMixin`：

- 同时设置 `fields` 和 `form_class` 会 `ImproperlyConfigured`；项目用 form_class，不再设 fields。
- 无 form_class 时可由 model/object/queryset 推模型，再 `modelform_factory()`，但 `fields` 必填。
- `get_form_kwargs()` 只要实例有 `self.object` 属性就传 `instance=self.object`；CreateView 虽把 object 设 None，TaskForm 收到 `instance=None` 会新建 Task。
- `form_valid()` 默认直接 `form.save()` 并保存到 `self.object`，再重定向。
- `get_success_url()` 优先 `success_url.format(**self.object.__dict__)`，否则尝试模型 `get_absolute_url()`。当前 Task 没有该方法，必须提供 success_url 或覆盖。

**默认 CreateView 不会替你补 `owner=request.user`。** 若使用原函数视图的 `commit=False` 语义，必须覆盖 `form_valid()`，先 `form.save(commit=False)`，补 owner，保存，再设置 self.object 并构造跳转，不能先调用 `ModelFormMixin.form_valid(form)` 让默认保存提前发生。

## 6. ProcessFormView、CreateView、UpdateView 的 GET/POST

`ProcessFormView.get()`：`render_to_response(get_context_data())`。

`ProcessFormView.post()`：

```text
form = get_form()
  → form.is_valid()
      → True：form_valid(form)
      → False：form_invalid(form)
```

`put()` 复用 post；HTML form 常见仍只 GET/POST，CSRF 与权限检查在更外层或对象流程中。

`BaseCreateView.get/post()` 都先 `self.object=None`，再走上述流程；`BaseUpdateView.get/post()` 都先 `self.object=self.get_object()`。所以更新 POST 在验证表单之前就已按对象范围查询，符合“不可见对象即使表单有效也不能更新”。

`SingleObjectMixin.get_object()` 默认从 `get_queryset()` 开始，按 URL kwargs 中的 `pk` 或 `slug` 过滤，`.get()` 不存在转 `Http404`。项目 URL 参数叫 `task_id`，因此示例设置 `pk_url_kwarg="task_id"`；仅设置 model 而不改它会导致缺 pk/slug 的 `AttributeError`。

`get_queryset()` 若设置 `queryset` 则 `.all()`，若只有 model 则 `_default_manager.all()`。更新示例覆盖它并 filter owner，使默认 get_object 继续负责 task_id/404，不重复手写对象获取。

## 7. 一个 Task CBV 等价示例（不接入业务）

下面代码仅用于课程中的临时测试模块或调试控制台定义，**不要粘贴覆盖现有 tasks/views.py**。它对应本讲逻辑，仍需按后述测试点验证。

```python
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponseRedirect
from django.urls import reverse, reverse_lazy
from django.views.generic.edit import CreateView, UpdateView

from tasks.forms import TaskForm
from tasks.models import Task


class TaskCreateView(LoginRequiredMixin, CreateView):
    model = Task
    form_class = TaskForm
    template_name = "tasks/task_form.html"
    success_url = reverse_lazy("task_list")

    def form_valid(self, form):
        # 不调 ModelFormMixin.form_valid()，否则会先 form.save()。
        self.object = form.save(commit=False)
        self.object.owner = self.request.user
        self.object.save()
        messages.success(self.request, "任务创建成功。")
        return HttpResponseRedirect(self.get_success_url())


class TaskUpdateView(LoginRequiredMixin, UpdateView):
    model = Task
    form_class = TaskForm
    template_name = "tasks/task_form.html"
    pk_url_kwarg = "task_id"

    def get_queryset(self):
        return Task.objects.filter(owner=self.request.user)

    def form_valid(self, form):
        # 此处采用默认保存语义，再发消息并显式跳详情。
        self.object = form.save()
        messages.success(self.request, "任务更新成功。")
        return HttpResponseRedirect(
            reverse("task_detail", kwargs={"task_id": self.object.pk})
        )
```

创建示例没有 m2m；若 TaskForm 将来有 m2m，实例 save 后须 `form.save_m2m()`。创建成功 URL 用 `reverse_lazy`，因为类定义/导入阶段 URLconf 可能尚未完全加载；更新详情依赖当前 object 主键，在请求期 reverse。

原函数视图与示例的业务效果目标相同，但响应类型、context 的额外 `view/object` 键、head/put/options 处理等通用 CBV 行为可能不同。“等价”指核心 GET/POST 与授权/保存结果，不是所有字节级内部轨迹相同。

### 可选 SuccessMessageMixin

`django.contrib.messages.views.SuccessMessageMixin.form_valid()` 先 `response=super().form_valid(form)`，再从 `form.cleaned_data` 格式化 success_message 并 `messages.success()`。

若使用它，应放在 CreateView/UpdateView 左侧，并避免手写 `messages.success()` 重复发送：

```python
class ExampleUpdateView(SuccessMessageMixin, LoginRequiredMixin, UpdateView):
    success_message = "任务更新成功。"
```

但对本例创建流程要注意调用顺序：SuccessMessageMixin 先让下一层 form_valid 完成保存与 redirect，再发消息。选择“统一 mixin”还是“显式 form_valid”应以 MRO 可解释为准，不为少两行牺牲 owner 保存语义。`SuccessMessageMixin` 不要求所有项目都用，本讲仅作可选扩展。

## 8. classonlymethod、每请求状态与线程安全

- `as_view()` 是类级工厂；不要在某请求 `self.as_view()`。
- 闭包里的 `initkwargs` 跨请求复用，只放配置，不放 request/user/form。
- `self.request/self.object/self.kwargs` 是每请求实例状态，可在 hooks 间共享。
- 可变类属性如 `initial={}`、`extra_context` 要防原地修改；FormMixin 对 initial 用 copy 是提示，不代表所有自定义类字典自动安全。
- 一个实例不能被当作全局单例缓存；直接 `TaskCreateView()(request)` 绕过 as_view/setup/dispatch，不是正常入口。
- `view.__name__` 有意保留通用 `view`，需要类名看 `view.view_class`，不要靠函数名判断。

## 异常与边界速查

- `as_view(get=...)` 或传入类没有的属性：导入期 TypeError，有利于早失败。
- setup 未 super：缺 request；dispatch/get 未 super：可能跳过登录/对象/form 流程。
- 更新 URL 用 task_id 却保留 pk_url_kwarg="pk"：对象查询配置异常。
- 只写 model+form_class 未写 success_url/get_absolute_url：成功保存后才暴露跳转配置错误。
- fields 与 form_class 同时设置：ModelFormMixin 明确拒绝。
- 覆盖 create form_valid 并先 `super().form_valid(form)`：默认已保存无 owner 对象，再补就太晚。
- 直接访问 `self.object` 的时机过早：BaseCreate/Update 的 get/post 尚未初始化。
- 仅 LoginRequiredMixin 不限制 owner：默认 UpdateView 仍可取得他人对象，必须过滤 queryset。

## VS Code：断点、调用栈与变量操作

在临时测试模块定义示例类，或在 VS Code 调试控制台只创建 `callback=TaskUpdateView.as_view()`，不要改 URLconf。

| 顺序 | 位置 | 观察重点与操作 |
| --- | --- | --- |
| 1 | `View.as_view()` 返回前 | `view.view_class/view_initkwargs`；类而非实例调用 |
| 2 | 闭包 `view()` 的 `cls(**initkwargs)` | 两次请求的 `id(self)` 不同 |
| 3 | `View.setup()` | request、args、`kwargs={"task_id":...}`、head |
| 4 | `LoginRequiredMixin.dispatch()` | 匿名时 `handle_no_permission`；认证后 Step Into super |
| 5 | `View.dispatch()` | `handler` 实际 bound method、405 分支 |
| 6 | `BaseUpdateView.post()` | `self.object`、get_queryset 的 owner SQL、pk_url_kwarg |
| 7 | `FormMixin.get_form_kwargs()` 与 ModelFormMixin 覆写 | data/files、instance 随 MRO 增加 |
| 8 | `ProcessFormView.post()` | 有效/无效分支，同一 form 进入 form_invalid |
| 9 | `TaskCreateView.form_valid()` | commit=False、owner 赋值、save、消息、redirect |
| 10 | `TemplateResponseMixin.render_to_response()` | response 类型与 `_is_rendered=False` |

关键更新调用栈：`view → LoginRequiredMixin.dispatch → View.dispatch → BaseUpdateView.post → ProcessFormView.post → ModelFormMixin.get_form_kwargs → TaskForm.full_clean`。控制台最有价值的是 `type(self).__mro__`、`super()` 当前位置、`self.__dict__.keys()`、`form.instance is self.object`。

## 可重复实验

### 作者已完成的验证（无写库）

- 已阅读本机 `generic/base.py/edit.py/detail.py`、`utils/decorators.py`、`auth/mixins.py`、`messages/views.py`，并关联第 13/16 讲的表单和 TemplateResponse 实现。
- 示例未写入业务模块、未注册 URL、未运行保存操作，开发数据库未触碰。只读动态类定义已确认 `as_view().view_class`、实例调用 as_view 的异常，以及 Create/Update 的真实 MRO；后者中 `TemplateResponseMixin` 位于 `BaseUpdateView` 之前。

### 学习者在隔离测试模块验证

使用 Django `TestCase`（测试数据库）和 `RequestFactory`/测试 Client。RequestFactory 要自行设置 `request.user`；需要 messages 时还必须按文档挂 session/message 存储，直接调用 `form_valid()` 而不搭中间件环境不是完整请求测试。优先用临时 URLconf + `@override_settings(ROOT_URLCONF=...)` 做完整集成测试。

最少测试点：

1. `callback=TaskCreateView.as_view()`，`callback.view_class is TaskCreateView`；用两个独立请求证明 self 不同。
2. 匿名 GET create/update：示例 LoginRequiredMixin 对匿名跳登录，next 正确。
3. GET create：200，form 未绑定、无 object 真值；GET update：form.instance 为本人 task，context 有 task/form。
4. POST 无效：200、不新增/不改库、原 form errors 可见。
5. POST create 有效：302 task_list、owner 为 request.user、伪造 owner 无效、一条成功消息。
6. 他人 task_id 的 GET/POST update：404，数据库不变；带 change_task 全局权限也不能绕过 owner queryset。
7. POST update 有效：302 正确详情页，字段已改，一条更新消息；CSRF 用 enforced Client 另测，失败不写库。
8. 不支持的方法返回 405；TemplateResponse 在直接调用视图函数时可能未渲染，经完整 handler 后已渲染。
9. 比较原函数视图与 CBV 的核心状态码、Location、数据库、消息，不把额外 context 键或响应类不同误判为业务回归。

### 不污染开发库的 MRO 只读实验

```python
# 在临时测试模块定义类后运行；不在此处修改 tasks/views.py。
assert TaskCreateView.__mro__.index(LoginRequiredMixin) < \
       TaskCreateView.__mro__.index(CreateView)
callback = TaskUpdateView.as_view()
assert callback.view_class is TaskUpdateView
assert callback.view_initkwargs == {}
print([cls.__name__ for cls in TaskUpdateView.__mro__])
```

## 常见误区

1. “CBV 请求入口是类实例本身”——URL 接的是 as_view 闭包。
2. “self 是共享 controller”——每请求新建，状态只在本次请求流动。
3. “super() 永远调固定父类”——实际沿动态 MRO。
4. “CreateView 自动知道 request.user 是 owner”——业务字段必须显式补。
5. “LoginRequiredMixin 顺带做对象权限”——只检查登录。
6. “把函数体塞进 get/post 就是通用视图”——可能绕过对象、表单、context 的协作点。
7. “SuccessMessageMixin 放哪都一样”——其 super 调用时机决定保存和消息顺序。

## 熟练使用清单

- [ ] 能画出 as_view 配置期与请求期两条时间线。
- [ ] 会查看 `__mro__`，并在覆盖方法中保留必要的 super 链。
- [ ] 能选择 `get_queryset/get_form_kwargs/form_valid/get_success_url` 的正确扩展点。
- [ ] 会处理非 pk URL 参数、非默认模板名和动态成功 URL。
- [ ] 能在 CreateView 保留 commit=False+owner，且不漏 m2m。
- [ ] 会用测试数据库验证匿名、无效、本人、他人、CSRF、消息和 405。

## 自测与独立任务

1. 为什么 `as_view()` 用 classonlymethod，闭包又为何需要 view_class？
2. CreateView 与 UpdateView 的 `self.object` 在 GET/POST 开始时分别是什么？
3. `ModelFormMixin.get_form_kwargs()` 为什么对 Create/Update 都有意义？
4. 为什么本例创建不能直接 `return super().form_valid(form)` 后再补 owner？
5. 独立任务：只在临时测试模块把更新示例改为 `SuccessMessageMixin`，画出 form_valid 调用顺序，断言消息只出现一次且 owner 规则不变。

## 待验证与下一讲

- [ ] 在隔离测试中运行示例，确认 RequestFactory 的 messages/session 配置与完整 Client 的行为差异。
- [ ] 对照原函数视图记录响应类型、额外 context 与 PUT/HEAD 行为，决定团队是否需要这些通用能力。
- [ ] 当前示例未成为项目实现；若未来重构，应逐端点做回归而非一次性替换所有视图。
- [ ] 尚未进行运行时 HTTP/测试数据库验证，源码结论已静态核对，动态断言明确留给学习者。

下一讲进入[第 18 讲：分页、一次性消息与 Admin 的协作结构](18-pagination-messages-admin.md)。重点观察消息怎样经 Session/Cookie 跨请求，以及 Admin 如何复用 ModelForm、权限与 CBV；建议同时用本讲的临时 CBV 对照完整测试 Client 与 RequestFactory 的请求生命周期。
