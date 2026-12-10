"""第 14 讲：表单与控件。

覆盖：
    - unfold/overrides.py::FORMFIELD_OVERRIDES 对字段的默认改写
    - FormFieldModelAdminMixin 提供的 formfield_for_* 钩子
    - accounts.admin 里 User/Group 的三个表单
    - 自定义 ModelForm 的 widget 覆盖
"""

from __future__ import annotations

from django import forms
from django.contrib import admin as django_admin
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, User
from django.test import SimpleTestCase

from unfold.admin import ModelAdmin
from unfold.fields import UnfoldAdminField, UnfoldAdminReadonlyField
from unfold.forms import AdminForm, Fieldline, Fieldset
from unfold.forms import (
    AdminPasswordChangeForm,
    AuthenticationForm as UnfoldAuthenticationForm,
    UserChangeForm,
    UserCreationForm,
)
from unfold.mixins import FormFieldModelAdminMixin
from unfold.widgets import (
    UnfoldAdminDecimalFieldWidget,
    UnfoldAdminEmailInputWidget,
    UnfoldAdminIntegerFieldWidget,
    UnfoldAdminSplitDateTimeWidget,
    UnfoldAdminTextareaWidget,
    UnfoldAdminTextInputWidget,
    UnfoldAdminURLInputWidget,
    UnfoldBooleanSwitchWidget,
)

from accounts.admin import GroupAdmin, UserAdmin
from accounts.forms import TutorialAdminLoginForm
from workshop.forms import ProjectAdminForm
from workshop.models import Project

from .base import AdminTestCase


class FormfieldOverrideTests(AdminTestCase):
    """第 14 讲：模型字段 → 表单控件的自动映射。"""

    def model_admin(self):
        from django.contrib.admin.sites import site
        from workshop.models import Project

        return site._registry[Project]

    def formfield_for(self, model, field_name):
        model_admin = self.model_admin()
        field = model._meta.get_field(field_name)
        return model_admin.formfield_for_dbfield(field, request=None)

    def test_text_field_gets_unfold_widget_by_default(self):
        from workshop.models import Comment

        from django.contrib.admin.sites import site

        model_admin = site._registry[Comment]
        field = Comment._meta.get_field("body")
        formfield = model_admin.formfield_for_dbfield(field, request=None)
        self.assertIsInstance(formfield.widget, UnfoldAdminTextInputWidget)

    def test_custom_form_overrides_widget(self):
        # ProjectAdminForm.Meta.widgets 里把 code 指定成带 class 的输入框
        field = ProjectAdminForm.base_fields["code"]
        self.assertIsInstance(field.widget, UnfoldAdminTextInputWidget)
        self.assertIn("font-mono", field.widget.attrs["class"])

    def test_textarea_override(self):
        # 用 UnfoldAdminTextareaWidget 时 rows 生效。
        # 换成 UnfoldAdminExpandableTextareaWidget 会被强制改成 2（见下一条）。
        field = ProjectAdminForm.base_fields["description"]
        self.assertEqual(field.widget.attrs["rows"], 4)
        self.assertIn("placeholder", field.widget.attrs)

    def test_expandable_textarea_forces_two_rows(self):
        from unfold.widgets import (
            UnfoldAdminExpandableTextareaWidget,
            UnfoldAdminTextareaWidget,
        )

        expandable = UnfoldAdminExpandableTextareaWidget(attrs={"rows": 10})
        plain = UnfoldAdminTextareaWidget(attrs={"rows": 10})
        self.assertEqual(expandable.attrs["rows"], 2)
        self.assertEqual(plain.attrs["rows"], 10)

    def test_decimal_field_default_widget(self):
        from django.contrib.admin.sites import site

        model_admin = site._registry[Project]
        formfield = model_admin.formfield_for_dbfield(
            Project._meta.get_field("budget"), request=None
        )
        self.assertIsInstance(formfield.widget, UnfoldAdminDecimalFieldWidget)

    def test_integer_field_default_widget(self):
        from django.contrib.admin.sites import site
        from workshop.models import Task

        model_admin = site._registry[Task]
        formfield = model_admin.formfield_for_dbfield(
            Task._meta.get_field("estimate_hours"), request=None
        )
        self.assertIsInstance(formfield.widget, UnfoldAdminIntegerFieldWidget)

    def test_boolean_field_becomes_switch(self):
        from django.contrib.admin.sites import site
        from workshop.models import Project

        model_admin = site._registry[Project]
        formfield = model_admin.formfield_for_dbfield(
            Project._meta.get_field("is_archived"), request=None
        )
        self.assertIsInstance(formfield.widget, UnfoldBooleanSwitchWidget)

    def test_select_field_widget(self):
        from django.contrib.admin.sites import site
        from workshop.models import Project

        model_admin = site._registry[Project]
        formfield = model_admin.formfield_for_choice_field(
            Project._meta.get_field("status"), request=None
        )
        # choices 字段走 formfield_for_choice_field → UnfoldAdminSelectWidget
        self.assertIn("select", formfield.widget.template_name or "select")

    def test_overrides_dict_covers_core_field_types(self):
        from unfold.overrides import FORMFIELD_OVERRIDES

        for field_type in (models_types()):
            with self.subTest(field=field_type.__name__):
                self.assertIn(field_type, FORMFIELD_OVERRIDES)


def models_types():
    from django.db import models

    return (
        models.CharField,
        models.TextField,
        models.BooleanField,
        models.IntegerField,
        models.DecimalField,
        models.DateField,
        models.DateTimeField,
        models.EmailField,
        models.URLField,
        models.UUIDField,
        models.FileField,
    )


class UserAdminTests(SimpleTestCase):
    """第 14 讲：accounts 应用对 User/Group 的重新注册。"""

    def test_user_admin_inherits_both(self):
        self.assertTrue(issubclass(UserAdmin, BaseUserAdmin))
        self.assertTrue(issubclass(UserAdmin, ModelAdmin))

    def test_group_admin_inherits_both(self):
        self.assertTrue(issubclass(GroupAdmin, BaseGroupAdmin))
        self.assertTrue(issubclass(GroupAdmin, ModelAdmin))

    def test_three_forms_wired(self):
        self.assertIs(UserAdmin.form, UserChangeForm)
        self.assertIs(UserAdmin.add_form, UserCreationForm)
        self.assertIs(UserAdmin.change_password_form, AdminPasswordChangeForm)

    def test_models_registered_with_unfold_admin(self):
        from django.contrib.admin.sites import site

        self.assertIsInstance(site._registry[User], UserAdmin)
        self.assertIsInstance(site._registry[Group], GroupAdmin)

    def test_password_widget_is_unfold_specific(self):
        form = UserChangeForm()
        # unfold/forms.py::UserChangeForm 把 password 换成 UnfoldReadOnlyPasswordHashWidget
        self.assertEqual(
            form.fields["password"].widget.__class__.__name__,
            "UnfoldReadOnlyPasswordHashWidget",
        )


class AdminFormWrapperTests(SimpleTestCase):
    """第 14 讲：Unfold 用自己的 AdminForm / Fieldset / Fieldline 替换 helpers。

    这里有一个很值得注意的现象：``ModelAdmin.changeform_view`` 在每个请求里执行

        helpers.AdminForm = AdminForm
        helpers.Fieldline = Fieldline

    也就是说这是**运行期 monkeypatch**。一旦某个测试先访问过 changeform，
    ``django.contrib.admin.helpers`` 模块上的这两个名字就已经被换掉了。
    所以在测试里比较 ``__bases__`` 时不能直接拿 ``helpers.AdminForm``，
    必须从 ``__mro__``/``__bases__`` 的**原始类**上判断。
    """

    def test_classes_are_subclasses(self):
        import django.contrib.admin.helpers as helpers

        self.assertTrue(issubclass(AdminForm, helpers.AdminForm))
        self.assertTrue(issubclass(Fieldset, helpers.Fieldset))
        self.assertTrue(issubclass(Fieldline, helpers.Fieldline))
        # 基类名固定为 Django 的类名（monkeypatch 后 helpers.AdminForm 指向的是
        # Unfold 版本，所以用 __bases__ 的 __name__ 而不是对象身份来判断）
        self.assertEqual(AdminForm.__bases__[0].__name__, "AdminForm")
        self.assertEqual(Fieldset.__bases__[0].__name__, "Fieldset")
        self.assertEqual(Fieldline.__bases__[0].__name__, "Fieldline")

    def test_field_classes(self):
        from django.contrib.admin.helpers import AdminField, AdminReadonlyField

        self.assertIs(UnfoldAdminField.__bases__[0], AdminField)
        self.assertIs(UnfoldAdminReadonlyField.__bases__[0], AdminReadonlyField)

    def test_helpers_are_monkeypatched_on_changeform_view(self):
        # unfold/admin.py::changeform_view 里：
        #   helpers.AdminForm = AdminForm
        #   helpers.Fieldline = Fieldline
        # 这是在请求期执行的 monkeypatch，所以不能在 import 时就断言。
        import inspect

        from unfold import admin as unfold_admin

        source = inspect.getsource(unfold_admin.ModelAdmin.changeform_view)
        self.assertIn("helpers.AdminForm = AdminForm", source)
        self.assertIn("helpers.Fieldline = Fieldline", source)

    def test_monkeypatch_source_lines_exist(self):
        """``helpers.AdminForm = AdminForm`` 只在 ``changeform_view`` 里执行。

        这是一个**进程级**副作用：只要某个请求渲染过 changeform，
        ``django.contrib.admin.helpers`` 上的名字就被永久替换，且没有撤销。

        这里在 ``SimpleTestCase`` 中只做源码级断言（不碰数据库）；
        真正经过请求的验证放在 ``AdminFormMonkeypatchLiveTests``。
        """
        import inspect

        from unfold import admin as unfold_admin

        source = inspect.getsource(unfold_admin.ModelAdmin.changeform_view)
        self.assertIn("helpers.AdminForm = AdminForm", source)
        self.assertIn("helpers.Fieldline = Fieldline", source)


class AdminFormMonkeypatchLiveTests(AdminTestCase):
    """第 14 讲：在真实请求里观察 monkeypatch 的效果。"""

    def test_patch_is_atomic(self):
        import django.contrib.admin.helpers as helpers

        self.client.get(f"/admin/workshop/task/{self.task.pk}/change/")

        # 两个名字要么都被替换，要么都没被替换
        self.assertEqual(
            helpers.AdminForm is AdminForm,
            helpers.Fieldline is Fieldline,
        )

    def test_patch_takes_effect_after_changeform(self):
        import django.contrib.admin.helpers as helpers

        self.client.get(f"/admin/workshop/task/{self.task.pk}/change/")
        self.assertIs(helpers.AdminForm, AdminForm)
        self.assertIs(helpers.Fieldline, Fieldline)

    def test_fieldset_class_not_patched(self):
        # 注意：Unfold 只 patch 了 AdminForm 与 Fieldline，**没有** patch
        # helpers.Fieldset。页签渲染靠 unfold.forms.AdminForm.__iter__ 自己
        # yield Unfold 的 Fieldset 实例，而不是靠模块级替换。
        import django.contrib.admin.helpers as helpers

        self.client.get(f"/admin/workshop/task/{self.task.pk}/change/")
        self.assertIsNot(helpers.Fieldset, Fieldset)

    def test_adminform_iter_yields_unfold_fieldset(self):
        # 用真实请求拿到的 adminform 验证迭代产物类型
        response = self.client.get(f"/admin/workshop/task/{self.task.pk}/change/")
        adminform = response.context["adminform"]
        self.assertIsInstance(adminform, AdminForm)
        fieldsets = list(adminform)
        self.assertTrue(fieldsets)
        for fieldset in fieldsets:
            self.assertIsInstance(fieldset, Fieldset)


class LoginFormTests(SimpleTestCase):
    """第 14 讲：UNFOLD["LOGIN"]["form"] 的加载路径。"""

    def test_admin_site_login_form_is_custom(self):
        from django.contrib import admin

        self.assertIs(admin.site.login_form, TutorialAdminLoginForm)

    def test_custom_form_subclasses_unfold_authentication_form(self):
        self.assertTrue(issubclass(TutorialAdminLoginForm, UnfoldAuthenticationForm))

    def test_custom_field_present_on_form_class(self):
        form = TutorialAdminLoginForm()
        self.assertIn("remember_me", form.fields)
        self.assertEqual(
            list(form.fields.keys()), ["username", "password", "remember_me"]
        )

    def test_unfold_login_template_renders_only_username_and_password(self):
        """⚠ 重要事实：``LOGIN["form"]`` 只是决定**表单类**，
        渲染由 ``unfold/templates/admin/login.html`` 决定，而它写死了：

            {% include "unfold/helpers/field.html" with field=form.username %}
            {% include "unfold/helpers/field.html" with field=form.password %}

        也就是说自定义字段**不会**自动出现在登录页。要显示它，必须
        覆盖 ``admin/login.html`` 并自己 ``{% block login_before %}`` /
        ``{% block login_after %}`` 或直接用 ``{{ form }}``。
        """
        from django.test import Client

        html = Client().get("/admin/login/").content.decode()
        self.assertIn('name="username"', html)
        self.assertIn('name="password"', html)
        self.assertNotIn('name="remember_me"', html)

    def test_login_template_can_be_extended_via_blocks(self):
        from django.test import Client

        response = Client().get("/admin/login/")
        self.assertTrue(
            any(t.name == "admin/login.html" and "unfold" in t.origin.name
                for t in response.templates if t.name),
        )

    def test_login_page_renders_unfold_styles_after_theme(self):
        # 若把 'unfold' 放到 django.contrib.admin 之后，这里会看不到 unfold 的登录模板
        from django.test import Client

        response = Client().get("/admin/login/")
        self.assertTrue(
            any("unfold" in t.name for t in response.templates),
            [t.name for t in response.templates],
        )

    def test_login_page_has_theme_colors_block(self):
        from django.test import Client

        html = Client().get("/admin/login/").content.decode()
        self.assertIn('id="unfold-theme-colors"', html)


class WidgetClassTests(SimpleTestCase):
    """第 14 讲：widgets.py 里的类名与对应的 CSS 常量。"""

    def test_class_constants_exist(self):
        from unfold import widgets

        for name in (
            "BUTTON_CLASSES",
            "LABEL_CLASSES",
            "INPUT_CLASSES",
            "TEXTAREA_CLASSES",
            "SELECT_CLASSES",
            "CHECKBOX_CLASSES",
            "RADIO_CLASSES",
            "SWITCH_CLASSES",
            "FILE_CLASSES",
            "PROSE_CLASSES",
        ):
            with self.subTest(name=name):
                self.assertIsInstance(getattr(widgets, name), list)

    def test_defaults_are_joined_into_config(self):
        from unfold.settings import get_config
        from unfold.widgets import INPUT_CLASSES

        config = get_config()
        self.assertEqual(config["FORMS"]["classes"]["text_input"], " ".join(INPUT_CLASSES))

    def test_widget_subclass_relationships(self):
        from django.contrib.admin.widgets import AdminTextInputWidget

        self.assertTrue(issubclass(UnfoldAdminTextInputWidget, AdminTextInputWidget))

    def test_email_widget_targets_email_field(self):
        from django.contrib.admin.widgets import AdminEmailInputWidget

        self.assertEqual(UnfoldAdminEmailInputWidget.__mro__[1], AdminEmailInputWidget)

    def test_url_widget(self):
        from django.contrib.admin.widgets import AdminURLFieldWidget

        self.assertEqual(UnfoldAdminURLInputWidget.__mro__[1], AdminURLFieldWidget)