from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .forms import TaskForm
from .models import Project, Task



class TaskModelTests(TestCase):
    def test_task_defaults_to_not_done(self):
        task = Task.objects.create(title="测试任务")
        self.assertFalse(task.is_done)


class TaskViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="member",
            password="test-password-123",
        )

    def test_anonymous_user_cannot_open_task_create(self):
        response = self.client.get(reverse("task_create"))
        expected_url = (f"{reverse('login')}?next={reverse('task_create')}")
        self.assertRedirects(response, expected_url)

    def test_logged_in_user_can_create_task(self):
        self.client.login(
            username="member",
            password="test-password-123",
        )

        response = self.client.post(
            reverse("task_create"),
            {"title": "自动化创建的任务"},
        )

        self.assertRedirects(response, reverse("task_list"))

        task = Task.objects.get(title="自动化创建的任务")
        self.assertEqual(task.owner, self.user)

    def test_user_cannot_edit_other_users_task(self):
        other_user = get_user_model().objects.create_user(
            username="other",
            password="test-password-123",
        )
        task = Task.objects.create(
            title="其他用户的任务",
            owner=other_user,
        )

        self.client.login(
            username="member",
            password="test-password-123",
        )

        response = self.client.get(
            reverse("task_update", args=[task.id])
        )

        self.assertEqual(response.status_code, 404)

    def test_user_can_update_own_task(self):
        task = Task.objects.create(
            title="原始标题",
            owner=self.user,
        )

        self.client.login(
            username="member",
            password="test-password-123",
        )

        response = self.client.post(
            reverse("task_update", args=[task.id]),
            {
                "title": "修改后的标题",
                "is_done": "on",
            },
        )

        self.assertRedirects(
            response,
            reverse("task_detail", args=[task.id]),
        )

        task.refresh_from_db()
        self.assertEqual(task.title, "修改后的标题")
        self.assertTrue(task.is_done)
        self.assertEqual(Task.objects.count(), 1)

    def test_delete_only_happens_with_post(self):
        task = Task.objects.create(
            title="准备删除的任务",
            owner=self.user,
        )

        self.client.login(
            username="member",
            password="test-password-123",
        )

        response = self.client.get(
            reverse("task_delete", args=[task.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Task.objects.filter(id=task.id).exists()
        )

        response = self.client.post(
            reverse("task_delete", args=[task.id])
        )

        self.assertRedirects(response, reverse("task_list"))
        self.assertFalse(
            Task.objects.filter(id=task.id).exists()
        )

    def test_mine_filter_only_returns_current_users_tasks(self):
        own_task = Task.objects.create(
            title="我的任务",
            owner=self.user,
        )

        other_user = get_user_model().objects.create_user(
            username="other",
            password="test-password-123",
        )
        other_task = Task.objects.create(
            title="他人的任务",
            owner=other_user,
        )

        self.client.login(
            username="member",
            password="test-password-123",
        )

        response = self.client.get(
            reverse("task_list"),
            {"mine": "1"},
        )

        tasks = response.context["tasks"]
        self.assertIn(own_task, tasks)
        self.assertNotIn(other_task, tasks)


class TaskFormTests(TestCase):
    def test_title_must_have_at_least_three_characters(self):
        form = TaskForm(data={"title": "ab"})

        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)
        self.assertIn(
            "任务标题至少需要 3 个字符。",
            form.errors["title"],
        )

    def test_three_character_title_is_valid(self):
        form = TaskForm(data={"title": "abc"})

        self.assertTrue(form.is_valid(), form.errors)


class TaskListTests(TestCase):
    def test_task_list_paginates_by_two(self):
        for index in range(3):
            Task.objects.create(title=f"分页任务{index}")

        first_page = self.client.get(
            reverse("task_list"),
            {"page": 1},
        )
        second_page = self.client.get(
            reverse("task_list"),
            {"page": 2},
        )

        self.assertEqual(len(first_page.context["tasks"]), 2)
        self.assertEqual(len(second_page.context["tasks"]), 1)

    def test_task_list_filters_by_status(self):
        Task.objects.create(title="已完成任务", is_done=True)
        Task.objects.create(title="未完成任务", is_done=False)

        response = self.client.get(
            reverse("task_list"),
            {"status": "done"},
        )

        titles = [
            task.title
            for task in response.context["tasks"]
        ]
        self.assertEqual(titles, ["已完成任务"])


class ProjectViewTests(TestCase):
    def setUp(self):
        self.project = Project.objects.create(name="测试项目")

    def test_project_list_includes_task_count(self):
        Task.objects.create(
            title="任务一",
            project=self.project,
        )
        Task.objects.create(
            title="任务二",
            project=self.project,
        )

        response = self.client.get(reverse("project_list"))
        project = response.context["projects"].get(
            id=self.project.id
        )

        self.assertEqual(project.task_count, 2)

    def test_project_detail_only_contains_current_project_tasks(self):
        own_task = Task.objects.create(
            title="当前项目任务",
            project=self.project,
        )

        other_project = Project.objects.create(name="其他项目")
        other_task = Task.objects.create(
            title="其他项目任务",
            project=other_project,
        )

        response = self.client.get(
            reverse("project_detail", args=[self.project.id])
        )

        self.assertIn(own_task, response.context["tasks"])
        self.assertNotIn(other_task, response.context["tasks"])
