from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .forms import TaskForm
from .models import Project, Task



def home(request: HttpRequest):
    return HttpResponse("你好，Django！")


def health(request: HttpRequest):
    return HttpResponse("OK")


def project_list(request: HttpRequest):
    projects = (
        Project.objects
        .annotate(task_count=Count("tasks"))
        .order_by("name")
    )

    return render(
        request,
        "tasks/project_list.html",
        {"projects": projects},
    )


def project_detail(request: HttpRequest, project_id: int):
    project = get_object_or_404(
        Project,
        id=project_id,
    )
    tasks = project.tasks.order_by("-id")

    return render(
        request,
        "tasks/project_detail.html",
        {
            "project": project,
            "tasks": tasks,
        },
    )


def task_list(request: HttpRequest):
    status = request.GET.get("status")
    tasks = Task.objects.select_related("project").order_by("-id")

    mine = request.GET.get("mine")
    if mine == "1" and request.user.is_authenticated:
        tasks = tasks.filter(owner=request.user)

    if status == "done":
        tasks = tasks.filter(is_done=True)
    elif status == "todo":
        tasks = tasks.filter(is_done=False)

    paginator = Paginator(tasks, 2)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "tasks/task_list.html",
        {
            "tasks": page_obj,
            "page_obj": page_obj,
        },
    )


def task_detail(request: HttpRequest, task_id: int):
    task = get_object_or_404(Task, id=task_id)
    return render(
        request,
        "tasks/task_detail.html",
        {"task": task},
    )


@login_required
def task_create(request: HttpRequest):
    if request.method == "POST":
        form = TaskForm(request.POST)

        if form.is_valid():
            task = form.save(commit=False)
            task.owner = request.user
            task.save()
            messages.success(request, "任务创建成功。")
            return redirect("task_list")
    else:
        form = TaskForm()

    return render(
        request,
        "tasks/task_form.html",
        {"form": form},
    )


@login_required
def task_update(request: HttpRequest, task_id: int):
    task = get_object_or_404(
        Task,
        id=task_id,
        owner=request.user,
    )

    if request.method == "POST":
        form = TaskForm(request.POST, instance=task)

        if form.is_valid():
            form.save()
            messages.success(request, "任务更新成功。")
            return redirect("task_detail", task_id=task.id)
    else:
        form = TaskForm(instance=task)

    return render(
        request,
        "tasks/task_form.html",
        {
            "form": form,
            "task": task,
        },
    )


@login_required
def task_delete(request: HttpRequest, task_id: int):
    task = get_object_or_404(
        Task,
        id=task_id,
        owner=request.user,
    )

    if request.method == "POST":
        task.delete()
        messages.success(request, "任务删除成功。")
        return redirect("task_list")

    return render(
        request,
        "tasks/task_confirm_delete.html",
        {"task": task},
    )
