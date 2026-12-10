"""共用测试工具。

⚠ 本工程 ``ALLOWED_HOSTS`` 包含 ``testserver``，所以 Client 不需要额外传 host。
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from workshop.models import Comment, Priority, Project, ProjectStatus, Tag, Task


def make_superuser(username: str = "tester") -> "get_user_model()":
    User = get_user_model()
    user, _ = User.objects.get_or_create(
        username=username,
        defaults={"is_staff": True, "is_superuser": True, "email": "t@example.com"},
    )
    user.is_staff = True
    user.is_superuser = True
    user.set_password("tester12345")
    user.save()
    return user


class AdminTestCase(TestCase):
    """所有 admin 测试的基类：建数据 + 登录超管。"""

    @classmethod
    def setUpTestData(cls):
        cls.user = make_superuser()
        cls.tag = Tag.objects.create(name="后端", description="服务端")
        cls.project = Project.objects.create(
            code="P-001",
            name="示例项目",
            status=ProjectStatus.ACTIVE,
            budget="12.50",
            progress=40,
        )
        cls.project.tags.add(cls.tag)
        cls.task = Task.objects.create(
            title="示例任务",
            project=cls.project,
            owner=cls.user,
            priority=Priority.HIGH,
            due_date=timezone.localdate(),
            estimate_hours=5,
        )
        Comment.objects.create(task=cls.task, author=cls.user, body="第一条评论")

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.user)

    def get_html(self, url: str) -> str:
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, f"{url} 返回 {response.status_code}")
        return response.content.decode("utf-8")

    def assertInHtml(self, needle: str, haystack: str, msg: str = ""):
        self.assertIn(needle, haystack, msg or f"页面中找不到 {needle!r}")