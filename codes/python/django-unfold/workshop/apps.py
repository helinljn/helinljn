from django.apps import AppConfig


class WorkshopConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "workshop"
    verbose_name = "教程工坊"

    def ready(self):
        # 第 19 讲 4.4 节：自定义组件必须在**模板渲染前**完成注册。
        #
        # 为什么放这里而不是在模板里 import：
        #   `{% component ... component_class="TaskKpiComponent" %}` 只是把类名
        #   当字符串传给 ComponentRegistry.create_instance()，模板层**无法**
        #   导入 Python 模块。所以必须有人先 import 一次 workshop.components，
        #   让 @register_component 装饰器跑起来。
        #
        # 为什么不在 views.py / admin.py 里 import：
        #   ready() 在 django.setup() 阶段执行，早于任何请求，且只执行一次；
        #   放这里能保证所有入口（admin、自定义页、测试）都能拿到组件。
        #
        # 注意：ready() 里不要访问数据库或模型（App registry 可能还没就绪），
        # 单纯 import 一个只定义类的模块是安全的。
        from . import components  # noqa: F401
