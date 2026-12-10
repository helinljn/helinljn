"""主业务应用：教程所有 admin 特性的演示载体。

模块划分与讲义章节一一对应，集中放在单文件里会让讲义引用失效：

    models.py        数据模型（覆盖全部过滤器/装饰器所需的字段类型）
    admin.py          注册入口，只做 register
    admin_layout.py   ProjectAdmin（fieldset tabs / 条件字段 / 注入点 / sections）
    admin_task.py     TaskAdmin（@display / ordering_field / actions）
    admin_filters.py  高级过滤器类的实际用法
    admin_actions.py  dialog 表单与业务实现（四类 @action 的方法本身在 admin_task.py）
    inlines.py        inline 分页、折叠、页签
    sections.py       TableSection / TemplateSection / BaseSection
    datasets.py       BaseDataset 子类
    dashboard.py      DASHBOARD_CALLBACK / ENVIRONMENT / badge / permission 回调
    site_views.py     UnfoldSiteViewMixin 自定义页（/admin/report/）
    forms.py          自定义 ModelForm 与 widget 覆盖
    management/commands/seed_demo.py   演示数据
    tests/            按讲义拆分的断言测试

本工程是**纯后台**项目，没有前台视图：``/`` 由 ``config/urls.py`` 里的
``RedirectView`` 直接 302 到 ``/admin/``。
"""