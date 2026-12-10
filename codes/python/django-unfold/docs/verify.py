#!/usr/bin/env python
"""文档契约校验：把 README/讲义里最容易漂移的数字变成可执行断言。

用法（在 django-unfold/ 下）：

    PYTHONUTF8=1 "C:/Users/helin/.conda/envs/django52/python.exe" docs/verify.py

脚本只读：不写数据库、不修改文件。任何一项不符都会以非 0 退出。
"""

from __future__ import annotations

import ast
import inspect
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.contrib import admin  # noqa: E402
from django.contrib.admin.sites import AdminSite  # noqa: E402
from django.contrib.auth.models import AnonymousUser  # noqa: E402
from django.test import RequestFactory  # noqa: E402

import unfold  # noqa: E402
from unfold.contrib.filters import admin as filter_admin  # noqa: E402
from unfold.settings import CONFIG_DEFAULTS  # noqa: E402

FAILURES: list[str] = []


def check(name: str, actual: object, expected: object) -> None:
    ok = actual == expected
    print(f"{'PASS' if ok else 'FAIL':4} {name:38} {actual!r} (expected {expected!r})")
    if not ok:
        FAILURES.append(name)


def _data_keys() -> set[str]:
    source = Path(unfold.__file__).parent / "sites.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "each_context":
            for child in ast.walk(node):
                if isinstance(child, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "data"
                    for target in child.targets
                ):
                    return {key.value for key in child.value.keys}
    raise AssertionError("each_context 的 data 字典没有找到")


def _template_counts() -> tuple[int, int, int, int]:
    templates = Path(unfold.__file__).parent / "templates"
    admin_files = {
        str(path.relative_to(templates / "admin"))
        for path in (templates / "admin").rglob("*.html")
    }
    django_admin = (
        Path(django.__file__).parent / "contrib" / "admin" / "templates" / "admin"
    )
    django_files = {
        str(path.relative_to(django_admin)) for path in django_admin.rglob("*.html")
    }
    return (
        len(admin_files),
        len(admin_files & django_files),
        len(admin_files - django_files),
        len(list(templates.rglob("*.html"))),
    )


def _test_count() -> int:
    total = 0
    for path in sorted((ROOT / "workshop" / "tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        total += sum(
            1
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
        )
    return total


def main() -> int:
    request = RequestFactory().get("/admin/")
    request.user = AnonymousUser()
    context = admin.site.each_context(request)
    django_context = AdminSite.each_context(admin.site, request)
    data_keys = _data_keys()
    shared_keys = set(data_keys) & set(django_context)

    check("each_context 键数", len(context), 39)
    check("data 字典键数", len(data_keys), 32)
    check("data 与 Django 共享键", len(shared_keys), 3)
    check(
        "39 = 8 + 32 - 3 + 2",
        len(django_context) + len(data_keys) - len(shared_keys) + 2,
        39,
    )

    admin_total, overrides, new_templates, template_total = _template_counts()
    check("admin 模板总数", admin_total, 28)
    check("admin 覆盖数", overrides, 27)
    check("admin 新增数", new_templates, 1)
    check("unfold/templates 总数", template_total, 205)

    filter_classes = {
        getattr(filter_admin, name)
        for name in filter_admin.__all__
        if hasattr(filter_admin, name)
    }
    check("过滤器类数", len(filter_classes), 23)
    check(
        "组件模板数",
        len(list((Path(unfold.__file__).parent / "templates" / "unfold" / "components").rglob("*.html"))),
        17,
    )
    check("CONFIG_DEFAULTS 顶层键", len(CONFIG_DEFAULTS), 31)
    check("测试方法数", _test_count(), 325)

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    check("README 记录 325 tests", "Ran 325 tests" in readme, True)
    check("README 不再出现 288", "288" in readme, False)

    for path in sorted((ROOT / "docs").rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        if "288 项" in text or "288 tests" in text:
            check(f"{path.name} 不再出现 288", False, True)

    # --- 以下四组是本轮 review 补的防回归断言 ---------------------------

    # ① 所有 ModelAdmin 的 list_display_links 必须是 list_display 的子集。
    #    Unfold 重写了 get_list_display，导致 Django 的 admin.E111 **静默失效**
    #    （见第 08 讲第 7 节），所以必须在这里自己查。
    offenders = []
    for model, model_admin in admin.site._registry.items():
        names = {
            item if isinstance(item, str) else getattr(item, "__name__", str(item))
            for item in model_admin.get_list_display(None)
        }
        for link in model_admin.list_display_links or ():
            if link not in names:
                offenders.append(f"{model._meta.label}.{link}")
    check("list_display_links ⊆ list_display", offenders, [])

    # ② 讲义里不允许出现指向上级的 ../README.md（应为 ../../README.md）
    bad_links = [
        path.name
        for path in sorted((ROOT / "docs" / "lessons").glob("*.md"))
        if "(../README.md)" in path.read_text(encoding="utf-8")
    ]
    check("讲义无 ../README.md 断链", bad_links, [])

    # ③ 讲义里写的 @display 参数个数必须与源码一致
    display_params = len(inspect.signature(unfold.decorators.display).parameters) - 1
    check("@display 参数个数", display_params, 10)
    stale = [
        path.name
        for path in sorted((ROOT / "docs").rglob("*.md"))
        if "9 个参数" in path.read_text(encoding="utf-8")
    ]
    check("讲义无『9 个参数』残留", stale, [])

    # ④ 讲义引用的 unfold/**.py 与 templates/**.html 路径必须真实存在
    missing_paths = set()
    pattern = re.compile(r"unfold/([a-z_/]+\.py|templates/[a-z_/]+\.html)")
    unfold_root = Path(unfold.__file__).parent
    for path in sorted((ROOT / "docs").rglob("*.md")):
        for hit in pattern.finditer(path.read_text(encoding="utf-8")):
            if not (unfold_root / hit.group(1)).exists():
                missing_paths.add(hit.group(1))
    check("讲义引用的源码路径均存在", sorted(missing_paths), [])

    # ⑤ 自定义组件必须在 django.setup() 后就已注册（apps.ready 里 import 了）
    from unfold.components import ComponentRegistry

    check(
        "自定义组件已注册",
        sorted(ComponentRegistry._registry),
        ["ProjectBreakdownComponent", "TaskKpiComponent"],
    )

    # ⑥ 讲义必须覆盖 components.py 与 fields.py 的全部公开符号
    import unfold.components as components_mod
    import unfold.fields as fields_mod

    def public_symbols(module):
        return {
            name
            for name, obj in vars(module).items()
            if not name.startswith("_")
            and getattr(obj, "__module__", None) == module.__name__
        }

    corpus = "".join(
        path.read_text(encoding="utf-8") for path in (ROOT / "docs").rglob("*.md")
    ) + (ROOT / "README.md").read_text(encoding="utf-8")

    for module, label in ((components_mod, "components.py"), (fields_mod, "fields.py")):
        missing = sorted(
            sym for sym in public_symbols(module) if sym not in corpus
        )
        check(f"{label} 公开符号均已覆盖", missing, [])

    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed: {', '.join(FAILURES)}")
        return 1

    print("\ndocs/verify.py: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
