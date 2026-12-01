# 第 13 讲：Form 与 ModelForm——从声明字段到可保存对象

## 目标与边界

本讲回答：`TaskForm(request.POST)` 为什么只是“绑定数据”，`is_valid()` 如何完成字段清洗、业务钩子和模型校验，`save(commit=False)` 又怎样把控制权交回视图。

读者应能区分**输入数据、表单字段、清洗结果、模型实例、数据库写入**五种状态，并知道 `owner` 为什么必须由服务端赋值。范围是 Django 5.2.19 的同步表单主线；formset、文件上传细节和异步视图不在本讲展开。

本机源码根以当前解释器的 `django.__file__` 为准。以下行号是该版本的定位辅助，阅读以模块路径和符号为准。本讲实际核对了 `django/forms/forms.py`、`models.py`、`fields.py`、`django/core/exceptions.py` 及项目入口。

## 架构位置：客户端输入与领域对象之间的状态机

```text
HTTP QueryDict（字符串/多值输入）
  → Bound Form：保存原始 data/files，逐实例复制字段
  → cleaned_data：类型转换、校验、clean_<field>() 的结果
  → ModelForm.instance：construct_instance() 写入后的内存对象
  → Model.full_clean()/validate_unique()：模型层校验
  → save(commit=False)：仅返回实例，不写数据库
  → 视图补 owner → instance.save()：持久化
```

这类似游戏服务器协议层的“解码 → 语义校验 → 构造命令 → 授权补齐 → 提交”，不要把“表单有效”误当成“已经入库”或“操作已授权”。

## 项目入口与完整调用链

`tasks/views.py` 中：

- GET：`TaskForm()`，无 `data/files`，只负责渲染。
- POST 创建：`TaskForm(request.POST)` → `is_valid()` → `save(commit=False)` → 补 `task.owner` → `task.save()`。
- POST 更新：先有带 `owner=request.user` 条件的对象查询，再 `TaskForm(request.POST, instance=task)`；成功后 `form.save()`。
- 无效 POST 与 GET 最后都进入 `render(..., {"form": form})`，但绑定表单会保留输入和错误。

`tasks/forms.py` 的 `Meta.fields = ["title", "project", "is_done"]` 是输入白名单，`clean_title()` 是逐字段业务钩子。`tasks/models.py` 的 `owner` 不在其中。

```text
task_create()
  → TaskForm.__init__()                       # 类已在此前导入时创建
  → form.is_valid()
      → BaseForm.errors                       # _errors 为 None 才 full_clean()
      → full_clean()
          → _clean_fields()
          → _clean_form()
          → BaseModelForm._post_clean()
  → BaseModelForm.save(commit=False)
  → task.owner = request.user
  → task.save()
  → redirect("task_list")
```

## 1. 两个元类：导入时制造字段定义，而非处理请求

### DeclarativeFieldsMetaclass

`django.forms.forms.DeclarativeFieldsMetaclass.__new__()`（约 21～49 行）先做三件事：

1. 从当前类 `attrs` 中取出所有 `Field` 实例，暂存为 `declared_fields`，所以字段不是普通的实例属性描述符。
2. 创建类后按 `reversed(new_class.__mro__)` 合并父类声明，子类同名字段后覆盖。
3. 基类把某个字段设为 `None` 可遮蔽继承字段；最后把合并结果同时赋给 `base_fields` 和 `declared_fields`。

它是“声明式语法 → 字段注册表”的编译步骤，发生在**类定义/模块导入时**，不是每次 POST 都扫描类体。

### ModelFormMetaclass 与 fields_for_model

`django.forms.models.ModelFormMetaclass` 继承上述元类。对非抽象基类，它把内部 `Meta` 规范化为 `ModelFormOptions`，然后调用 `fields_for_model()`（约 140～255 行）：

- 遍历模型 concrete/private/many-to-many 字段；不可编辑字段默认跳过。
- 用 `Meta.fields` 包含、`Meta.exclude` 排除，再调用模型字段的 `formfield(**kwargs)`。
- `widgets/labels/help_texts/error_messages/field_classes` 只控制表单映射，不改变模型。
- 显式声明的表单字段优先；最后重排为 `Meta.fields` 的顺序，并检查未知字段。

本项目的 `TaskForm.base_fields` 因而只含 `title/project/is_done`。`owner` 不会因为 POST 多带一个键就进入 `cleaned_data`，更不会被 `construct_instance()` 复制。

元类把结果放在 `new_class.base_fields`。`BaseForm.__init__()` 又执行 `copy.deepcopy(self.base_fields)` 得到 `self.fields`：**类级定义共享，实例级字段独立**。需要按请求删字段、改 queryset 时改 `self.fields`，不要改 `base_fields`。

## 2. 构造与 errors：绑定不等于校验

`BaseForm.__init__()`（约 73～134 行）的关键状态：

| 状态 | 含义 |
| --- | --- |
| `is_bound = data is not None or files is not None` | 是否绑定输入；空 `QueryDict` 也可绑定 |
| `data/files` | 原始输入，未绑定则换成空 `MultiValueDict` |
| `initial` | 显示初值，不是待信任的提交数据 |
| `_errors = None` | 尚未计算错误；空 `ErrorDict` 则已计算且无错 |
| `fields` | 当前实例的深拷贝字段表 |

`BaseModelForm.__init__()` 在此之前准备 `self.instance`：无实例则 `opts.model()`，有实例则复用并用 `model_to_dict()` 形成初值。更新表单因此会修改传入的同一个对象，但修改主要发生在 `_post_clean()`，不是构造时。

`errors` 属性仅在 `_errors is None` 时调用 `full_clean()`；`is_valid()` 返回 `self.is_bound and not self.errors`。所以：

- 未绑定 GET 表单即使调用 `is_valid()` 也是 `False`，不应当据此处理业务。
- 同一实例重复 `is_valid()/errors` 默认不重复清洗；这是结果缓存，不是每次重新验算。
- 若代码在首次访问错误后直接修改 `data`，不会自动失效缓存；应重建表单。`full_clean()` 会重置状态，但不应被当作常规“改数据再验证”手段。

## 3. full_clean：固定顺序与短路径

`BaseForm.full_clean()`（约 324～339 行）先创建新的 `ErrorDict`。未绑定则立即返回；绑定则创建空 `cleaned_data`。`empty_permitted` 且没有变化时还会短路，主要服务于 formset 的空附加表单。

正常顺序不可颠倒：`_clean_fields()` → `_clean_form()` → `_post_clean()`。

### _clean_fields 与 clean_<field>

`Field._clean_bound_field(bf)` 取 `bf.data`（禁用字段取初值），进入 `Field.clean()`：`to_python()` → `validate()` → `run_validators()`。普通 `Field` 如此；`FileField` 覆写了 `_clean_bound_field()`，把 `bf.initial` 一并传给 `clean(data, initial)`（`forms/fields.py:707-709`）。输出已是 Python 类型，例如布尔值和 `Project` 对象，而非原始字符串。

同字段的 `Field.clean()` 成功后才尝试 `clean_<name>`：钩子读取 `self.cleaned_data[name]`，其**返回值重新写回**该键。`TaskForm.clean_title()` 中 `<3` 时抛出 `ValidationError`，否则返回标题。若 `Field.clean()` 已失败，异常跳到 `add_error()`，该字段的自定义钩子不会执行；`add_error()` 还会移除相应 `cleaned_data` 项，但循环继续处理其它字段。若手动调用钩子，或在复杂子类流程中重排清洗，仍应使用 `.get()` 处理缺失；当前项目的直接索引只覆盖正常框架调用路径，独立任务可观察这个边界。

### _clean_form 与 ValidationError

`_clean_form()` 调用全表 `clean()`，异常归入 `NON_FIELD_ERRORS == "__all__"`；若返回非 `None`，整个返回值替换 `cleaned_data`。覆盖时应返回 `super().clean()` 或 `self.cleaned_data`，不要意外返回 `None` 后依赖子类额外放入的键。

`django.core.exceptions.ValidationError` 可把字符串规范化为带 `message/code/params` 的列表，也可接收字段到错误列表的字典。`BaseForm.add_error(field, error)` 将错误归一化到 `ErrorDict`；字典错误必须传 `field=None`，未知字段名会触发 `ValueError`。`clean_title` 的错误属于 `title`，全表 `clean()` 抛出的错误通常属于 `__all__`。

## 4. _post_clean：模型对象与模型校验何时介入

普通 `BaseForm._post_clean()` 是空钩子；`BaseModelForm._post_clean()`（约 474～504 行）才承担：

1. `_get_validation_exclusions()`：排除不在表单、已被 Meta 排除或已有表单错误的模型字段，避免重复报错。`owner` 因而在创建表单模型校验时不被强制要求，之后由视图补齐。
2. `construct_instance()`：仅把允许且存在于 `cleaned_data` 的字段用模型字段的 `save_form_data()` 写入 `self.instance`，**不执行 SQL**。
3. `instance.full_clean(exclude=exclude, validate_unique=False)`：内部依次执行 `clean_fields → clean → validate_constraints`；唯一性校验被显式跳过，但**约束校验仍会执行**。
4. `_validate_unique` 初始为 **False**，`BaseModelForm.clean()` 把它置为 True 后才会执行 `validate_unique()`；子类覆盖 `clean()` 必须调用 `super().clean()`，否则唯一性校验会被静默跳过。

即使 `is_valid()` 返回 `False`，`instance` 也可能已被部分清洗值修改。因此不要在校验失败后保存该实例，也不要把“传入 instance 尚未 save”理解为“原对象完全未变”。字段清洗失败时 `_clean_fields()` 不中断其它字段；但模型校验遇到错误转为表单错误，而不是直接把异常抛给视图。

## 5. save(commit=False) 与 Task owner 安全边界

`BaseModelForm.save()`（约 538～560 行）先检查 `self.errors`，有错就抛 `ValueError`。因此惯用顺序是先 `is_valid()`，不要指望 `save()` 返回带错表单。

- `commit=True`：`instance.save()` → `_save_m2m()` → 返回实例。
- `commit=False`：不调用实例 `save()`，也不保存 m2m；把 `save_m2m` 挂到表单上，返回实例。

创建视图的边界准确是：表单白名单拒绝批量赋值 `owner`；`commit=False` 留出服务端补权限上下文的机会；随后 `task.owner=request.user` 才是归属来源。最后直接 `task.save()`，当前 `Task` 没有 m2m 字段，故无需 `form.save_m2m()`；若以后添加 m2m，保存实例后必须处理它。

**白名单只是防批量赋值的边界，不是完整授权。** 当前 `project` 可由用户提交任意存在的项目 ID，`TaskForm` 没有限制可选项目；`task_detail` 与 `task_update` 的可见范围也不相同。若需求是“只能选自己的项目”，仍需在表单或视图中限制 queryset/校验。更新视图中的 `get_object_or_404(..., owner=request.user)` 是另一道对象级边界，第 15 讲展开。

## 6. GET/POST 分支为何这样组织

| 分支 | form 状态 | 成功路径 | 失败路径 |
| --- | --- | --- | --- |
| GET | 未绑定，初值来自 instance/initial | 直接渲染空表单或编辑值 | 不运行业务清洗 |
| POST 有效 | 已绑定，错误为空 | 保存并重定向，防刷新重复提交 | — |
| POST 无效 | 已绑定，含 `_errors/cleaned_data` | 不保存 | 原路 render，显示错误与输入 |

不要把 POST 数据塞进 `initial=` 代替 `data=`；那仍是未绑定表单。不要让无效 POST 重定向而丢掉同一个 form，除非另行设计错误和输入的暂存。

## 异常与边界速查

- `Meta.fields` 写成普通字符串、模型字段名不存在：类创建时分别可能抛 `TypeError`、`FieldError`，不是等 POST 才暴露。
- `Meta.model` 存在但 `fields/exclude` 都未设：`ImproperlyConfigured`；避免无意暴露未来新增字段。
- `clean_<field>()` 不返回值：该字段会变成 `None`。
- 清洗失败仍继续访问 `cleaned_data[field]`：可能 `KeyError`。
- 无效表单直接 `save()`：`ValueError`。
- `commit=False` 后忘记实例 `save()`：只有内存对象；有 m2m 时还可能漏关系。
- 把 HTML `required` 当校验：服务器字段清洗才是边界，浏览器可绕过。

## VS Code：断点、调用栈与变量操作

在 VS Code 打开上述本机源码文件，以项目解释器启动 `runserver --noreload`。不要修改 Django 源码；只下断点。

| 顺序 | 位置 | 观察/操作 |
| --- | --- | --- |
| 1 | `ModelFormMetaclass.__new__()` 的 `fields_for_model()` 后 | 重启进程观察导入期；`new_class.base_fields` |
| 2 | `BaseForm.__init__()` 深拷贝后 | `self.is_bound is False/True`；`self.fields is self.base_fields` 应为 False |
| 3 | `BaseForm._clean_fields()` 调用钩子前后 | `name`、`bf.data`、`self.cleaned_data.copy()` |
| 4 | `TaskForm.clean_title()` | 两字符标题时 `Step Into` ValidationError → `add_error()` |
| 5 | `BaseModelForm._post_clean()` | `exclude`、`self.instance.owner_id`、清洗前后的字段值 |
| 6 | `BaseModelForm.save()` | `commit=False` 时 `self.instance.pk`；返回后 `task.owner_id` |

典型调用栈应包含 `task_create → is_valid → errors → full_clean → _clean_fields → clean_title`。调试控制台只观察，不执行保存：`form.errors.as_data()`、`form.cleaned_data`、`form.instance._state.adding`。密码和敏感输入不要复制到日志。

## 可重复实验

### 作者已完成的验证（无写库）

- 本机 `django/__init__.py` 为 `VERSION=(5, 2, 19, "final", 0)`，解释器实测为 Python 3.12.16。
- 已逐段阅读上述真实实现并核对项目字段和分支；只读运行确认 `TaskForm` 字段白名单、短标题错误、未绑定表单无效和字段深拷贝，并确认缺少必填 `title` 时 `clean_title()` 调用次数为 0；未改源码、业务文件或数据库。

### 学习者在隔离环境运行

使用 `python manage.py shell`，下列片段只构造内存表单，**不调用 save**：

```python
from tasks.forms import TaskForm

f = TaskForm(data={"title": "ab", "project": "", "is_done": ""})
assert f.is_bound and f._errors is None
assert f.is_valid() is False
assert "title" in f.errors
assert f._errors is not None
first = f._errors
assert f.is_valid() is False and f._errors is first

g = TaskForm()
assert g.is_valid() is False
assert set(g.base_fields) == {"title", "project", "is_done"}
assert g.fields is not g.base_fields
assert "owner" not in g.fields
```

需要验证保存、owner 和唯一性查询时，写成 `TestCase` 测试，让 Django 使用测试数据库并回滚；不要对开发库跑手工创建/删除脚本。可比较：合法 POST 创建后 owner 为当前用户；POST 伪造 `owner=<别人id>` 不生效；无效标题无新增；GET 无新增；更新他人任务返回 404。

## 常见误区

1. “ModelForm 会自动校验/保存所有模型字段”——实际只按表单映射和排除规则处理。
2. “commit=False 表示不校验”——校验早在 `is_valid()` 完成，它只延迟持久化。
3. “instance 校验失败时完全没变”——`construct_instance()` 已可能写入它。
4. “owner 不在 fields 中便解决所有归属问题”——对象查询和其它外键仍需授权。
5. “表单校验等于数据库约束”——最终写入仍需要模型/数据库不变量及并发控制。
6. “errors 是普通方法、每读一次重算”——它是带 `_errors` 缓存的属性。

## 熟练使用清单

- [ ] 能说出类定义期、实例构造期、清洗期、保存期各自输出。
- [ ] 会查看 `base_fields/fields/is_bound/_errors/cleaned_data/instance`。
- [ ] 会用 `clean_<field>()` 和 `clean()`，并正确返回数据、归类错误。
- [ ] 能为按用户限制的选择字段设置 `self.fields["project"].queryset`。
- [ ] 会在 `commit=False` 场景补服务端字段、保存实例及必要时的 m2m。
- [ ] 能用测试数据库覆盖合法、非法、伪造字段和他人对象。

## 自测与独立任务

1. 为什么 `TaskForm()` 的 `is_valid()` 不能用来表示“空表单有效”？
2. `clean_title()` 与 `Task.clean()` 谁先运行，输入分别是什么？
3. 为什么 `_post_clean()` 要计算排除字段？
4. 用调试器证明 `base_fields` 不会因某个请求修改 `self.fields` 而全局改变。
5. 独立任务：只写测试，设计一个“标题错误但 project 合法”的 POST，观察 `cleaned_data`、`_errors` 和 `instance`，解释三者为何不一致。

## 待验证与下一讲

- [ ] 用缺失 `title` 的 POST 在 `_clean_fields()` 和 `clean_title()` 设断点，确认 `Field.clean()` 失败时不会进入 `clean_title()`；因此正常框架路径不会在这里产生 `KeyError`。再手动以缺失键调用钩子的实验副本，观察条件。
- [ ] 在测试库验证当前 `project` 是否能跨用户选择，并由产品需求决定是否收紧。
- [ ] 记录 `full_clean()` 的模型校验 SQL 与 `save()` 的写入 SQL，勿在调试控制台误触发保存。

下一讲：[第 14 讲：Sessions 与 Authentication——登录状态怎样跨越请求](14-sessions-authentication.md)。沿注册请求进入密码哈希、`authenticate()`、`login()` 和 Session，解释为什么注册后下一次请求已经认识这个用户。
