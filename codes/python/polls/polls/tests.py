"""管理后台功能的回归测试。"""

import datetime
import csv
from io import StringIO

from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Choice, Question


class AdminFixtures(TestCase):
    def setUp(self):
        self.superuser = User.objects.create_superuser("admin", "admin@example.com", "pass12345")
        self.staff = User.objects.create_user("staff", "staff@example.com", "pass12345", is_staff=True)
        self.client.force_login(self.superuser)
        now = timezone.now()
        self.q1 = Question.objects.create(question_text="你喜欢的颜色？", pub_date=now - datetime.timedelta(hours=2))
        self.q2 = Question.objects.create(question_text="今天的午餐？", pub_date=now - datetime.timedelta(days=5))
        self.c1 = Choice.objects.create(question=self.q1, choice_text="蓝色", votes=6)
        self.c2 = Choice.objects.create(question=self.q1, choice_text="红色", votes=4)
        self.c3 = Choice.objects.create(question=self.q2, choice_text="面食", votes=0)


class AdminRegistrationAndAccessTests(AdminFixtures):
    def test_models_are_registered_and_site_branding_is_set(self):
        self.assertIn(Question, admin.site._registry)
        self.assertIn(Choice, admin.site._registry)
        self.assertEqual(admin.site.site_header, "投票系统管理后台")

    def test_anonymous_user_is_redirected_to_login(self):
        self.client.logout()
        url = reverse("admin:polls_question_report_index")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_staff_without_view_permission_is_forbidden(self):
        self.client.force_login(self.staff)
        for name in ("admin:polls_question_report_index", "admin:polls_question_export_all"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("admin:polls_question_report", args=[self.q1.pk])).status_code, 403
        )
        self.assertEqual(
            self.client.get(reverse("admin:polls_question_export", args=[self.q1.pk])).status_code, 403
        )

    def test_staff_with_view_permission_can_read_reports(self):
        self.staff.user_permissions.add(Permission.objects.get(codename="view_question"))
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("admin:polls_question_report_index")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("admin:polls_question_report", args=[self.q1.pk])).status_code, 200
        )


class QuestionAdminTests(AdminFixtures):
    def test_changelist_shows_aggregates_and_report_links(self):
        response = self.client.get(reverse("admin:polls_question_changelist"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "总票数")
        self.assertContains(response, "投票结果总览")
        self.assertContains(response, reverse("admin:polls_question_report", args=[self.q1.pk]))
        self.assertEqual(response.context["cl"].result_list[0].total_votes_sum, 10)

    def test_search_by_choice_text(self):
        response = self.client.get(reverse("admin:polls_question_changelist"), {"q": "蓝色"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["cl"].result_list), [self.q1])
        # 按选项搜索时，总票数仍应为该问题全部选项之和（10），而不是仅匹配项的 6
        self.assertEqual(response.context["cl"].result_list[0].total_votes_sum, 10)
        self.assertEqual(response.context["cl"].result_list[0].choices_count, 2)

    def test_sort_by_annotated_columns(self):
        url = reverse("admin:polls_question_changelist")
        response = self.client.get(url, {"o": "-4"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([q.pk for q in response.context["cl"].result_list], [self.q1.pk, self.q2.pk])
        self.assertEqual(response.context["cl"].result_list[0].total_votes_sum, 10)
        response = self.client.get(url, {"o": "-5"})
        self.assertEqual([q.pk for q in response.context["cl"].result_list], [self.q1.pk, self.q2.pk])

    def test_add_question_with_inline_choices(self):
        data = {
            "question_text": "新调研问题",
            "pub_date_0": "2026-12-29",
            "pub_date_1": "10:00:00",
            "choice_set-TOTAL_FORMS": "2",
            "choice_set-INITIAL_FORMS": "0",
            "choice_set-MIN_NUM_FORMS": "0",
            "choice_set-MAX_NUM_FORMS": "1000",
            "choice_set-0-choice_text": "选项A",
            "choice_set-0-votes": "0",
            "choice_set-0-id": "",
            "choice_set-0-question": "",
            "choice_set-1-choice_text": "选项B",
            "choice_set-1-votes": "0",
            "choice_set-1-id": "",
            "choice_set-1-question": "",
            "_save": "保存",
        }
        response = self.client.post(reverse("admin:polls_question_add"), data)
        self.assertEqual(response.status_code, 302)
        question = Question.objects.get(question_text="新调研问题")
        self.assertEqual(question.choice_set.count(), 2)

    def test_export_action_and_reset_votes_action(self):
        response = self.client.post(
            reverse("admin:polls_question_changelist"),
            {"action": "export_results_csv", "_selected_action": [str(self.q1.pk)]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        text = response.content.decode("utf-8-sig")
        self.assertIn("蓝色,6,10,60.00", text.replace('"', ""))

        response = self.client.post(
            reverse("admin:polls_question_changelist"),
            {"action": "reset_votes", "_selected_action": [str(self.q1.pk)]},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Choice.objects.filter(question=self.q1).aggregate(total=Sum("votes"))["total"], 0
        )

    def test_reset_votes_requires_change_choice_permission(self):
        self.staff.user_permissions.add(Permission.objects.get(codename="view_question"))
        self.client.force_login(self.staff)
        response = self.client.post(
            reverse("admin:polls_question_changelist"),
            {"action": "reset_votes", "_selected_action": [str(self.q1.pk)]},
        )
        self.assertEqual(response.status_code, 403)
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.votes, 6)


class ChoiceAdminTests(AdminFixtures):
    def test_changelist_shows_vote_share(self):
        response = self.client.get(reverse("admin:polls_choice_changelist"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "得票率")
        self.assertContains(response, "60.0%")

    def test_choice_crud(self):
        add_url = reverse("admin:polls_choice_add")
        response = self.client.post(add_url, {
            "question": self.q1.pk,
            "choice_text": "绿色",
            "votes": "2",
            "_save": "保存",
        })
        self.assertEqual(response.status_code, 302)
        choice = Choice.objects.get(choice_text="绿色")
        self.assertEqual(choice.votes, 2)

        change_url = reverse("admin:polls_choice_change", args=[choice.pk])
        response = self.client.post(change_url, {
            "question": self.q1.pk,
            "choice_text": "绿色（改）",
            "votes": "3",
            "_save": "保存",
        })
        self.assertEqual(response.status_code, 302)
        choice.refresh_from_db()
        self.assertEqual((choice.choice_text, choice.votes), ("绿色（改）", 3))

        delete_url = reverse("admin:polls_choice_delete", args=[choice.pk])
        response = self.client.post(delete_url, {"post": "yes"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Choice.objects.filter(pk=choice.pk).exists())


class ReportAndExportTests(AdminFixtures):
    def test_overall_report(self):
        response = self.client.get(reverse("admin:polls_question_report_index"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "投票结果总览")
        self.assertContains(response, "累计票数")
        self.assertContains(response, "蓝色")
        self.assertEqual(response.context["summary"][2]["value"], 10)

    def test_question_report(self):
        response = self.client.get(reverse("admin:polls_question_report", args=[self.q1.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "60.0%")
        self.assertContains(response, "40.0%")
        self.assertEqual(response.context["stats"]["total_votes"], 10)
        self.assertEqual(response.context["stats"]["leader"]["choice_text"], "蓝色")
        self.assertEqual(response.context["stats"]["rows"][0]["share"], 60.0)

    def test_question_report_without_votes(self):
        response = self.client.get(reverse("admin:polls_question_report", args=[self.q2.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "暂无投票")
        self.assertIsNone(response.context["stats"]["leader"])

    def test_export_all_csv(self):
        response = self.client.get(reverse("admin:polls_question_export_all"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        content = response.content.decode("utf-8-sig")
        rows = list(csv.reader(StringIO(content)))
        self.assertEqual(rows[0][0], "问题ID")
        self.assertEqual(len(rows), 4)  # 表头 + 3 个选项
        header = rows[0]
        blue_row = next(row for row in rows[1:] if row[header.index("选项")] == "蓝色")
        self.assertEqual(blue_row[header.index("票数")], "6")
        self.assertEqual(blue_row[header.index("问题总票数")], "10")
        self.assertEqual(blue_row[header.index("得票率(%)")], "60.00")

    def test_export_single_question_csv(self):
        response = self.client.get(reverse("admin:polls_question_export", args=[self.q2.pk]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8-sig")
        self.assertIn("今天的午餐？", content)
        self.assertNotIn("你喜欢的颜色？", content)
