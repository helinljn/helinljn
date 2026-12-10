"""URL 配置。

第 01 讲会指出：接入 Unfold **不需要**修改 ``admin.site.urls`` 这一行。
``unfold.apps.DefaultAppConfig.ready()`` 已经把模块级的 ``admin.site``
和 ``admin.sites.site`` 换成了 ``unfold.sites.UnfoldAdminSite`` 实例。

本工程是**纯后台演示**，没有前台页面：
根路径 ``/`` 直接 302 到 ``/admin/``，用 ``RedirectView`` + ``pattern_name``
而不是硬编码字符串，这样即使将来把 admin 挂到别的前缀下也不用改这里。
"""

from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    # 根路径重定向到后台首页。
    # 用 pattern_name="admin:index" 而不是 url="/admin/"：
    # 反查能保证改前缀时这里自动跟着变。
    # permanent=False（302）：开发期不要用 301，否则浏览器会长期缓存，
    # 以后真要加前台首页时会很难排查。
    path(
        "",
        RedirectView.as_view(pattern_name="admin:index", permanent=False),
        name="index",
    ),
    path("admin/", admin.site.urls),
    path("accounts/", include("django.contrib.auth.urls")),
]