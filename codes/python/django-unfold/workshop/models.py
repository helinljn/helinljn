"""教程数据模型。

设计原则：**字段类型要覆盖第 10、11 讲列出的每一个过滤器类，以及第 09 讲
``@display`` 装饰器的每一个参数**。所以这里比真实业务多了一些字段。

字段 → 特性的映射见 README 的对照表。
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class ProjectStatus(models.TextChoices):
    PLANNING = "planning", "规划中"
    ACTIVE = "active", "进行中"
    PAUSED = "paused", "已暂停"
    DONE = "done", "已完成"


class Priority(models.TextChoices):
    LOW = "low", "低"
    NORMAL = "normal", "普通"
    HIGH = "high", "高"
    URGENT = "urgent", "紧急"


class Tag(models.Model):
    """给 ``autocomplete_fields`` 和 ManyToMany 控件提供数据源（第 14 讲）。"""

    name = models.CharField("名称", max_length=50, unique=True)
    description = models.CharField("说明", max_length=200, blank=True)

    class Meta:
        verbose_name = "标签"
        verbose_name_plural = "标签"
        ordering = ("name",)

    def __str__(self):
        return self.name


class Project(models.Model):
    name = models.CharField("项目名称", max_length=100)
    code = models.CharField("项目代号", max_length=20, unique=True)
    status = models.CharField(
        "状态",
        max_length=16,
        choices=ProjectStatus.choices,
        default=ProjectStatus.PLANNING,
    )
    budget = models.DecimalField(
        "预算(万)", max_digits=10, decimal_places=2, default=0
    )
    progress = models.PositiveIntegerField("进度 %", default=0)
    start_date = models.DateField("开始日期", default=timezone.localdate)
    is_archived = models.BooleanField("已归档", default=False)
    description = models.TextField("描述", blank=True)
    tags = models.ManyToManyField(Tag, verbose_name="标签", blank=True)

    class Meta:
        verbose_name = "项目"
        verbose_name_plural = "项目"
        ordering = ("-id",)

    def __str__(self):
        return f"{self.code} · {self.name}"

    # 注意：不要定义名为 task_count 的 @property。
    # ProjectAdmin.get_queryset() 会用 annotate(task_count=Count("tasks")) 注入同名属性，
    # 而 Django 的 annotate 通过 setattr 写入实例 —— 类上的同名 property 没有 setter，
    # 会抛 AttributeError: property 'task_count' ... has no setter。
    # 所以这里给属性取一个不会被 annotate 覆盖的名字。
    @property
    def related_task_total(self):
        return self.tasks.count()


class Task(models.Model):
    title = models.CharField("任务标题", max_length=200)
    project = models.ForeignKey(
        Project,
        verbose_name="所属项目",
        on_delete=models.SET_NULL,
        related_name="tasks",
        null=True,
        blank=True,
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="负责人",
        on_delete=models.SET_NULL,
        related_name="owned_tasks",
        null=True,
        blank=True,
    )
    priority = models.CharField(
        "优先级", max_length=16, choices=Priority.choices, default=Priority.NORMAL
    )
    is_done = models.BooleanField("已完成", default=False)
    due_date = models.DateField("截止日期", null=True, blank=True)
    estimate_hours = models.PositiveIntegerField("预估工时", default=0)
    notes = models.TextField("备注", blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "任务"
        verbose_name_plural = "任务"
        ordering = ("-id",)

    def __str__(self):
        return self.title


class Comment(models.Model):
    """用于演示 inline 分页、``list_sections`` 行展开（第 15、17 讲）。"""

    task = models.ForeignKey(
        Task,
        verbose_name="任务",
        on_delete=models.CASCADE,
        related_name="comments",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="作者",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="task_comments",
    )
    body = models.CharField("内容", max_length=500)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "评论"
        verbose_name_plural = "评论"
        ordering = ("-id",)

    def __str__(self):
        return f"#{self.pk} {self.body[:20]}"


class WeeklyReport(models.Model):
    """给 ``change_form_datasets``（第 18 讲）提供第二个数据集合。"""

    project = models.ForeignKey(
        Project,
        verbose_name="项目",
        on_delete=models.CASCADE,
        related_name="reports",
    )
    week_start = models.DateField("周起始")
    summary = models.CharField("摘要", max_length=200, blank=True)

    class Meta:
        verbose_name = "周报"
        verbose_name_plural = "周报"
        ordering = ("-week_start",)

    def __str__(self):
        return f"{self.project.code} {self.week_start}"