"""第 12-13 讲：四类 @action 与 dialog / permissions。

关键事实（来自 unfold/mixins/action_model_admin.py）：

    action_name = f"{app_label}_{model_name}_{方法名}"
    URL 名      = f"{admin_site.name}:{action_name}"   →  "admin:workshop_task_mark_done"
    actions_list/detail/row 会生成 URL
    actions_submit_line 不生成 URL，靠 save_model() 里检查 request.POST 的键
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings
from django.urls import NoReverseMatch, reverse

from unfold.dataclasses import UnfoldAction
from unfold.enums import ActionVariant

from workshop.admin_actions import (
    SAMPLE_DIALOG,
    ReminderDialogForm,
    bulk_mark_done,
    export_selected,
)
from workshop.admin_task import TaskAdmin
from workshop.models import Task

from .base import AdminTestCase


class ActionUrlTests(AdminTestCase):
    """第 12 讲：每类动作生成的 URL 与可达性。"""

    def test_action_name_scheme(self):
        model_admin = self._model_admin()
        action = model_admin.get_unfold_action("mark_done")
        self.assertEqual(action.action_name, "workshop_task_mark_done")

    def test_actions_row_url_reverses_with_object_id(self):
        url = reverse("admin:workshop_task_mark_done", args=[self.task.pk])
        self.assertEqual(url, f"/admin/workshop/task/{self.task.pk}/mark-done/")

    def test_actions_detail_url_reverses(self):
        url = reverse("admin:workshop_task_send_reminder", args=[self.task.pk])
        self.assertEqual(url, f"/admin/workshop/task/{self.task.pk}/send-reminder/")

    def test_actions_list_url_has_no_object_id(self):
        url = reverse("admin:workshop_task_export_selected_unfold")
        self.assertEqual(url, "/admin/workshop/task/export/")

    def test_actions_submit_line_has_no_url(self):
        # 设计如此：submit_line 动作是表单按钮，不是链接
        with self.assertRaises(NoReverseMatch):
            reverse("admin:workshop_task_save_and_notify", args=[self.task.pk])

    def test_url_path_override_takes_effect(self):
        # url_path="mark-done"，而不是方法名 mark_done
        self.assertIn("mark-done", reverse("admin:workshop_task_mark_done", args=[1]))
        self.assertNotIn("mark_done", reverse("admin:workshop_task_mark_done", args=[1]))

    def test_all_action_urls_resolve(self):
        # actions_row / actions_detail 带 object_id
        for name in (
            "admin:workshop_task_mark_done",
            "admin:workshop_task_send_reminder",
            "admin:workshop_task_archive_task",
        ):
            with self.subTest(name=name):
                self.assertTrue(reverse(name, args=[self.task.pk]).startswith("/admin/"))

        # actions_list 不带 object_id
        for name in (
            "admin:workshop_task_export_selected_unfold",
            "admin:workshop_task_bulk_mark_done_unfold",
        ):
            with self.subTest(name=name):
                self.assertTrue(reverse(name).startswith("/admin/"))

    def test_actions_list_url_has_no_object_id_segment(self):
        # 列表级动作的路径里不应出现 <object_id>
        url = reverse("admin:workshop_task_export_selected_unfold")
        self.assertEqual(url, "/admin/workshop/task/export/")

    def _model_admin(self) -> TaskAdmin:
        from django.contrib.admin.sites import site

        return site._registry[Task]


class ActionMetadataTests(AdminTestCase):
    """第 12-13 讲：@action 参数如何进入 UnfoldAction。"""

    def _action(self, name: str) -> UnfoldAction:
        from django.contrib.admin.sites import site

        return site._registry[Task].get_unfold_action(name)

    def test_icon_passthrough(self):
        self.assertEqual(self._action("mark_done").icon, "task_alt")

    def test_variant_passthrough(self):
        self.assertEqual(self._action("mark_done").variant, ActionVariant.SUCCESS)
        self.assertEqual(self._action("archive_task").variant, ActionVariant.DANGER)

    def test_description_from_decorator(self):
        self.assertEqual(self._action("mark_done").description, "标记完成")

    def test_dialog_metadata(self):
        action = self._action("send_reminder")
        self.assertIsNotNone(action.dialog)
        self.assertEqual(action.dialog["form_class"], ReminderDialogForm)
        self.assertEqual(action.dialog["title"], SAMPLE_DIALOG["title"])

    def test_allowed_permissions_recorded(self):
        # @action(permissions=[...]) 存的是传入的那个可迭代对象本身（list），不是 tuple
        self.assertEqual(list(self._action("mark_done").method.allowed_permissions), ["change"])
        self.assertEqual(
            list(self._action("archive_task").method.allowed_permissions), ["delete"]
        )

    def test_no_permissions_when_omitted(self):
        self.assertFalse(hasattr(self._action("save_and_notify").method, "allowed_permissions"))


class ActionNavigationTests(AdminTestCase):
    """第 12 讲：actions_list / actions_detail 支持 dict 结构的「下拉」。"""

    def test_actions_list_builds_dropdown(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/task/")
        request.user = self.user
        model_admin = site._registry[Task]
        nav = model_admin._get_actions_navigation(
            model_admin.actions_list, model_admin.get_actions_list(request)
        )
        self.assertEqual(len(nav), 2)
        dropdown = nav[1]
        self.assertEqual(dropdown["title"], "批量工具")
        self.assertEqual(len(dropdown["items"]), 2)

    def test_actions_detail_dropdown_paths_are_resolved(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/task/1/change/")
        request.user = self.user
        model_admin = site._registry[Task]
        nav = model_admin._get_actions_navigation(
            model_admin.actions_detail,
            model_admin.get_actions_detail(request, self.task.pk),
            self.task.pk,
        )
        dropdown = [item for item in nav if "items" in item][0]
        self.assertIn("/archive/", dropdown["items"][0]["path"])


class ActionExecutionTests(AdminTestCase):
    """第 12 讲：动作真的执行了业务逻辑。"""

    def test_row_action_marks_task_done(self):
        self.assertFalse(self.task.is_done)
        response = self.client.get(
            reverse("admin:workshop_task_mark_done", args=[self.task.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertTrue(self.task.is_done)

    def test_row_action_is_idempotent(self):
        self.task.is_done = True
        self.task.save(update_fields=["is_done"])
        response = self.client.get(
            reverse("admin:workshop_task_mark_done", args=[self.task.pk])
        )
        self.assertEqual(response.status_code, 302)
        messages = [str(m) for m in response.wsgi_request._messages]
        self.assertTrue(any("已经是完成状态" in m for m in messages))

    def test_archive_action_sets_done(self):
        response = self.client.get(
            reverse("admin:workshop_task_archive_task", args=[self.task.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertTrue(self.task.is_done)

    def test_list_action_runs_without_selection(self):
        response = self.client.get(
            reverse("admin:workshop_task_export_selected_unfold")
        )
        self.assertEqual(response.status_code, 302)

    def test_bulk_action_updates_all(self):
        Task.objects.create(title="另一个任务", project=self.project)
        response = self.client.get(
            reverse("admin:workshop_task_bulk_mark_done_unfold")
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Task.objects.filter(is_done=False).count(), 0)

    def test_changelist_renders_action_buttons(self):
        html = self.get_html("/admin/workshop/task/")
        self.assertIn("mark-done", html)
        self.assertIn("批量工具", html)


class DialogTests(AdminTestCase):
    """第 13 讲：dialog 的两段式流程（GET 渲染 → POST 校验 → 执行）。"""

    def test_get_renders_dialog_form(self):
        response = self.client.get(
            reverse("admin:workshop_task_send_reminder", args=[self.task.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("unfold/helpers/dialog.html", [t.name for t in response.templates])
        self.assertIn("delay_days", response.content.decode())
        self.assertIn("_form_submitted", response.content.decode())

    def test_post_with_valid_form_executes(self):
        response = self.client.post(
            reverse("admin:workshop_task_send_reminder", args=[self.task.pk]),
            {"delay_days": 3, "remark": "催一下", "_form_submitted": "on"},
        )
        self.assertEqual(response.status_code, 302)
        messages = [str(m) for m in response.wsgi_request._messages]
        self.assertTrue(any("3 天后发送" in m for m in messages))

    def test_post_with_invalid_form_rerenders_dialog(self):
        response = self.client.post(
            reverse("admin:workshop_task_send_reminder", args=[self.task.pk]),
            {"delay_days": 999, "_form_submitted": "on"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("unfold/helpers/dialog.html", [t.name for t in response.templates])

    def test_missing_hidden_field_blocks_execution(self):
        # BaseDialogForm 的 _form_submitted 是必填的隐藏字段；
        # 少了它表单永远无效 —— 这是自己改用 forms.Form 时的经典坑。
        response = self.client.post(
            reverse("admin:workshop_task_send_reminder", args=[self.task.pk]),
            {"delay_days": 3},
        )
        self.assertEqual(response.status_code, 200)

    def test_dialog_form_carries_request_and_object_id(self):
        from django.test import RequestFactory

        request = RequestFactory().get("/")
        form = ReminderDialogForm(request=request, object_id=42)
        self.assertEqual(form.object_id, 42)
        self.assertIs(form.request, request)


class ActionPermissionTests(AdminTestCase):
    """第 13 讲：没有模型权限的用户看不到动作、也打不开 URL。"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        User = get_user_model()
        cls.nobody = User.objects.create_user(
            username="nobody", password="nobody12345", is_staff=True
        )

    def setUp(self):
        super().setUp()
        self.client.force_login(self.nobody)

    def test_actions_filtered_out_without_change_permission(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/task/")
        request.user = self.nobody
        model_admin = site._registry[Task]
        names = {a.action_name for a in model_admin.get_actions_row(request)}
        self.assertNotIn("workshop_task_mark_done", names)

    def test_url_raises_permission_denied(self):
        response = self.client.get(
            reverse("admin:workshop_task_mark_done", args=[self.task.pk])
        )
        # admin_view 会把非 staff / 无权限的访问重定向到登录或返回 403
        self.assertIn(response.status_code, (302, 403))

    def test_action_checks_registered(self):
        from unfold.checks import UnfoldModelAdminChecks

        self.assertIs(TaskAdmin.checks_class, UnfoldModelAdminChecks)


class NativeActionsTests(AdminTestCase):
    """第 12 讲：Django 原生 action 与 Unfold 动作并存。"""

    def test_native_actions_available(self):
        names = [a.short_description for a in TaskAdmin.actions]
        self.assertIn("批量标记完成", names)
        self.assertIn("导出所选任务", names)

    def test_native_action_registered_as_unfold_action_too(self):
        # actions_list 里手工引用了原生函数名，Unfold 会把它也包成 UnfoldAction
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/workshop/task/")
        request.user = self.user
        model_admin = site._registry[Task]
        names = {a.action_name for a in model_admin.get_actions_list(request)}
        self.assertIn("workshop_task_bulk_mark_done_unfold", names)