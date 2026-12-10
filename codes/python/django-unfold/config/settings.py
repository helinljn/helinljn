"""
Django settings for the django-unfold tutorial project.

This project exists to be read next to ``docs/lessons/``.  Every block that is
specific to django-unfold is marked with a ``# [讲 NN]`` comment so that the
matching lesson can point at an exact location in this file.

Environment baseline (verified on this machine):

    Python 3.12.16
    Django 5.2.19
    django-unfold 0.110.1
"""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = "django-insecure-unfold-tutorial-do-not-use-in-production"

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver"]


# ---------------------------------------------------------------------------
# INSTALLED_APPS —— 顺序在这里是语义，不是风格
# [讲 01][讲 02]
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    # `unfold` 必须位于 `django.contrib.admin` 之前。
    # 原因见 docs/lessons/02-...：Django 的模板加载器按 INSTALLED_APPS 顺序
    # 收集各 app 的 templates/ 目录，先出现者先命中。
    "unfold",
    # 三个可选 contrib。它们各自提供「模板 + 表单/过滤器类 + AppConfig.label」，
    # 只在用到对应特性时才需要安装；不装不会报错，但对应类无法使用。
    "unfold.contrib.filters",  # 高级过滤器（第 10、11 讲）
    "unfold.contrib.forms",  # ArrayWidget / WysiwygWidget（第 14 讲）
    "unfold.contrib.inlines",  # NonrelatedStackedInline 等（第 15 讲）
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "workshop",
    "accounts",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_REDIRECT_URL = "admin:index"
LOGOUT_REDIRECT_URL = "admin:login"


# ---------------------------------------------------------------------------
# UNFOLD —— 本教程的主配置样本
# [讲 03] 配置字典与 get_config 的深度合并
# [讲 04] each_context 如何把这里的每一项变成模板变量
# [讲 05] 站点外观 / 主题
# [讲 06] SIDEBAR
# [讲 07] TABS
# [讲 19] DASHBOARD_CALLBACK / SITE_VIEWS / 组件
# ---------------------------------------------------------------------------
from django.templatetags.static import static  # noqa: E402
from django.urls import reverse_lazy  # noqa: E402
from django.utils.translation import gettext_lazy as _  # noqa: E402

UNFOLD = {
    # --- 站点标识 [讲 05] ---------------------------------------------
    "SITE_TITLE": "Unfold 教程后台",
    "SITE_HEADER": "Django Unfold 学习工程",
    "SITE_SUBHEADER": "源码级教程 · 0.110.1",
    "SITE_VERSION": "0.1.0",
    # SITE_URL 决定两个地方：
    #   ① 登录页左上角的 "Return to site" 链接
    #   ② 用户下拉里的 "View site"
    # 本工程没有前台，所以置空 —— 模板里是 {% if site_url %}，
    # 空值会让这两个链接整块不渲染，而不是渲染出一个指向 "/" 的死链。
    "SITE_URL": None,
    # 图标走 Material Symbols 的符号名，避免额外静态资源。
    "SITE_SYMBOL": "school",
    # SITE_ICON / SITE_LOGO 需要本地 svg；本工程不引入二进制资源，
    # 只在讲义中说明写法（见 docs/lessons/05-*.md）。
    "SITE_ICON": None,
    "SITE_LOGO": None,
    "SITE_FAVICONS": [],
    # 顶部下拉菜单
    # 顶部下拉菜单。
    # 本工程是纯后台演示，没有前台页面，所以这里只放后台内部页面与外链。
    "SITE_DROPDOWN": [
        {
            "icon": "monitoring",
            "title": _("统计报表"),
            "link": "/admin/report/",
        },
        {
            "icon": "description",
            "title": _("Django 文档"),
            "link": "https://docs.djangoproject.com/en/5.2/",
        },
    ],
    # --- 按钮开关 [讲 05] ---------------------------------------------
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": True,
    "SHOW_BACK_BUTTON": True,
    "SHOW_LANGUAGES": False,
    "SHOW_UI_WARNINGS": False,
    # --- 主题 [讲 05] -------------------------------------------------
    "THEME": None,  # None 表示交给用户在界面上切换并写入 localStorage
    "BORDER_RADIUS": "6px",
    "COLORS": {
        "primary": {
            # 故意只给 500 和 600，用来演示 get_config 的深度合并：
            # 未覆盖的 50~400、700~950 会保留 CONFIG_DEFAULTS 中的 oklch 值。
            "500": "#4f46e5",
            "600": "#4338ca",
        },
    },
    # --- 加载额外静态资源 [讲 05] -------------------------------------
    "STYLES": [lambda request: static("unfold_tutorial/css/tutorial.css")],
    "SCRIPTS": [],
    # --- 回调 [讲 19] -------------------------------------------------
    "DASHBOARD_CALLBACK": "workshop.dashboard.dashboard_callback",
    "ENVIRONMENT": "workshop.dashboard.environment_callback",
    "ENVIRONMENT_TITLE_PREFIX": "workshop.dashboard.environment_title_prefix",
    "GLOBAL_CALLBACK": "workshop.dashboard.global_callback",
    # --- 登录页 [讲 05] -----------------------------------------------
    "LOGIN": {
        "image": None,
        "redirect_after": lambda request: reverse_lazy("admin:index"),
        "form": "accounts.forms.TutorialAdminLoginForm",
    },
    # --- 侧边栏 [讲 06] -----------------------------------------------
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": True,
        "navigation": [
            {
                "title": _("仪表盘"),
                "separator": True,
                "collapsible": False,
                "items": [
                    {
                        "title": _("首页"),
                        "icon": "dashboard",
                        "link": reverse_lazy("admin:index"),
                    },
                    {
                        "title": _("统计报表"),
                        "icon": "monitoring",
                        "link": reverse_lazy("admin:workshop_report"),
                        # 只对 staff 显示；回调见 workshop/dashboard.py
                        "permission": "workshop.dashboard.report_permission_callback",
                    },
                    {
                        "title": _("待办任务"),
                        "icon": "task_alt",
                        "link": reverse_lazy("admin:workshop_task_changelist"),
                        "badge": "workshop.dashboard.pending_task_badge",
                        "badge_variant": "warning",
                    },
                ],
            },
            {
                "title": _("业务数据"),
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": _("项目"),
                        "icon": "folder",
                        "link": reverse_lazy("admin:workshop_project_changelist"),
                    },
                    {
                        "title": _("任务"),
                        "icon": "checklist",
                        "link": reverse_lazy("admin:workshop_task_changelist"),
                    },
                    {
                        "title": _("评论"),
                        "icon": "comment",
                        "link": reverse_lazy("admin:workshop_comment_changelist"),
                    },
                    {
                        "title": _("标签"),
                        "icon": "label",
                        "link": reverse_lazy("admin:workshop_tag_changelist"),
                    },
                ],
            },
            {
                "title": _("系统"),
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": _("用户"),
                        "icon": "person",
                        "link": reverse_lazy("admin:auth_user_changelist"),
                    },
                    {
                        "title": _("用户组"),
                        "icon": "group",
                        "link": reverse_lazy("admin:auth_group_changelist"),
                    },
                    {
                        "title": _("Django 站点外链"),
                        "icon": "open_in_new",
                        "link": "https://docs.djangoproject.com/en/5.2/ref/contrib/admin/",
                        "link_attrs": {"target": "_blank", "rel": "noopener"},
                    },
                ],
            },
        ],
    },
    # --- 页签 [讲 07] -------------------------------------------------
    # 第一组挂在模型的 changelist 上（models 用 "app_label.modelname"）。
    # 第二组挂在自定义页上（page 等于自定义页的标识）。
    #
    # 注意：这里用 lambda 而不是 `reverse_lazy(...) + "?x=1"`。
    # reverse_lazy 返回的是惰性字符串代理，`+` 会立刻触发反查 —— 而 settings
    # 模块在 apps 就绪之前就被导入，反查会抛 AppRegistryNotReady。
    # 用 lambda 则把求值推迟到 UnfoldAdminSite._get_value 调用时（每个请求）。
    "TABS": [
        {
            "models": ["workshop.task"],
            "items": [
                {
                    "title": _("全部任务"),
                    "link": lambda request: reverse_lazy(
                        "admin:workshop_task_changelist"
                    ),
                },
                {
                    "title": _("已完成"),
                    "link": lambda request: reverse_lazy(
                        "admin:workshop_task_changelist"
                    )
                    + "?is_done__exact=1",
                },
                {
                    "title": _("未完成"),
                    "link": lambda request: reverse_lazy(
                        "admin:workshop_task_changelist"
                    )
                    + "?is_done__exact=0",
                },
                {
                    "title": _("项目"),
                    "link": lambda request: reverse_lazy(
                        "admin:workshop_project_changelist"
                    ),
                },
            ],
        },
        {
            "page": "report",
            "items": [
                {
                    "title": _("概览"),
                    "link": lambda request: reverse_lazy("admin:workshop_report"),
                },
                {
                    "title": _("任务明细"),
                    "link": lambda request: reverse_lazy("admin:workshop_report")
                    + "?section=tasks",
                },
            ],
        },
    ],
    # --- 命令面板 [讲 19] ---------------------------------------------
    "COMMAND": {
        "search_models": True,  # 命令面板里同时搜索模型记录
        "show_history": False,
        "search_callback": None,
    },
    # --- 自定义后台页面 [讲 19] ---------------------------------------
    # (URL 路径, URL 名, 视图点分路径)
    # UnfoldAdminSite._get_extra_urls() 把这三元组拼到 **AdminSite 根路径**下，
    # 也就是 /admin/report/，不是 /admin/<app>/report/。
    # 视图会用 .as_view(admin_site=self) 实例化。
    "SITE_VIEWS": [
        ("report/", "workshop_report", "workshop.site_views.ReportView"),
    ],
    # --- 账户菜单 [讲 06] ---------------------------------------------
    # 侧边栏底部"用户"下拉里的额外链接。
    # 本工程没有前台，所以这里放后台内部页面，而不是指向 "/"。
    #
    # 注意：`ACCOUNT.navigation` 一旦非空，Unfold 的 account_links.html
    # 就**不再**渲染默认的"修改密码"链接（模板里是 if/else）——
    # 所以这里要自己把"修改密码"补回来。
    "ACCOUNT": {
        "navigation": [
            {
                "title": _("统计报表"),
                "link": "/admin/report/",
            },
            {
                "title": _("修改密码"),
                "link": "/admin/password_change/",
            },
        ],
    },
    # --- 语言切换 [讲 05] ---------------------------------------------
    "LANGUAGES": {
        "action": None,
        "navigation": [],
    },
    "LANGUAGE_FLAGS": {},
    # --- 表单样式类 [讲 14] -------------------------------------------
    # 默认值即 CONFIG_DEFAULTS["FORMS"]，这里显式写出来是为了让讲义能指到位置。
    # "FORMS": {"classes": {...}},
}

# 默认值兜底：如果 UNFOLD 未设置任何 FORMS，CONFIG_DEFAULTS 会提供完整一份。