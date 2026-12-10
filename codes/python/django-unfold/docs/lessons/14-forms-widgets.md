# 第 14 讲：表单与控件——从字段类型到 HTML 控件

> 前置知识：Django `formfield_for_dbfield`、`Form.Meta.widgets`、`MultiWidget`。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【主链精读】`overrides.py` 全文 + `widgets.py` 的类分组；【机制精读】`AdminForm` / `Fieldline` 的 monkeypatch。

> 运行约定：以下命令都在 `django-unfold/` 目录下执行；先设置 `PY="<你的 Python 解释器>"`（见 [README 第一节](../../README.md)）。

## 1. 目标与边界

本讲回答：

1. 一个 `models.CharField` 是怎么变成 `<input class="border border-base-200 ...">` 的？
2. `FORMFIELD_OVERRIDES` 覆盖了哪些字段类型？没有的呢？
3. 自定义 `formfield_overrides` 与 Unfold 的默认表怎么合并？
4. `AdminForm` / `Fieldset` / `Fieldline` 为什么要重写？
5. User/Group 为什么要 unregister 再 register？
6. `ArrayWidget`（WYSIWYG）怎么用？
7. **Model 字段 / Form 字段 / Widget 三层的分工？`unfold/fields.py` 的 4 个类怎么用？**
8. 为什么 `LOGIN.form` 加了字段，登录页却不显示？

**不在本讲**：inline 的分页与嵌套（第 15 讲）、条件字段（第 16 讲）。

## 2. 主链路：一次 `formfield_for_dbfield`

```text
ModelForm 构造
  → BaseModelForm._meta 字段
    → admin 的 modelform_factory
      → ModelAdmin.formfield_for_dbfield(db_field, request)
        → FormFieldModelAdminMixin.formfield_for_dbfield()
            ↓ BooleanField + null=True → formfield_for_nullboolean_field
            ↓ 其他 → super().formfield_for_dbfield()  （Django 的版本）
                → 查 self.formfield_overrides[类型]["widget"]
                    ↓ 在 FormFieldModelAdminMixin.__init__ 里已合并
                    ↓ Unfold 的 FORMFIELD_OVERRIDES + 你的覆盖
                  → 返回带 Unfold widget 的 formfield
```

### 2.1 `FORMFIELD_OVERRIDES` 的 20 个条目

```python
# unfold/overrides.py
FORMFIELD_OVERRIDES = {
    models.DateTimeField: {"form_class": forms.SplitDateTimeField,
                           "widget": widgets.UnfoldAdminSplitDateTimeWidget},
    models.DateField:     {"widget": widgets.UnfoldAdminSingleDateWidget},
    models.TimeField:     {"widget": widgets.UnfoldAdminSingleTimeWidget},
    models.EmailField:    {"widget": widgets.UnfoldAdminEmailInputWidget},
    models.CharField:     {"widget": widgets.UnfoldAdminTextInputWidget},
    models.URLField:      {"widget": widgets.UnfoldAdminURLInputWidget},
    models.GenericIPAddressField: {"widget": widgets.UnfoldAdminTextInputWidget},
    models.UUIDField:     {"widget": widgets.UnfoldAdminUUIDInputWidget},
    models.TextField:     {"widget": widgets.UnfoldAdminTextareaWidget},
    models.NullBooleanField: {"widget": widgets.UnfoldAdminNullBooleanSelectWidget},
    models.BooleanField:  {"widget": widgets.UnfoldBooleanSwitchWidget},   # ← 开关！
    models.IntegerField:  {"widget": widgets.UnfoldAdminIntegerFieldWidget},
    models.BigIntegerField: {"widget": widgets.UnfoldAdminBigIntegerFieldWidget},
    models.DecimalField:  {"widget": widgets.UnfoldAdminDecimalFieldWidget},
    models.FloatField:    {"widget": widgets.UnfoldAdminDecimalFieldWidget},
    models.FileField:     {"widget": widgets.UnfoldAdminFileFieldWidget},
    models.ImageField:    {"widget": widgets.UnfoldAdminImageFieldWidget},
    models.DurationField: {"widget": widgets.UnfoldAdminTextInputWidget},
    models.JSONField:     {"widget": widgets.UnfoldAdminTextareaWidget},
    JSONSchemaField:      {"widget": UnfoldAdminJSONSchemaWidget},
}
```

**三个必须注意的点**：

1. **`BooleanField` → `UnfoldBooleanSwitchWidget`**，不是复选框。这就是"开关"的来源。
2. **`CharField` 覆盖写在 `URLField` / `EmailField` / `UUIDField` 之前**。
   Django 不是按 `type(db_field)` 精确匹配，而是按 `db_field.__class__.mro()` 逐级查找；
   `URLField`/`EmailField` 继承 `CharField`，所以它们会先命中自己的更具体项，
   再回退到 `CharField`。`UUIDField` 直接继承 `Field`，与 `CharField` 无关。
3. **`SlugField`、`SmallIntegerField`、`PositiveIntegerField` 不是 dict 的直接键**，
   但它们会分别沿 MRO 命中 `CharField` / `IntegerField`，因此**仍然拿到 Unfold widget**：
   `SlugField -> UnfoldAdminTextInputWidget`，
   `SmallIntegerField/PositiveIntegerField -> UnfoldAdminIntegerFieldWidget`。
   判断某个字段有没有样式，不能只看它是否出现在 `FORMFIELD_OVERRIDES` 里。

本工程测试：

```python
def test_overrides_dict_covers_core_field_types(self):
    from unfold.overrides import FORMFIELD_OVERRIDES
    for field_type in (models.CharField, models.TextField, models.BooleanField, ...):
        self.assertIn(field_type, FORMFIELD_OVERRIDES)
```

### 2.2 可选依赖带来的额外覆盖

`overrides.py` 底部有两段 `try/except ImportError`（Postgres、Django Money）：

```python
# Postgres
try:
    from django.contrib.postgres.fields import ArrayField, IntegerRangeField
    from django.contrib.postgres.search import SearchVectorField
    FORMFIELD_OVERRIDES.update({...})
except ImportError:
    pass

# Django Money
try:
    from djmoney.models.fields import MoneyField
    FORMFIELD_OVERRIDES.update({MoneyField: {"widget": ...}})
except ImportError:
    pass
```

`django-location-field` 的 widget 在 `unfold/widgets.py` 里，不是
`FORMFIELD_OVERRIDES` 的条目，所以不要把它算进这张表。

本机这两个可选依赖都没装，所以 **20 个条目**就是最终形态（`len(FORMFIELD_OVERRIDES) == 20`）。

## 3. 覆盖的优先级：你的 > Unfold > Django

```python
# mixins/formfield_model_admin.py
def __init__(self, model, admin_site):
    overrides = copy.deepcopy(FORMFIELD_OVERRIDES)

    for k, v in self.formfield_overrides.items():
        overrides.setdefault(k, {}).update(v)      # ← 你的覆盖进去

    self.formfield_overrides = overrides
    super().__init__(model, admin_site)
```

三层：

```text
Django 默认 widget
    ↓ 被 FORMFIELD_OVERRIDES 覆盖
Unfold widget
    ↓ 被你的 formfield_overrides 或 ModelForm.Meta.widgets 覆盖
你的 widget
```

本工程用了**两种**方式：

```python
# 方式一：formfield_overrides（ModelAdmin 级别，作用于所有字段）
class MyAdmin(ModelAdmin):
    formfield_overrides = {models.CharField: {"widget": MyWidget}}

# 方式二：ModelForm.Meta.widgets（表单级别，作用于指定字段）
class ProjectAdminForm(forms.ModelForm):
    class Meta:
        model = Project
        widgets = {"code": UnfoldAdminTextInputWidget(attrs={"class": "font-mono"})}
```

**`Meta.widgets` 优先级最高**，因为它在 `ModelForm` 构造时直接指定。

### 3.1 一个真实的坑：`ExpandableTextarea` 强制 rows=2

```python
class UnfoldAdminExpandableTextareaWidget(UnfoldAdminTextareaWidget):
    def __init__(self, attrs=None):
        attrs = attrs or {}
        attrs.update({"rows": 2})          # ← 强制覆盖！

        super().__init__({**attrs, "class": " ".join([...])})
```

你传 `attrs={"rows": 10}`，结果还是 `rows=2`。

本工程 `workshop/forms.py` 的注释里保留了这个坑，并改用不带 expandable 的版本：

```python
"description": UnfoldAdminTextareaWidget(
    attrs={"rows": 4, "placeholder": "描述项目范围与验收标准"}
),
```

测试：

```python
def test_expandable_textarea_forces_two_rows(self):
    expandable = UnfoldAdminExpandableTextareaWidget(attrs={"rows": 10})
    plain = UnfoldAdminTextareaWidget(attrs={"rows": 10})
    self.assertEqual(expandable.attrs["rows"], 2)
    self.assertEqual(plain.attrs["rows"], 10)
```

## 4. `widgets.py` 的 1043 行怎么读

不要从头读。按这个顺序：

```text
① 常量区（42 ~ 290 行）        css 类名字符串列表
     BUTTON_CLASSES / LABEL_CLASSES / INPUT_CLASSES / TEXTAREA_CLASSES
     SELECT_CLASSES / CHECKBOX_CLASSES / RADIO_CLASSES / SWITCH_CLASSES
     FILE_CLASSES / PROSE_CLASSES / INPUT_CLASSES_READONLY

② 输入类（333 ~ 460 行）
     UnfoldAdminTextInputWidget / URLInputWidget / ColorInputWidget
     UUIDInputWidget / IntegerRangeWidget / EmailInputWidget
     UnfoldAdminImageFieldWidget / UnfoldAdminFileFieldWidget

③ 日期时间（453 ~ 640 行）
     UnfoldAdminDateWidget / SingleDateWidget / TimeWidget / SingleTimeWidget
     UnfoldAdminSplitDateTimeWidget / SplitDateTimeVerticalWidget

④ 数值（644 ~ 680 行）
     UnfoldAdminIntegerFieldWidget / DecimalFieldWidget / BigIntegerFieldWidget

⑤ 选择类（680 ~ 848 行）
     UnfoldAdminNullBooleanSelectWidget / SelectWidget / Select2Widget
     SelectMultipleWidget / Select2MultipleWidget
     RadioSelectWidget / CheckboxSelectMultipleWidget
     BooleanWidget / BooleanSwitchWidget / ForeignKeyRawIdWidget

⑥ 密码（871 ~ 890 行）
     UnfoldAdminPasswordWidget / PasswordToggleWidget

⑦ autocomplete（890 ~ 960 行）
     AutocompleteWidgetMixin / UnfoldAdminAutocompleteWidget / ...
     UnfoldAdminRelatedFieldWrapperWidget

⑧ JSON（958 行起）
     UnfoldAdminJSONSchemaWidget
```

**为什么按常量区先读**：`UNFOLD["FORMS"]["classes"]` 的默认值就是这些常量的
`" ".join(...)`。理解了常量，就理解了"为什么表单控件长这样"。

实测：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from unfold.settings import get_config
from unfold.widgets import INPUT_CLASSES
print('默认 text_input 类:', get_config()['FORMS']['classes']['text_input'][:80])
print('INPUT_CLASSES 完全相同:', get_config()['FORMS']['classes']['text_input'] == ' '.join(INPUT_CLASSES))
"
```

## 5. `AdminForm` / `Fieldset` / `Fieldline` 的重写

```python
# unfold/forms.py
class AdminForm(BaseAdminForm):
    def __iter__(self):
        for name, options in self.fieldsets:
            yield Fieldset(self.form, name, readonly_fields=..., model_admin=...)


class Fieldset(BaseFieldset):
    def __iter__(self):
        for field in self.fields:
            yield Fieldline(self.form, field, self.readonly_fields, model_admin=self.model_admin)


class Fieldline(BaseFieldline):
    def __iter__(self):
        for i, field in enumerate(self.fields):
            if field in self.readonly_fields:
                yield UnfoldAdminReadonlyField(self.form, field, is_first=(i == 0),
                                               model_admin=self.model_admin)
            else:
                yield UnfoldAdminField(self.form, field, is_first=(i == 0))
```

三个类都只是**换个 yield 的类**，逻辑没变。

### 5.1 monkeypatch 在 `changeform_view` 里

```python
# unfold/admin.py
@xframe_options_sameorigin
def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
    from unfold.forms import AdminForm, Fieldline
    helpers.AdminForm = AdminForm        # ← 改模块级名字
    helpers.Fieldline = Fieldline

    response = super().changeform_view(request, object_id, form_url, extra_context)
    ...
    return response
```

**这是进程级副作用**：一旦某个请求渲染过 changeform，
`django.contrib.admin.helpers.AdminForm` 就被永久替换成 Unfold 版。

本工程测试（第 14 讲）：

```python
def test_patch_takes_effect_after_changeform(self):
    import django.contrib.admin.helpers as helpers
    self.client.get(f"/admin/workshop/task/{self.task.pk}/change/")
    self.assertIs(helpers.AdminForm, AdminForm)
    self.assertIs(helpers.Fieldline, Fieldline)

def test_fieldset_class_not_patched(self):
    # Unfold 只 patch 了 AdminForm 与 Fieldline，没有 Fieldset
    self.assertIsNot(helpers.Fieldset, Fieldset)
```

**为什么 `Fieldset` 不 patch**：因为 `AdminForm.__iter__` 自己 yield Unfold 的
`Fieldset` 实例，不需要改 `helpers.Fieldset`。

### 5.2 这个 monkeypatch 的副作用

如果你在自己的代码里 `from django.contrib.admin.helpers import AdminForm`，
在**某个 changeform 请求之后**，你拿到的会是 Unfold 版本。这通常没问题（它是子类），
但如果你的代码依赖 Django 版的某处差异，就会出问题。

**这是 Unfold 的技术债之一**，值得在讲义里点名。

## 6. User/Group 为什么要 unregister

`django.contrib.auth.admin` 在 `INSTALLED_APPS` 就绪时自动注册：

```python
# django/contrib/auth/admin.py
@admin.register(User)
class UserAdmin(admin.ModelAdmin):        # ← Django 原生
    form = forms.UserChangeForm
    add_form = forms.UserCreationForm
    ...

@admin.register(Group)
class GroupAdmin(admin.ModelAdmin):
    ...
```

这些表单是 Django 原生的，套的是 Django 原生 widget，**没有 Unfold 的 class**。
所以页面会显示成"未样式化"。

本工程 `accounts/admin.py`：

```python
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, User

from unfold.admin import ModelAdmin
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm                    # 编辑页
    add_form = UserCreationForm              # 新增页
    change_password_form = AdminPasswordChangeForm   # 改密码页


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass
```

**三个表单缺一不可**：

| 表单 | 用于 | 不换的后果 |
|---|---|---|
| `form` | 编辑页 | 密码字段渲染成 Django 原生样式 |
| `add_form` | 新增页 | "可用密码"单选样式错乱 |
| `change_password_form` | 改密码页 | 表单页无样式 |

`unfold/forms.py` 里这三个表单改了什么：

```python
class UserCreationForm(BaseUserCreationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].widget = UnfoldAdminPasswordWidget(attrs={"autocomplete": "new-password"})
        self.fields["password2"].widget = UnfoldAdminPasswordWidget(attrs={"autocomplete": "new-password"})

        if "usable_password" in self.fields:
            self.fields["usable_password"].widget = UnfoldAdminRadioSelectWidget(
                choices=self.fields["usable_password"].choices,
            )


class UserChangeForm(BaseUserChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"].widget = UnfoldReadOnlyPasswordHashWidget()
        # Django ≤ 6.0：改写 help_text 里的链接 class
        ...


class AdminPasswordChangeForm(BaseAdminPasswordChangeForm):
    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self.fields["password1"].widget.attrs["class"] = " ".join(INPUT_CLASSES)
        self.fields["password2"].widget.attrs["class"] = " ".join(INPUT_CLASSES)
```

**`UserChangeForm` 的 `password` 换成 `UnfoldReadOnlyPasswordHashWidget`**：
因为编辑页不能改密码，只显示哈希。Unfold 的版本会渲染成带样式的灰条。

本工程测试：

```python
def test_password_widget_is_unfold_specific(self):
    form = UserChangeForm()
    self.assertEqual(form.fields["password"].widget.__class__.__name__,
                     "UnfoldReadOnlyPasswordHashWidget")

def test_three_forms_wired(self):
    self.assertIs(UserAdmin.form, UserChangeForm)
    self.assertIs(UserAdmin.add_form, UserCreationForm)
    self.assertIs(UserAdmin.change_password_form, AdminPasswordChangeForm)
```

## 7. `contrib.forms`：`ArrayWidget` 与 `WysiwygWidget`

```python
# unfold/contrib/forms/widgets.py
class ArrayWidget(MultiWidget):
    template_name = "unfold/forms/array.html"

    def __init__(self, widget_class=None, *args, **kwargs):
        self.choices = kwargs.get("choices")
        self.widget_class = widget_class
        widgets = [self.get_widget_instance()]
        super().__init__(widgets, attrs=kwargs.get("attrs", None))

    def get_widget_instance(self):
        if hasattr(self, "widget_class") and self.widget_class is not None:
            return self.widget_class()
        if hasattr(self, "choices") and self.choices is not None:
            return UnfoldAdminSelectWidget(choices=self.choices)
        return UnfoldAdminTextInputWidget()
```

两种用法：

```python
# 文本行（可增删）
ArrayWidget(widget_class=UnfoldAdminTextInputWidget, attrs={"placeholder": "..."})

# 下拉行
ArrayWidget(choices=[("a", "A"), ("b", "B")])
```

本工程 `workshop/forms.py` 的 `TagArrayForm` 演示了文本行用法（未挂到 admin）。

**`WysiwygWidget`** 需要 Trix 资源，来自 `contrib/forms/static/unfold/forms/`。
它把 `<textarea>` 换成 Trix 编辑器。本工程未使用。

**注意**：`unfold/filters/*.html` 和 `unfold/forms/array.html` 都**只存在于
`contrib` 包**。不装 `'unfold.contrib.filters'` / `'unfold.contrib.forms'`，
模板就找不到（第 01 讲讲过的）。

### 7.1 三层：Model 字段 / Form 字段 / Widget

前面几节讲的都是 **widget 层**（`UnfoldAdminTextInputWidget` 等）。
但 Unfold 在**表单字段层**也提供了 4 个类，位于 `unfold/fields.py`：

```text
Model 字段      models.CharField / ForeignKey / models.JSONField
    ↓ formfield()
Form 字段       forms.CharField / ModelChoiceField / UnfoldAdminJSONSchemaField   ← 这一层
    ↓ widget
Widget          UnfoldAdminTextInputWidget / Select2 / ...
```

分清这三层很重要：改 `formfield_overrides` 是**在 widget 层**替换；
而本节这 4 个类是**在表单字段层**直接换掉整个字段。

### 7.2 `AutocompleteFieldMixin` 与两个 autocomplete 字段

```python
# unfold/fields.py（全文）
class AutocompleteFieldMixin:
    def __init__(self, url_path: str, *args: Any, **kwargs: Any) -> None:
        self.url_path = url_path                      # ← 第一个位置参数是 URL name
        super().__init__(*args, **kwargs)

    def widget_attrs(self, widget: Widget) -> dict[str, Any]:
        return {"data-ajax--url": reverse_lazy(self.url_path)}


class UnfoldAdminAutocompleteModelChoiceField(AutocompleteFieldMixin, ModelChoiceField):
    widget = UnfoldAdminAutocompleteModelChoiceFieldWidget


class UnfoldAdminMultipleAutocompleteModelChoiceField(
    AutocompleteFieldMixin, ModelMultipleChoiceField
):
    widget = UnfoldAdminMultipleAutocompleteModelChoiceFieldWidget
```

**Mixin 只做一件事**：把 `url_path` 变成 `data-ajax--url` 属性。别的一概不管。

用法（本工程 `workshop/fields_demo.py::ManualAutocompleteForm`）：

```python
project = UnfoldAdminAutocompleteModelChoiceField(
    "admin:autocomplete",          # ← URL name，不是路径
    queryset=Project.objects.all(),
)
```

实测：

```python
field.url_path                          # 'admin:autocomplete'
field.widget_attrs(field.widget)        # {'data-ajax--url': '/admin/autocomplete/'}
type(field.widget).__name__             # 'UnfoldAdminAutocompleteModelChoiceFieldWidget'
```

> ⚠ **`url_path` 是 URL *name***（走 `reverse_lazy`），传 `"/admin/autocomplete/"`
> 这种路径会抛 `NoReverseMatch`。

**什么时候用它们，而不是 `autocomplete_fields`？**

| 场景 | 用什么 |
|---|---|
| ModelAdmin 里的普通外键 | `autocomplete_fields = ("project",)` ✅ 声明式，推荐 |
| 表单不在 ModelAdmin 里 | 本节这 2 个字段类 |
| 需要 autocomplete 但字段不是 Model 外键 | 本节这 2 个字段类 |

本工程主链用的是 `autocomplete_fields`（见 `ProjectAdmin` / `TaskAdmin`）；
`ManualAutocompleteForm` 只是对照演示。

### 7.3 `UnfoldAdminJSONSchemaField`：不装 `jsonschema` 也能用

```python
# unfold/fields.py
class UnfoldAdminJSONSchemaField(forms.JSONField):
    def __init__(self, schema: dict[str, Any], *args: Any, **kwargs: Any) -> None:
        self.schema = schema                          # ← schema 是第一个位置参数
        super().__init__(*args, **kwargs)

    def widget_attrs(self, widget: Widget) -> dict[str, Any]:
        attrs = super().widget_attrs(widget)
        attrs.update({"schema": self.schema})         # ← 只是塞进 attrs
        return attrs
```

它**只把 schema 传给 widget**，供前端提示/校验。服务端不做任何校验。

**关键事实（本机实测，未装 `jsonschema` 包）**：

```python
f = UnfoldAdminJSONSchemaField({"type": "object"})
f.widget_attrs(f.widget)      # {'schema': {'type': 'object'}}  ← 正常工作
type(f.widget).__name__       # 'Textarea'
```

**两个 `JSONSchemaField` 不是一回事**，这是最容易混淆的点：

| 类 | 位置 | 需要 `jsonschema` 吗 |
|---|---|---|
| `unfold.fields.UnfoldAdminJSONSchemaField` | **表单字段**（`forms.JSONField`） | ❌ 不需要 |
| `unfold.models.fields.JSONSchemaField` | **模型字段**（`models.JSONField`） | ⚠️ 可选 —— 缺包时 `validate()` 直接 `return` |

模型字段的 `validate()` 长这样（`unfold/models/fields.py`）：

```python
def validate(self, value, model_instance):
    super().validate(value, model_instance)
    try:
        import jsonschema
    except ImportError:
        return                      # ← 缺包就静默跳过校验，不报错
    try:
        jsonschema.validate(value, self.schema)
    except jsonschema.ValidationError as e:
        raise ValidationError(f"{paths}: {e.message}") from e
```

所以：**没装 `jsonschema` 时，schema 只是前端装饰，后端不校验。**
想真正做服务端校验，得 `pip install "django-unfold[jsonschema]"`。

### 7.4 调试：`describe_field_layers`

不知道自己在改哪一层时，用这个辅助函数（`workshop/fields_demo.py`）：

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from workshop.fields_demo import ManualAutocompleteForm, describe_field_layers
print(describe_field_layers(ManualAutocompleteForm().fields['project']))
"
```

输出：

```text
{'form_field': 'UnfoldAdminAutocompleteModelChoiceField',
 'widget': 'UnfoldAdminAutocompleteModelChoiceFieldWidget',
 'url_path': 'admin:autocomplete',
 'attrs': {'data-ajax--url': '/admin/autocomplete/'}}
```

对照组的普通 `ModelChoiceField` 只有 `form_field` 和 `widget`，
没有 `url_path`，`attrs` 里也没有 `data-ajax--url` —— 这就是「声明式 vs 手动」的差别。

## 8. `LOGIN.form` 加了字段却不显示——本讲最重要的坑

本工程定义：

```python
class TutorialAdminLoginForm(AuthenticationForm):
    remember_me = forms.BooleanField(label="记住我（仅 UI 演示）", required=False)

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        self.order_fields(["username", "password", "remember_me"])
```

配置：

```python
"LOGIN": {"form": "accounts.forms.TutorialAdminLoginForm"},
```

实测：字段在 `form.fields` 里，**但登录页 HTML 里没有 `name="remember_me"`**。

原因：`unfold/templates/admin/login.html` 把字段**写死**了：

```django
{% include "unfold/helpers/field.html" with field=form.username %}
{% include "unfold/helpers/field.html" with field=form.password %}

<div class="flex flex-col gap-3 mt-6">
    {% component "unfold/components/button.html" ... %}
```

它不遍历 `form`，只渲染两个指定字段。

**可行做法**：

1. 在项目里覆盖 `templates/admin/login.html`，重写 `{% block content %}`，
   把自定义字段放进 `<form>` 内（需要保留原模板的 CSRF、`next`、错误提示）。
2. 直接写一个完整的登录模板，渲染 `{{ form }}` 或逐个字段；这是最可控的方式。
3. `{% block login_before %}` / `{% block login_after %}` **只能放表单外的提示或链接**：
   它们在 `<form>` 之前/之后（`unfold/templates/admin/login.html:36,38,59,61`），
   放进去的字段会出现在页面上，但**不会随登录表单提交**。

本工程测试把事实固定下来：

```python
def test_unfold_login_template_renders_only_username_and_password(self):
    html = Client().get("/admin/login/").content.decode()
    self.assertIn('name="username"', html)
    self.assertIn('name="password"', html)
    self.assertNotIn('name="remember_me"', html)
```

### 8.1 正确的解法示例

```django
{# 项目级 templates/admin/login.html：覆盖 content，而不是 login_before #}
{% extends "admin/login.html" %}
{% block content %}
    <form action="{{ app_path }}" method="post" id="login-form">
        {% csrf_token %}
        {{ form.non_field_errors }}
        {% include "unfold/helpers/field.html" with field=form.username %}
        {% include "unfold/helpers/field.html" with field=form.password %}
        {% include "unfold/helpers/field.html" with field=form.remember_me %}
        <input type="hidden" name="next" value="{{ next }}">
        <button type="submit">登录</button>
    </form>
{% endblock %}
```

注意：上面是**项目级覆盖文件**，不是 site-packages 里的 `admin/login.html`；
在 site-packages 内写 `{% extends "admin/login.html" %}` 会扩展自己。

## 9. 可重复实验

### 9.1 作者已完成的验证（本机）

```bash
PYTHONUTF8=1 "$PY" manage.py test workshop.tests.test_forms_widgets --noinput
# Ran 34 tests ... OK
```

字段映射相关：

```text
test_text_field_gets_unfold_widget_by_default
test_custom_form_overrides_widget
test_textarea_override
test_expandable_textarea_forces_two_rows
test_decimal_field_default_widget
test_integer_field_default_widget
test_boolean_field_becomes_switch
test_overrides_dict_covers_core_field_types
test_user_admin_inherits_both
test_group_admin_inherits_both
test_three_forms_wired
test_models_registered_with_unfold_admin
test_password_widget_is_unfold_specific
test_classes_are_subclasses
test_field_classes
test_monkeypatch_source_lines_exist
test_patch_is_atomic
test_patch_takes_effect_after_changeform
test_fieldset_class_not_patched
test_adminform_iter_yields_unfold_fieldset
test_class_constants_exist
test_defaults_are_joined_into_config
test_widget_subclass_relationships
```

### 9.2 学习者在隔离环境验证

**实验 A：打印每个字段类型的 widget**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from workshop.models import Task, Project
for model, names in ((Task, ['title','notes','is_done','estimate_hours','due_date']),
                     (Project, ['budget','status','is_archived','description'])):
    ma = site._registry[model]
    print('===', model.__name__)
    for n in names:
        f = model._meta.get_field(n)
        ff = ma.formfield_for_dbfield(f, request=None)
        print(f'  {n:16} {type(ff.widget).__name__}')
"
```

**实验 B：验证 `setdefault` 的合并**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.contrib.admin.sites import site
from django.db import models
from workshop.models import Project
ma = site._registry[Project]
print('CharField:', ma.formfield_overrides[models.CharField])
print('未列出的类型存在吗:', models.SlugField in ma.formfield_overrides)
"
```

**实验 C：复现 monkeypatch**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
import django.contrib.admin.helpers as helpers
print('请求前:', helpers.AdminForm.__module__)
from django.test import Client
from django.contrib.auth import get_user_model
c = Client(); c.force_login(get_user_model().objects.filter(is_superuser=True).first())
c.get('/admin/workshop/task/1/change/')
print('请求后:', helpers.AdminForm.__module__)
"
```

**实验 D：验证 `LOGIN.form` 的字段不渲染**

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.test import Client
from django.contrib import admin
print('表单类字段:', list(admin.site.login_form().fields.keys()))
html = Client().get('/admin/login/').content.decode()
for n in ('username','password','remember_me'):
    print(f'  {n:12} 在 HTML 里:', f'name=\"{n}\"' in html)
"
```

### 9.3 不要做的事

- 不要用 `UnfoldAdminExpandableTextareaWidget` 然后期待自定义 rows。
- 不要在 `accounts/admin.py` 里忘记 `unregister`（会 `AlreadyRegistered`）。
- 不要指望 `LOGIN.form` 的新字段自动出现。
- 不要改 `site-packages/unfold/forms.py` 来解决登录页问题。

## 10. 常见误区

| 误区 | 事实 |
|---|---|
| "所有字段类型都被覆盖了" | `FORMFIELD_OVERRIDES` 只有 20 个直接键，但 Django 按 MRO 查找；`SlugField` / `SmallIntegerField` 等子类仍会命中父类项，拿到 Unfold widget |
| "`BooleanField` 用复选框" | 用开关（`UnfoldBooleanSwitchWidget`） |
| "`formfield_overrides` 会替换 Unfold 的表" | 是合并，你的优先 |
| "`ExpandableTextarea` 能自定义 rows" | 被强制改成 2 |
| "`LOGIN.form` 里的新字段会自动显示" | 模板写死 username + password |
| "`helpers.AdminForm` 的 patch 会撤销" | 进程级，永不撤销 |

## 11. 熟练使用清单

- [ ] 能背出 `FORMFIELD_OVERRIDES` 里至少 8 个映射
- [ ] 知道哪些字段类型**没有**被覆盖
- [ ] 能说出三层优先级：Django < Unfold < 你的
- [ ] 知道 `UnfoldAdminExpandableTextareaWidget` 的 rows 坑
- [ ] 能写出 User/Group 的正确 unregister 再 register 代码
- [ ] 知道 `LOGIN.form` 的字段为什么不会自动出现
- [ ] 知道 `helpers.AdminForm` 的 monkeypatch 是进程级副作用

## 12. 自测与独立任务

**自测**

1. `models.URLField` 继承自 `CharField`，为什么 `FORMFIELD_OVERRIDES`
   里两个都写不会冲突？
2. `Fieldset` 为什么不需要被 monkeypatch？
3. `LOGIN.form` 加字段还有第四种解法吗（除了覆盖模板、用 block、改 site-packages）？

**独立任务**

给 `Project.description` 做一个自定义 widget：

- 继承 `UnfoldAdminTextareaWidget`
- 强制 `rows=6`
- 加一个 `data-maxlength="500"` 属性
- 在 `formfield_overrides` 里挂上（不要用 `ModelForm.Meta.widgets`）

要求：写测试断言 `rows`、`data-maxlength` 和 CSS class 都正确。

**待验证 / 已补测**

- [x] `WysiwygWidget` 的 Trix 资源 —— **已验证：资源齐全**
- [x] `ArrayWidget` 的渲染 —— **已验证（服务端渲染正确，前端交互需浏览器）**
- [ ] `nonrelated` inline —— **见第 15 讲（本工程未使用）**

### ① Trix 资源确实随包发布

```bash
ls site-packages/unfold/contrib/forms/static/unfold/forms/js/trix/
# LICENSE  trix.js      ← 175,599 字节
ls site-packages/unfold/contrib/forms/static/unfold/forms/css/trix/
# LICENSE  trix.css
```

所以 `WysiwygWidget` **不需要额外 CDN**，资源随 `unfold.contrib.forms` 一起装。
模板在 `contrib/forms/templates/unfold/forms/wysiwyg.html`。

前提仍是把 `'unfold.contrib.forms'` 加进 `INSTALLED_APPS`——
否则静态文件不在 `staticfiles` 的查找路径里（第 01 讲讲过的机制）。

### ② `ArrayWidget` 的服务端渲染

```bash
PYTHONUTF8=1 "$PY" -c "
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from workshop.forms import TagArrayForm
f = TagArrayForm()
html = str(f['labels'])
print('含数组控件 class:', 'border border-base-200' in html)
"
```

实际渲染出一个带 Unfold class 的 `<input type="text" name="labels" ...>`。

**注意**：`ArrayWidget` 是 `MultiWidget` + 自定义模板，**首行**来自
`get_widget_instance()`（本工程传的是 `UnfoldAdminTextInputWidget`）。
"点加号增加一行"是 `unfold/forms/array.html` 里的 Alpine 逻辑，
属于**浏览器行为，本机无法验证**——只能确认服务端渲染的 HTML 结构正确。

## 下一讲

[第 15 讲：Inlines——分页、折叠、页签与嵌套](15-inlines.md)。
从 `BaseInlineMixin` 的 8 个属性出发，解释 `per_page` 是怎么变成分页控件的。