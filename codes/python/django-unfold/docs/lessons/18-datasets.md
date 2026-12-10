# 第 18 讲：Datasets——changeform 内嵌的可筛选列表

> 前置知识：`ChangeList`、`ModelAdmin` 实例化、Django admin 的 `IGNORED_PARAMS`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`datasets.py` 98 行 + `views.DatasetChangeList` + `mixins/dataset_model_admin.py`；【机制精读】`IGNORED_PARAMS` 的 monkeypatch。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. Dataset 与 Section 有什么区别？什么时候用哪个？
2. `BaseDataset` 为什么要自己 new 一个 `ModelAdmin` 实例？
3. `DatasetChangeList` 改了 `ChangeList` 的哪些地方？
4. 为什么 Dataset 的搜索参数是 `{model}-q` 而不是 `q`？
5. `IGNORED_PARAMS` 的 monkeypatch 有什么副作用？
6. Dataset 的批量操作怎么走？

**不在本讲**：Sections（第 17 讲）、inline（第 15 讲）。

## 2. Dataset vs Section

| | Section（第 17 讲） | Dataset（本讲） |
|---|---|---|
| 位置 | changelist **行内**展开 | changeform **下方** |
| 触发 | 点行的展开箭头 | 直接显示 / 点页签 |
| 内容 | 你 `render()` 返回的任意 HTML | 一张完整的 admin 表格 |
| 搜索 | 无（除非你自己做） | ✅ 有搜索框 |
| 分页 | 无 | ✅ 有 |
| 批量操作 | 无 | ✅ 有（勾选 + action） |
| 筛选项 | 无 | ❌ 不支持（`get_filters` 直接返回空） |

一句话：**Section 是"只读摘要"，Dataset 是"嵌入的第二个 changelist"**。

## 3. 最小可用配置

```python
# workshop/datasets.py
class ProjectTaskAdmin(ModelAdmin):
    list_display = ("title", "owner", "priority", "is_done", "due_date")
    search_fields = ("title", "owner__username")
    list_per_page = 5
    list_filter = ()          # ← 不生效，见下


class ProjectTaskDataset(BaseDataset):
    model = Task
    model_admin = ProjectTaskAdmin
    title = "全部任务（数据集合）"
    tab = False


# workshop/admin_layout.py
class ProjectAdmin(ModelAdmin):
    change_form_datasets = (ProjectTaskDataset,)
```

**两个必填项 + 一个建议项**：

| 属性 | 含义 |
|---|---|
| `model` | Dataset 显示哪个模型的数据 |
| `model_admin` | 用哪个 ModelAdmin 的配置（`list_display` / `search_fields` 等） |
| `title` | 区块标题；不写时模板回退到模型的 verbose name |

可选：`tab`（是否进 changeform 页签条）、`permission` 等。

## 4. `BaseDataset` 的 98 行

```python
# unfold/datasets.py
class BaseDataset:
    tab = False
    title = None

    model = Model
    model_admin = ModelAdmin

    def __init__(self, request, extra_context=None):
        self.request = request
        self.extra_context = extra_context

        self.model_admin_instance = self.model_admin(model=self.model, admin_site=admin.site)
        self.model_admin_instance.extra_context = self.extra_context

    @property
    def contents(self) -> str:
        if self.model_admin_instance.get_actions(self.request):
            action_form = self.model_admin_instance.action_form(auto_id=None)
            action_form.fields["action"].choices = \
                self.model_admin_instance.get_action_choices(self.request)
        else:
            action_form = None

        return render_to_string(
            "unfold/helpers/dataset.html",
            request=self.request,
            context={
                "dataset": self,
                "id": self.id,
                "cl": self.cl,
                "tab": self.tab,
                "opts": self.model._meta,
                "action_form": action_form,
                "actions_selection_counter": True,
            },
        )

    @property
    def cl(self) -> DatasetChangeList:
        list_display = self.model_admin_instance.get_list_display(self.request)
        list_display_links = self.model_admin_instance.get_list_display_links(self.request, list_display)
        list_per_page = self.model_admin_instance.list_per_page
        search_fields = self.model_admin_instance.get_search_fields(self.request)

        if self.model_admin_instance.get_actions(self.request):
            list_display = ["action_checkbox", *list_display]

        cl = DatasetChangeList(
            request=self.request,
            model=self.model,
            model_admin=self.model_admin_instance,
            list_display=list_display,
            list_display_links=list_display_links,
            list_filter=[],                  # ← 硬编码：不支持过滤器
            date_hierarchy=[],
            search_fields=search_fields,
            list_select_related=[],
            list_per_page=list_per_page,
            list_max_show_all=False,
            list_editable=[],
            sortable_by=[],
            search_help_text=[],
        )
        cl.formset = None
        return cl

    @property
    def id(self) -> str:
        return self.__class__.__name__

    @property
    def model_name(self) -> str:
        return str(self.model._meta.model_name)

    @property
    def model_verbose_name(self) -> str:
        return str(self.model._meta.verbose_name_plural)
```

### 4.1 为什么要 new 一个 ModelAdmin 实例

`ModelAdmin` 的很多方法依赖 `self`（实例状态），比如 `get_list_display(request)`
可能读 `self.list_display`。Django 的 `admin.site._registry[model]` 里那个实例
是**给 changelist 用的**，有自己的 `self.request`（第 08 讲讲过的
`ActionModelAdminMixin.changelist_view` 里 `self.request = request`）。

如果 Dataset 复用同一个实例，两个请求会互相污染。所以**新建一个**：

```python
self.model_admin_instance = self.model_admin(model=self.model, admin_site=admin.site)
```

**代价**：每次渲染 Dataset 都要重新实例化，`__init__` 里的 `copy.deepcopy(FORMFIELD_OVERRIDES)`
也会跑一遍。对象多时会有点开销。

### 4.2 `list_filter` 为什么不生效

```python
cl = DatasetChangeList(
    ...
    list_filter=[],          # ← 硬编码空列表
    ...
)
```

而且 `DatasetChangeList.get_filters()` 也直接返回空：

```python
# unfold/views.py
class DatasetChangeList(ChangeList):
    ...
    def get_filters(self, request):
        # Disable filters for dataset
        return ([], False, {}, False, False)
```

**双重保险**。所以 Dataset 里的 `list_filter` 写了也白写。

## 5. `DatasetChangeList`：四个改动

```python
class DatasetChangeList(ChangeList):
    is_dataset = True

    def __init__(self, request, *args, **kwargs):
        self.search_var = f"{kwargs['model']._meta.model_name}-q"    # ← ①
        self.page_var = f"{kwargs['model']._meta.model_name}-p"

        _search_form = DatasetChangeListSearchForm(request.GET, search_var=self.search_var)

        if not _search_form.is_valid():
            for error in _search_form.errors.values():
                messages.error(request, ", ".join(error))

        self.dataset_search_query = _search_form.cleaned_data.get(self.search_var) or ""

        super().__init__(request, *args, **kwargs)

    def get_results(self, request):
        try:
            self.page_num = int(request.GET.get(self.page_var, 1))    # ← ②
        except ValueError:
            self.page_num = 1

        super().get_results(request)

    def get_queryset(self, request, exclude_parameters=None):
        self.query = self.dataset_search_query                      # ← ③
        return super().get_queryset(request, exclude_parameters)

    def get_filters(self, request):
        return ([], False, {}, False, False)
```

### 5.1 为什么要改参数名

主 changelist 用 `?q=` 和 `?p=`。如果 Dataset 也用同样的名字：

```text
GET /admin/workshop/project/1/change/?q=迁移&p=2
```

你分不清这个 `q` 是给"主表单页的搜索"还是"Dataset 的搜索"的。
更糟的是——**主 changeform 页本来就没有搜索框**，`?q=` 会污染
`request.GET`，影响其他逻辑（比如 `ConditionalFields` 的初始化）。

改成 `{model_name}-q` 之后：

```text
GET /admin/workshop/project/1/change/?task-q=迁移&task-p=2
```

一眼就能看出是给 `task` 这个 Dataset 的。

### 5.2 `_search_form` 的作用

```python
class DatasetChangeListSearchForm(ChangeListSearchForm):
    def __init__(self, *args, **kwargs):
        search_var = kwargs.pop("search_var")
        super().__init__(*args, **kwargs)

        self.fields = {
            search_var: forms.CharField(required=False, strip=False),
        }
```

Django 原生的 `ChangeListSearchForm` 假设参数名是 `q`。Unfold 用子类把它改成
动态名字。

`_search_form.is_valid()` 只做长度校验（Django 的 `ChangeListSearchForm`
里有 `min_length`）。不合法时弹 message。

### 5.3 `get_queryset` 覆盖了什么

```python
def get_queryset(self, request, exclude_parameters=None):
    self.query = self.dataset_search_query
    return super().get_queryset(request, exclude_parameters)
```

把 `self.query` 设成 Dataset 自己的搜索词，然后走 Django 的：
`ModelAdmin.get_search_results(request, qs, self.query)`。

**注意**：这里**不会**应用父对象的过滤。你在 `Project` 的详情页看到的 Dataset
是**全部 Task**，不是"本项目的 Task"。

**想只显示本项目的任务**，不要覆盖 `cl.queryset`：`ChangeList.__init__` 里
已经调用过 `get_results()`，事后改 `cl.queryset` 不会重建 `result_list` /
`result_count` / `paginator`，页面仍显示全部数据。

正确做法是改 **queryset 来源**，让 `ChangeList` 第一次构建时就用过滤后的查询集：

```python
class ProjectTaskAdmin(ModelAdmin):
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        object_id = self.extra_context.get("object")
        if object_id:
            qs = qs.filter(project_id=object_id)
        return qs
```

或者在自定义 `DatasetChangeList.get_queryset()` 里加条件。两条路都比“事后改
`cl.queryset`”可靠。

## 6. `IGNORED_PARAMS` 的 monkeypatch

```python
# mixins/dataset_model_admin.py
def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
    self.request = request
    extra_context = extra_context or {}
    datasets = self.get_changeform_datasets(request)

    # Monkeypatch IGNORED_PARAMS to add dataset page and search arguments
    ignored_params = []
    for dataset in datasets:
        ignored_params.append(f"{dataset.model._meta.model_name}-q")
        ignored_params.append(f"{dataset.model._meta.model_name}-p")
        ignored_params.append("_changelist_filters")

    main.IGNORED_PARAMS = (*IGNORED_PARAMS, *ignored_params)
    ...
```

### 6.1 `IGNORED_PARAMS` 是什么

`django.contrib.admin.views.main.IGNORED_PARAMS` 是 6 个全局参数：

```python
# django/contrib/admin/views/main.py（Django 5.2）
IGNORED_PARAMS = (
    ALL_VAR,          # "all"
    ORDER_VAR,        # "o"
    SEARCH_VAR,       # "q"
    IS_FACETS_VAR,    # "_facets"
    IS_POPUP_VAR,     # "_popup"
    TO_FIELD_VAR,     # "_to_field"
)
```

它只在 `ChangeList.get_filters_params()` 里使用：把 `all` / `o` / `q` / `_facets` /
`_popup` / `_to_field` 从“过滤参数”里剔除，避免它们出现在 filter 解析和
“清除筛选”链接里。

它**不参与 changelist 权限检查**。Django 5.2 的 `ChangeList.__init__` 没有
“有 GET 参数但没有 view 权限就报错”的分支，也不存在
“The model admin ... does not have changelist view permission”这条消息。
Dataset 参数加进去的实际作用，是让 `task-q` / `task-p` 不被当成过滤条件，
从而不影响“清除筛选”链接和 filter 展示。

### 6.2 副作用：**不累积**，但会永久改写模块变量

先看源码这两行（`unfold/mixins/dataset_model_admin.py` 顶部与第 38 行）：

```python
from django.contrib.admin.views import main
from django.contrib.admin.views.main import IGNORED_PARAMS      # ← ① import 时绑定

...  # 在 changeform_view 里
main.IGNORED_PARAMS = (*IGNORED_PARAMS, *ignored_params)        # ← ② 左右是两个不同名字
```

关键在**左右两边不是同一个名字**：

| 位置 | 引用 | 指向 |
|---|---|---|
| 右侧 `IGNORED_PARAMS` | 模块级全局名，`from ... import` 时绑定的快照 | 永远是最初的 6 元组 |
| 左侧 `main.IGNORED_PARAMS` | `main` 模块的属性 | 被反复改写 |

所以每次请求都是"**6 元组 + 3 个 dataset 参数**"，得到**恒定的 9 元组**，
不会累积。实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.views import main
from unfold.mixins import dataset_model_admin as dma
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Project

print('起始 main:', len(main.IGNORED_PARAMS), '| dma 快照:', len(dma.IGNORED_PARAMS))
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
p = Project.objects.first()
for i in range(1, 4):
    c.get(f'/admin/workshop/project/{p.pk}/change/')
    print(f'第{i}次: main={len(main.IGNORED_PARAMS)} dma={len(dma.IGNORED_PARAMS)}')
"
```

实际输出：

```text
起始 main: 6 | dma 快照: 6
第1次: main=9 dma=6
第2次: main=9 dma=6
第3次: main=9 dma=6
```

`main.IGNORED_PARAMS[-3:]` 始终是：

```text
('task-q', 'task-p', '_changelist_filters')
```

**所以真正的副作用不是"内存膨胀"**（我最初也是这么写的，是错的），而是：

1. **它反映的是"最近一次 changeform 请求"的 dataset，而不是累积历史。**
   每次 changeform 请求都重算，`ignored_params` 为空时就会**写回 6 元组**。
   实测（同一进程内）：

   ```text
   1) 访问带 dataset 的 Project 后: ('task-q','task-p','_changelist_filters') 长度 9
   2) 再访问无 dataset 的 Comment 后: ('_facets','_popup','_to_field') 长度 6
      仍保留 task-q: False
   ```

   原因：`DatasetModelAdminMixin` 在 `ModelAdmin` 的 **MRO 里**，
   **所有** changeform 请求都会执行那行赋值，不只是有 dataset 的模型。

2. **跨模型会互相挤占**：因为它不是并集，而是"6 元组 + 当前这次的参数"。
   两个模型都挂 dataset 时，后请求的会覆盖先前的。第 6.3 节有实测。

本工程测试（只断言"被写入了"，不断言长度——因为长度取决于**该请求**的 dataset）：

```python
def test_dataset_ignored_params_patched(self):
    from django.contrib.admin.views import main
    self.client.get(f"/admin/workshop/project/{self.project.pk}/change/")
    self.assertIn("task-q", main.IGNORED_PARAMS)
    self.assertIn("task-p", main.IGNORED_PARAMS)
```

### 6.3 多 Dataset 时的互相挤占（实测）

本工程有两个 dataset：`ProjectTaskDataset`（model = `Task`）挂在 Project 上，
`ProjectReportDataset`（model = `WeeklyReport`）挂在 Task 上。

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.views import main
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Project, Task

c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
print('基线:', main.IGNORED_PARAMS)

c.get(f'/admin/workshop/project/{Project.objects.first().pk}/change/')
print('访问 Project 后:', main.IGNORED_PARAMS)

c.get(f'/admin/workshop/task/{Task.objects.first().pk}/change/')
print('访问 Task 后   :', main.IGNORED_PARAMS)
"
```

实际输出：

```text
基线:             ('all', 'o', 'q', '_facets', '_popup', '_to_field')
访问 Project 后:   (... , 'task-q', 'task-p', '_changelist_filters')
访问 Task 后   :   (... , 'weeklyreport-q', 'weeklyreport-p', '_changelist_filters')

task-q 还在吗: False
weeklyreport-q 在吗: True
```

**`task-q` / `task-p` 被 `weeklyreport-q` / `weeklyreport-p` 挤掉了。**

后果：如果你先访问 Project 页、再访问 Task 页，然后**后退**回 Project 页
并切换 Dataset 页码，`task-q` 已经不在 `IGNORED_PARAMS` 里（除非中间又访问过
Project），可能触发"没有 changelist 权限"的错误提示。

**规避方式**（任选其一）：

- 一个模型最多挂一个 dataset；
- 在 `ModelAdmin.changeform_view` 里自己重新 patch，把历史参数并进去；
- 每次 Dataset 操作后都重新进入一次该 model 的 changeform（治标）。

> 更正记录：本节最初写作"只增不减，跑 1000 次就有 3000 个重复项"，
> 这个结论是**错的**。真实行为是"每次 changeform 重算、跨模型互相覆盖"，
> 问题性质从"内存泄漏"变成了"状态串扰"，后者更隐蔽也更难排查。

## 7. Dataset 的批量操作

```python
def changeform_view(self, request, object_id=None, ...):
    ...
    if request.method == "POST" and "_dataset" in request.POST:
        self._check_dataset_action_permissions(request, object_id)

        selected = request.POST.getlist(helpers.ACTION_CHECKBOX_NAME)

        if not selected or helpers.ACTION_CHECKBOX_NAME not in request.POST:
            messages.warning(request, "Items must be selected...")
            return HttpResponseRedirect(request.get_full_path())

        dataset = None
        for item in rendered_datasets:
            if item.id == request.POST["_dataset"]:
                dataset = item

        if not dataset:
            messages.warning(request, "Dataset not found. No action performed.")
            return HttpResponseRedirect(request.get_full_path())

        response = dataset.model_admin_instance.response_action(
            request, queryset=dataset.cl.get_queryset(request)
        )

        if response:
            return response

    return super().changeform_view(request, object_id, form_url, extra_context)
```

要点：

1. **POST 里必须有 `_dataset`**（值是 Dataset 的类名）来区分是"提交主表单"还是"执行 dataset 动作"
2. **必须有勾选**（`_selected_action`）
3. **调用的是 `response_action`**（Django 的 `ModelAdmin.response_action`），
   它会走标准的 action 流程（确认页、执行、重定向）

**注意**：`dataset.cl.get_queryset(request)` 拿的是**不受勾选限制**的完整 queryset
（Dataset 的 `action_checkbox` 只是个"入口"，真正的选择在 POST 里）。

## 8. 渲染出来的结构

```text
<div class="result-list-wrapper mt-6" x-data="{action: '', selectAcross: '0'}" x-show="activeTab == 'general'">
    <h2 ...>全部任务（数据集合）</h2>
    <div class="flex ...">
        <div id="toolbar">
            <form method="get" role="search">       ← Dataset 自己的搜索表单
                ...name="task-q"...
            </form>
        </div>
    </div>
    <form ...>
        ...表格...
        {% include "unfold/helpers/dataset_actions.html" %}
    </form>
</div>
```

**两个独立的 `<form>`**：

- 搜索表单是 `method="get"`，参数是 `task-q` / `task-p`
- 操作表单是 `method="post"`，带 `_dataset` 隐藏字段

本工程测试：

```python
def test_dataset_search_form_is_get(self):
    html = self.get_html(f"/admin/workshop/project/{self.project.pk}/change/")
    i = html.find("全部任务（数据集合）")
    segment = html[i : i + 3000]
    self.assertIn('method="get"', segment)
```

## 9. `tab=True` 的 Dataset

```python
class ProjectReportDataset(BaseDataset):
    model = WeeklyReport
    model_admin = ProjectReportAdmin
    title = "周报（数据集合）"
    tab = True
```

`tab=True` 时，Dataset 会出现在 changeform 的页签条里（第 07 讲的 `datasets_list`）。
内容仍渲染在表单下方，用 `x-show="activeTab == 'ProjectReportDataset'"` 控制显隐。

## 10. 可重复实验

### 10.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_sections_datasets --noinput
# Ran 25 tests ... OK
```

Dataset 相关的 13 条：

```text
test_dataset_declares_model_and_admin
test_dataset_id_is_class_name
test_dataset_tab_attribute
test_dataset_search_and_page_vars_are_model_scoped
test_project_changeform_contains_dataset
test_task_changeform_contains_dataset
test_dataset_search_parameter_name
test_dataset_search_form_is_get
test_dataset_ignored_params_patched
test_dataset_renders_own_table
test_change_form_datasets_attribute
test_dataset_action_post_without_selection_warns
```

### 10.2 学习者在隔离环境验证

**实验 A：验证参数隔离**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Project, Task
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
p = Project.objects.first()
for qs in ('', '?task-q=测试', '?task-p=2', '?q=测试'):
    r = c.get(f'/admin/workshop/project/{p.pk}/change/{qs}')
    print(f'{qs!r:20} {r.status_code}')
"
```

**实验 B：验证 `IGNORED_PARAMS` 不累积**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.views import main
from django.test import Client
from django.contrib.auth import get_user_model
from workshop.models import Project
print('初始长度:', len(main.IGNORED_PARAMS))
c = Client()
c.force_login(get_user_model().objects.filter(is_superuser=True).first())
p = Project.objects.first()
for i in range(3):
    c.get(f'/admin/workshop/project/{p.pk}/change/')
    print(f'第 {i+1} 次请求后:', len(main.IGNORED_PARAMS))
"
```

预期：每次都是 **9**（6 个全局参数 + 3 个 dataset 参数），不是每次 +3。

**实验 C：验证 Dataset 不过滤父对象**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.test.utils import setup_test_environment
from django.contrib.auth import get_user_model
from workshop.models import Project, Task
setup_test_environment()
c = Client()
c.force_login(get_user_model().objects.filter(is_superuser=True).first())
p = Project.objects.first()
r = c.get(f'/admin/workshop/project/{p.pk}/change/')
ds = [d for d in r.context['datasets'] if d.id == 'ProjectTaskDataset'][0]
print('本项目的任务数:', p.tasks.count())
print('Dataset 显示的任务数:', ds.cl.queryset.count())
print('全部任务数:', Task.objects.count())
"
```

预期：Dataset 的计数等于**全部任务数**，不是本项目的。

**实验 D：验证 `list_filter` 不生效**

给 `ProjectTaskAdmin` 加 `list_filter = ("priority",)`，访问页面，
确认没有筛选面板。

### 10.3 不要做的事

- 不要指望 Dataset 自动应用父对象过滤（要自己写）。
- 不要在 Dataset 里配 `list_filter`（被双重禁用）。
- 不要在 Dataset 的 `model_admin` 里用 `autocomplete_fields`（它的 `cl` 不完整）。
- 不要依赖 `IGNORED_PARAMS` 的长度。

## 11. 常见误区

| 误区 | 事实 |
|---|---|
| "Dataset 是 Section 的升级版" | 两者用途完全不同（摘要 vs 表格） |
| "Dataset 会用父对象的过滤" | 不会，显示全部 |
| "Dataset 支持 `list_filter`" | 双重禁用（`list_filter=[]` + `get_filters` 返回空） |
| "搜索参数是 `?q=`" | 是 `?{model}-q=` |
| "`IGNORED_PARAMS` 只增不减" | 每次 changeform 请求重算，无 dataset 时写回 6 元组；跨模型会互相覆盖 |
| "Dataset 会复用 `admin.site._registry` 的实例" | 每次 new 一个 |

## 12. 熟练使用清单

- [ ] 能说出 Dataset 与 Section 的 5 个差异
- [ ] 能写出最小可用 Dataset（3 个必填属性）
- [ ] 能解释为什么要 new 一个 ModelAdmin 实例
- [ ] 能说出参数名的两种形态（`task-q` / `task-p`）
- [ ] 知道 `IGNORED_PARAMS` 的副作用
- [ ] 知道怎么让 Dataset 只显示父对象的子记录
- [ ] 知道 Dataset 的批量操作怎么走

## 13. 自测与独立任务

**自测**

1. `BaseDataset.cl` 为什么每次访问都**重新构造** `DatasetChangeList`（用 `@property`）？
   如果缓存会怎样？
2. `response_action` 与直接调用 `action(request, queryset)` 有什么区别？
3. 如果两个 Dataset 的 `model` 是同名不同 app 的模型，`task-q` 会冲突吗？

**独立任务**

给 `Project` 的 changeform 加一个 Dataset，要求：

- 显示**本项目**的周报（用 `extra_context["object"]` 过滤）
- 每页 3 条
- 支持搜索 `summary`
- 带一个 Django 原生 action "标记为已读"（`summary` 前加 `[已读]`）

要求：

1. 写测试验证只显示本项目的周报；
2. 写测试验证搜索参数是 `weeklyreport-q`；
3. 写测试验证 action POST 生效。

**待验证 / 已补测**

- [x] `tab=True` 的 Dataset 在页签条里的实际渲染 —— **已验证**
- [x] 多个 Dataset 的 `IGNORED_PARAMS` 组合 —— **已验证（互相覆盖，见 6.3）**
- [ ] Dataset 的 action 确认页 —— **需要勾选后再提交，本工程未写该流程的测试**

### ① `tab=True` 的 Dataset 进页签条

实测（访问 Task 的 changeform）：

```text
页签条存在: True
含 周报（数据集合）: True
含 评论 inline: True
含 activeTab dataset-weeklyreport: True
```

三个来源同时出现在 `tabs-wrapper` 里：

| 来源 | 标识 |
|---|---|
| `fieldsets` 的 `tab` class | `activeTab == 'general'` |
| `tab=True` 的 inline（`CommentInline`） | `activeTab == 'comments'` |
| `tab=True` 的 Dataset（`ProjectReportDataset`） | `activeTab == 'dataset-weeklyreport'` |

**注意 dataset 的页签标识格式**：`dataset-<model_name>`（小写），
不是类名。这是 `tab_items.html` 里拼出来的。

### ② Dataset 的 action 确认页（未验证）

Dataset 的批量操作走 `ModelAdmin.response_action()`，理论上会出现 Django 的
"确认执行"中间页。本工程只测了"没勾选任何行 → 302 并提示"，
**没有写"勾选后执行 action"的完整流程测试**。

要补这条需要：

1. POST 带上 `_dataset=<DatasetClass>`、`_selected_action=<pk>`、`action=<方法名>`
2. 处理可能出现的确认页（`response_action` 返回 `HttpResponse` 而非 redirect）
3. 再 POST 一次 `post=yes` 完成执行

标注为未覆盖。

## 下一讲

[第 19 讲：仪表盘、组件与自定义页面](19-dashboard-components.md)。
从 `DASHBOARD_CALLBACK` 的"注入不等于渲染"出发，讲完 Unfold 的最后一块拼图。