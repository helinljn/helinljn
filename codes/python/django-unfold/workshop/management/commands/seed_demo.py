"""管理命令：生成演示数据。

第 10/11/17/18 讲的实验都需要「有数据」的库。用这个命令一次性铺满，
避免手工点几十次。

    python manage.py seed_demo
    python manage.py seed_demo --tasks 60 --wipe

命令只操作 workshop 的五张表；如果数据库里还没有任何用户，会创建一个
``demo/demo12345`` 用户并授予 workshop + auth 的只读（view）权限；
如果 demo 已存在，则只补权限。

默认是**幂等**的：检测到已有任务时直接跳过，不会重复生成。
需要重建数据时显式加 ``--wipe``。
"""

from __future__ import annotations

import random
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from workshop.models import Comment, Priority, Project, ProjectStatus, Tag, Task, WeeklyReport


PROJECT_NAMES = [
    ("PROJ-001", "玩家登录系统重构"),
    ("PROJ-002", "商城促销模块"),
    ("PROJ-003", "反作弊风控平台"),
    ("PROJ-004", "跨服战匹配优化"),
    ("PROJ-005", "客服工单系统"),
    ("PROJ-006", "数据报表中台"),
]

TAG_NAMES = [
    "后端",
    "前端",
    "运维",
    "风控",
    "数据",
    "紧急",
    "技术债",
    "跨部门",
]

TASK_TITLES = [
    "补齐接口参数校验",
    "迁移历史订单表",
    "优化首页加载耗时",
    "补充告警阈值配置",
    "修复跨服匹配超时",
    "重构权限中间件",
    "接入新的日志采集",
    "梳理灰度发布流程",
    "编写压测脚本",
    "清理废弃配置项",
    "补单元测试覆盖率",
    "处理线上工单积压",
]

COMMENT_BODIES = [
    "已复现，正在定位。",
    "依赖上游接口，先挂着。",
    "方案已评审，进入开发。",
    "需要产品再确认一次。",
    "已上线灰度，观察 24 小时。",
    "这块文档需要同步更新。",
]


class Command(BaseCommand):
    help = "生成 unfold 教程用的演示数据"

    def add_arguments(self, parser):
        parser.add_argument("--tasks", type=int, default=40, help="任务数量，默认 40")
        parser.add_argument("--projects", type=int, default=6, help="项目数量，默认 6")
        parser.add_argument(
            "--wipe", action="store_true", help="先清空 workshop 五张表的全部数据"
        )
        parser.add_argument("--seed", type=int, default=20260101, help="随机种子")

    @transaction.atomic
    def handle(self, *args, **options):
        random.seed(options["seed"])
        User = get_user_model()

        if options["wipe"]:
            Comment.objects.all().delete()
            WeeklyReport.objects.all().delete()
            Task.objects.all().delete()
            Project.objects.all().delete()
            Tag.objects.all().delete()
            self.stdout.write(self.style.WARNING("已清空 workshop 数据"))

        # 负责人：优先复用已有超管，否则建一个 demo 用户。
        users = list(User.objects.filter(is_active=True)[:5])
        if not users:
            demo = User.objects.create_user(
                username="demo", password="demo12345", is_staff=True
            )
            users = [demo]
            self.stdout.write(self.style.WARNING("未找到现有用户，已创建 demo/demo12345"))

        # README 承诺 demo 是「只读」：给它 view 权限，但不给 add/change/delete。
        demo_user = User.objects.filter(username="demo", is_active=True).first()
        if demo_user is not None:
            permissions = Permission.objects.filter(
                content_type__app_label__in=("workshop", "auth"),
                codename__in=(
                    "view_project",
                    "view_task",
                    "view_comment",
                    "view_tag",
                    "view_weeklyreport",
                    "view_user",
                    "view_group",
                ),
            )
            demo_user.user_permissions.add(*permissions)

        # 默认幂等：有数据就跳过，避免重复执行把任务/评论翻倍。
        if not options["wipe"] and Task.objects.exists():
            self.stdout.write(
                self.style.WARNING(
                    "检测到已有任务数据，已跳过生成；如需重建请加 --wipe"
                )
            )
            return

        tags = []
        for name in TAG_NAMES:
            tag, _ = Tag.objects.get_or_create(
                name=name, defaults={"description": f"{name}方向的标签"}
            )
            tags.append(tag)

        project_count = min(options["projects"], len(PROJECT_NAMES))
        projects = []
        today = timezone.localdate()

        for index in range(project_count):
            code, name = PROJECT_NAMES[index]
            project, _ = Project.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "status": random.choice(ProjectStatus.values),
                    "budget": round(random.uniform(10, 300), 2),
                    "progress": random.choice([0, 10, 25, 40, 55, 70, 85, 100]),
                    "start_date": today - timedelta(days=random.randint(1, 200)),
                    "is_archived": random.random() < 0.15,
                    "description": f"{name}的背景说明与验收标准。",
                },
            )
            project.tags.set(random.sample(tags, k=random.randint(0, 3)))
            projects.append(project)

        created_tasks = 0
        for _ in range(options["tasks"]):
            project = random.choice(projects) if projects and random.random() < 0.85 else None
            due = None
            if random.random() < 0.8:
                due = today + timedelta(days=random.randint(-30, 60))

            task = Task.objects.create(
                title=f"{random.choice(TASK_TITLES)} #{random.randint(100, 999)}",
                project=project,
                owner=random.choice(users) if random.random() < 0.9 else None,
                priority=random.choice(Priority.values),
                is_done=random.random() < 0.35,
                due_date=due,
                estimate_hours=random.choice([1, 2, 3, 5, 8, 13, 21]),
                notes="需要跨组协作。" if random.random() < 0.2 else "",
            )
            created_tasks += 1

            for _ in range(random.randint(0, 4)):
                Comment.objects.create(
                    task=task,
                    author=random.choice(users),
                    body=random.choice(COMMENT_BODIES),
                )

        for project in projects:
            for week in range(random.randint(1, 3)):
                WeeklyReport.objects.create(
                    project=project,
                    week_start=today - timedelta(days=7 * week + 1),
                    summary=f"第 {week + 1} 周进展：{random.choice(COMMENT_BODIES)}",
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"完成：{len(projects)} 个项目、{created_tasks} 个任务、"
                f"{Comment.objects.count()} 条评论、{WeeklyReport.objects.count()} 条周报、"
                f"{Tag.objects.count()} 个标签"
            )
        )