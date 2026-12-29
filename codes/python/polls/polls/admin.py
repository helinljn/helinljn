"""投票系统管理后台配置。

遵循官网教程 Part 2 的思路：
- 在 Question 的修改页以 TabularInline 编辑 Choice（extra = 3）
- 列表页展示 was_published_recently、按发布日期过滤与日期层级导航、按问题搜索
- 自定义站点标题（site_header / site_title / index_title）
并在此基础上补充统计报表、CSV 导出与票数重置等运维功能。
"""

import datetime

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from .admin_reports import (
    export_all_results_view,
    export_question_results_view,
    export_results_response,
    overall_report_view,
    question_report_view,
)
from .models import Choice, Question

admin.site.site_header = "投票系统管理后台"
admin.site.site_title = "投票系统后台"
admin.site.index_title = "投票管理"


class ChoiceInline(admin.TabularInline):
    """在问题编辑页内直接增删改投票选项。"""

    model = Choice
    fields = ("choice_text", "votes")
    extra = 3
    verbose_name = "选项"
    verbose_name_plural = "选项"


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = (
        "id", "question_text", "pub_date", "total_votes",
        "choice_count", "was_published_recently", "results_link",
    )
    list_filter = ("pub_date",)
    search_fields = ("question_text", "choice__choice_text")
    date_hierarchy = "pub_date"
    ordering = ("-pub_date", "-id")
    list_per_page = 20
    fieldsets = (
        ("问题信息", {"fields": ("question_text", "pub_date")}),
    )
    inlines = (ChoiceInline,)
    actions = ("export_results_csv", "reset_votes")
    change_list_template = "admin/polls/question/change_list.html"

    def get_queryset(self, request):
        """用相关子查询聚合总票数与选项数：支持排序，且不受后台搜索/过滤的 JOIN 影响。"""
        votes_by_question = (
            Choice.objects.filter(question=OuterRef("pk"))
            .order_by()
            .values("question")
            .annotate(total=Sum("votes"))
            .values("total")
        )
        count_by_question = (
            Choice.objects.filter(question=OuterRef("pk"))
            .order_by()
            .values("question")
            .annotate(count=Count("id"))
            .values("count")
        )
        return super().get_queryset(request).annotate(
            total_votes_sum=Coalesce(Subquery(votes_by_question, output_field=IntegerField()), Value(0)),
            choices_count=Coalesce(Subquery(count_by_question, output_field=IntegerField()), Value(0)),
        )

    @admin.display(description="总票数", ordering="total_votes_sum")
    def total_votes(self, obj):
        return obj.total_votes_sum

    @admin.display(description="选项数", ordering="choices_count")
    def choice_count(self, obj):
        return obj.choices_count

    @admin.display(description="最近发布?", boolean=True, ordering="pub_date")
    def was_published_recently(self, obj):
        # 相比模型方法增加了上界判断，避免未来发布日期被标记为“最近发布”
        now = timezone.now()
        return now - datetime.timedelta(days=1) <= obj.pub_date <= now

    @admin.display(description="投票统计")
    def results_link(self, obj):
        url = reverse("admin:polls_question_report", args=[obj.pk])
        return format_html('<a href="{}">查看统计</a>', url)

    def get_urls(self):
        """自定义报表与导出 URL，置于默认 URL 之前以免被对象详情路由抢占。"""
        custom_urls = [
            path("report/", self.admin_site.admin_view(overall_report_view),
                 name="polls_question_report_index"),
            path("export/", self.admin_site.admin_view(export_all_results_view),
                 name="polls_question_export_all"),
            path("<int:question_id>/report/", self.admin_site.admin_view(question_report_view),
                 name="polls_question_report"),
            path("<int:question_id>/export/", self.admin_site.admin_view(export_question_results_view),
                 name="polls_question_export"),
        ]
        return custom_urls + super().get_urls()

    @admin.action(description="导出所选问题的投票结果 (CSV)")
    def export_results_csv(self, request, queryset):
        return export_results_response(queryset)

    @admin.action(description="重置所选问题的票数")
    def reset_votes(self, request, queryset):
        if not request.user.has_perm("polls.change_choice"):
            raise PermissionDenied
        question_count = queryset.count()
        choice_count = Choice.objects.filter(question__in=queryset).update(votes=0)
        self.message_user(
            request,
            f"已将 {question_count} 道问题的 {choice_count} 个选项票数重置为 0。",
            messages.SUCCESS,
        )


@admin.register(Choice)
class ChoiceAdmin(admin.ModelAdmin):
    """提供选项级别的独立增删改查与得票率查看。"""

    list_display = ("id", "choice_text", "question", "votes", "vote_share")
    list_filter = ("question",)
    search_fields = ("choice_text", "question__question_text")
    list_select_related = ("question",)
    ordering = ("-question__pub_date", "id")
    actions = ("reset_votes",)

    def get_queryset(self, request):
        votes_by_question = (
            Choice.objects.filter(question=OuterRef("question"))
            .order_by()
            .values("question")
            .annotate(total=Sum("votes"))
            .values("total")
        )
        return super().get_queryset(request).annotate(
            question_votes_sum=Coalesce(Subquery(votes_by_question, output_field=IntegerField()), Value(0)),
        )

    @admin.display(description="得票率")
    def vote_share(self, obj):
        total = obj.question_votes_sum
        return f"{obj.votes / total * 100:.1f}%" if total else "0.0%"

    @admin.action(description="将所选选项票数清零")
    def reset_votes(self, request, queryset):
        if not request.user.has_perm("polls.change_choice"):
            raise PermissionDenied
        count = queryset.update(votes=0)
        self.message_user(request, f"已将 {count} 个选项的票数清零。", messages.SUCCESS)
