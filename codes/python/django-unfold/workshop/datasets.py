"""Datasets：把一张可搜索、可分页、可批量操作的表嵌进 changeform（第 18 讲）。

原理链路：

    ModelAdmin.change_form_datasets = (MyDataset,)
        ↓  unfold/mixins/dataset_model_admin.py::changeform_view
    MyDataset(request=..., extra_context={"object": object_id})
        ↓  unfold/datasets.py::BaseDataset
    MyDataset.cl → DatasetChangeList  （unfold/views.py）
        ↓  DatasetChangeList.__init__ 设置自己的搜索/翻页参数名
    {model}_q=... & {model}_p=...    ← 与主 changelist 的 ?q= 完全隔离

两个「不生效」的坑（第 18 讲专门讲）：

1. Dataset 的搜索/翻页参数名是 ``<model_name>-q`` / ``<model_name>-p``
   （带连字符），DatasetValueMixin 会用它们，**不是** ``?q=``。
2. Dataset 里的行**不会**自动应用主对象的过滤条件。你想让它只显示
   “本项目的任务”，必须在 ``get_queryset`` 或自定义 ModelAdmin 里自己加条件。
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.db.models import Count
from django.http import HttpRequest

from unfold.datasets import BaseDataset
from unfold.admin import ModelAdmin

from .models import Project, Task, WeeklyReport


class ProjectTaskAdmin(ModelAdmin):
    """Dataset 内部使用的“精简版” ModelAdmin。

    Dataset 会自己 new 一个 ModelAdmin 实例（``BaseDataset.__init__`` 里
    ``self.model_admin(model=..., admin_site=admin.site)``），所以这里的配置
    决定 dataset 表格长什么样。
    """

    list_display = ("title", "owner", "priority", "is_done", "due_date")
    search_fields = ("title", "owner__username")
    list_per_page = 5
    # Dataset 不支持 filters（DatasetChangeList.get_filters 直接返回空），
    # 写了也不会渲染，这里留空以对照讲义。
    list_filter = ()


class ProjectTaskDataset(BaseDataset):
    """挂在 Project 详情页下方：全部任务，可搜索。"""

    model = Task
    model_admin = ProjectTaskAdmin
    title = "全部任务（数据集合）"
    tab = False


class ProjectReportAdmin(ModelAdmin):
    list_display = ("week_start", "summary")
    search_fields = ("summary",)
    list_per_page = 5


class ProjectReportDataset(BaseDataset):
    """挂在 Task 详情页下方：周报列表。"""

    model = WeeklyReport
    model_admin = ProjectReportAdmin
    title = "周报（数据集合）"
    tab = True