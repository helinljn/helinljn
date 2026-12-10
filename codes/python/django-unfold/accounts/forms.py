"""自定义后台登录表单。

``UNFOLD["LOGIN"]["form"]`` 接受点分路径字符串。``UnfoldAdminSite.__init__``
在**进程启动时**读取它一次（见 ``unfold/sites.py``），因此：

- 修改这个类 → 重启 runserver 后生效；
- 用 ``override_settings(UNFOLD=...)`` 在测试里改 ``LOGIN.form`` **不会**生效，
  因为 ``admin.site`` 早已实例化。

第 03 讲会把这个「配置读取时机」差异作为一个专门实验。
"""

from django import forms
from django.utils.translation import gettext_lazy as _

from unfold.forms import AuthenticationForm


class TutorialAdminLoginForm(AuthenticationForm):
    """在 Unfold 默认登录表单上加一个「记住我」字段。

    注意：这里的 ``remember_me`` 只是一个 UI 演示字段，本教程**不**实现
    真实的长会话逻辑——那属于会话配置范畴，不是 Unfold 的职责。
    """

    remember_me = forms.BooleanField(
        label=_("记住我（仅 UI 演示）"),
        required=False,
        initial=False,
        widget=forms.CheckboxInput(
            attrs={"class": "unfold-boolean-checkbox"}
        ),
    )

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        # 把字段挪到密码框后面，避免出现在最上面。
        self.order_fields(["username", "password", "remember_me"])