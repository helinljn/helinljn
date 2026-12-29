"""投票系统管理后台的统计报表与 CSV 导出逻辑。

只依赖 Django 标准库和现有 Question / Choice 模型，不改动数据库结构。
"""

import csv
from io import StringIO

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db.models import Count, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from .models import Choice, Question

CSV_HEADERS = [
    "问题ID", "调研问题", "发布日期",
    "选项ID", "选项", "票数", "问题总票数", "得票率(%)",
]


def _require_view_permission(request):
    """报表与导出均要求具备 polls.view_question 权限。"""
    if not request.user.has_perm("polls.view_question"):
        raise PermissionDenied


def _ordered_choices(question):
    return sorted(question.choice_set.all(), key=lambda choice: (-choice.votes, choice.id))


def _format_datetime(value, fmt="%Y-%m-%d %H:%M:%S"):
    """兼容 USE_TZ=False（naive）与 USE_TZ=True（aware）两种项目配置。"""
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime(fmt)


def question_stats(question):
    """单道题目的统计：按得票降序的选项明细、总票数与领先选项。"""
    choices = _ordered_choices(question)
    total_votes = sum(choice.votes for choice in choices)
    rows = [
        {
            "id": choice.id,
            "choice_text": choice.choice_text,
            "votes": choice.votes,
            "share": (choice.votes / total_votes * 100) if total_votes else 0.0,
        }
        for choice in choices
    ]
    return {
        "question": question,
        "rows": rows,
        "choice_count": len(rows),
        "total_votes": total_votes,
        "leader": rows[0] if rows and total_votes else None,
    }


def questions_stats(questions=None):
    """多道题目的汇总统计；使用 annotate + prefetch_related 避免列表页 N+1 查询。"""
    if questions is None:
        questions = Question.objects.all()

    # 子查询聚合，避免外部查询已有 JOIN（如后台按选项搜索）时票数被重复或漏算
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
    queryset = (
        questions.prefetch_related("choice_set")
        .annotate(
            _total_votes=Coalesce(Subquery(votes_by_question, output_field=IntegerField()), Value(0)),
            _choice_count=Coalesce(Subquery(count_by_question, output_field=IntegerField()), Value(0)),
        )
        .order_by("-pub_date", "-id")
    )

    items = []
    for question in queryset:
        choices = _ordered_choices(question)
        total = question._total_votes
        leader = choices[0] if choices and total else None
        items.append(
            {
                "question": question,
                "choice_count": question._choice_count,
                "total_votes": total,
                "leader": leader,
                "leader_share": (leader.votes / total * 100) if leader and total else 0.0,
            }
        )
    return items


def overall_summary(items):
    """从题目汇总列表中算出总览指标。"""
    total_questions = len(items)
    total_choices = sum(item["choice_count"] for item in items)
    total_votes = sum(item["total_votes"] for item in items)
    return [
        {"label": "问题总数", "value": total_questions},
        {"label": "选项总数", "value": total_choices},
        {"label": "累计票数", "value": total_votes},
        {"label": "平均每题票数", "value": round(total_votes / total_questions, 1) if total_questions else 0},
        {"label": "已有投票的问题", "value": sum(1 for item in items if item["total_votes"] > 0)},
    ]


def question_summary(stats):
    """单道题目的概览指标。"""
    return [
        {"label": "发布日期", "value": _format_datetime(stats["question"].pub_date, "%Y-%m-%d %H:%M")},
        {"label": "选项数", "value": stats["choice_count"]},
        {"label": "累计票数", "value": stats["total_votes"]},
        {
            "label": "当前领先选项",
            "value": (
                f'{stats["leader"]["choice_text"]} ({stats["leader"]["share"]:.1f}%)'
                if stats["leader"] else "暂无投票"
            ),
        },
    ]


def build_results_csv(questions):
    """生成带 UTF-8 BOM 的 CSV（Excel 打开中文不乱码），每个选项一行。"""
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADERS)

    for item in questions_stats(questions):
        question = item["question"]
        published = _format_datetime(question.pub_date)
        total = item["total_votes"]
        choices = _ordered_choices(question)

        if not choices:
            writer.writerow([question.id, question.question_text, published, "", "（无选项）", 0, total, "0.00"])
            continue

        for choice in choices:
            share = f"{choice.votes / total * 100:.2f}" if total else "0.00"
            writer.writerow([
                question.id,
                question.question_text,
                published,
                choice.id,
                choice.choice_text,
                choice.votes,
                total,
                share,
            ])

    return "\ufeff" + buffer.getvalue()


def export_results_response(questions, filename_prefix="polls-results"):
    """导出所选问题的投票结果为 CSV 文件下载响应。"""
    timestamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    response = HttpResponse(build_results_csv(questions), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename_prefix}-{timestamp}.csv"'
    return response


# --- 管理后台自定义视图（通过 QuestionAdmin.get_urls 挂载，受 admin_view 与权限双重保护） ---

def overall_report_view(request):
    _require_view_permission(request)
    items = questions_stats()
    context = {
        **admin.site.each_context(request),
        "title": "投票结果总览",
        "is_overall": True,
        "summary": overall_summary(items),
        "items": items,
    }
    return render(request, "admin/polls/report.html", context)


def question_report_view(request, question_id):
    _require_view_permission(request)
    question = get_object_or_404(Question, pk=question_id)
    stats = question_stats(question)
    context = {
        **admin.site.each_context(request),
        "title": f"投票统计：{question.question_text}",
        "is_overall": False,
        "summary": question_summary(stats),
        "stats": stats,
    }
    return render(request, "admin/polls/report.html", context)


def export_all_results_view(request):
    _require_view_permission(request)
    return export_results_response(Question.objects.all())


def export_question_results_view(request, question_id):
    _require_view_permission(request)
    question = get_object_or_404(Question, pk=question_id)
    return export_results_response(
        Question.objects.filter(pk=question.pk),
        filename_prefix=f"polls-question-{question.pk}",
    )
