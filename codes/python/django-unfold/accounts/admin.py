"""账户应用：把 Django 自带的 User / Group 换成 Unfold 版本的后台。

这是 Unfold 官方 FAQ 里的必踩点（"User forms are not rendered properly"）：

1. ``django.contrib.auth`` 默认注册的 ``UserAdmin`` 用的是 Django 原生表单，
   它们不会套上 Unfold 的 widget 类，页面会显示成「未样式化」。
2. 解决方式是 **先 unregister、再用 Unfold 的 ModelAdmin + 三个表单重新注册**。
3. 三个表单缺一不可：
   - ``form``              编辑页的 ``UserChangeForm``
   - ``add_form``          新增页的 ``UserCreationForm``
   - ``change_password_form``  改密码页的 ``AdminPasswordChangeForm``

[讲 14] 会逐行解释这三个表单在 ``unfold/forms.py`` 里改了什么。
"""

from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, User

from unfold.admin import ModelAdmin
from unfold.forms import (
    AdminPasswordChangeForm,
    UserChangeForm,
    UserCreationForm,
)

admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass