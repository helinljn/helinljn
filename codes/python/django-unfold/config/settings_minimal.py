"""对照组配置：证明「只把 'unfold' 放进 INSTALLED_APPS」就已经生效。

第 01 讲的实验会用它和 ``config.settings`` 对比：

    python manage.py check --settings=config.settings_minimal

它把 ``UNFOLD`` 整个清空，于是所有站点文案、侧边栏、页签、仪表盘回调都走
``unfold.settings.CONFIG_DEFAULTS``，侧边栏退化成 Django 默认的 app_list，
登录页用 ``unfold.forms.AuthenticationForm``。

注意：``config.settings`` 里的 ``SIDEBAR`` 与 ``TABS`` 用 ``reverse_lazy``
反查 ``admin:workshop_report``，而那个 URL 是由 ``UNFOLD["SITE_VIEWS"]``
注册的；minimal 配置下它不存在。

之所以安全，是因为下面这行 ``UNFOLD = {}`` **整体覆盖**了 ``config.settings``
的 ``UNFOLD``（``from .settings import *`` 导入的旧值被替换掉），于是
SIDEBAR.navigation 与 TABS 都退回 ``CONFIG_DEFAULTS`` 的空列表 ——
那些 lazy 反查根本不会被创建，更不会被求值。

（``config/urls.py`` 与本问题无关：它只用 ``RedirectView``，没有 ``reverse_lazy``。）
"""

from .settings import *  # noqa: F403,F401

# 关键差异：不提供任何 UNFOLD 配置。
UNFOLD = {}