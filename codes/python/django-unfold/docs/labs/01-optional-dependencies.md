# 实验手册 01：可选依赖缺口清单

> 本篇原为第 19 讲第 9 节，因篇幅独立成册。
> 环境基准：Python 3.12.16、Django 5.2.19、django-unfold 0.110.1。
> 阅读层级：【清单】—— 每个缺口都给出「缺什么包 / 影响哪些类 / 怎么装」。

## 0. 本工程的前提

本工程**刻意不安装任何可选依赖**（见 README「八、本工程明确的边界」）。
下面每一项都是「装了才能用、不装则静默失效或直接报错」的能力。
判据是**实测**：本机 `site-packages/unfold/` 里存在这些代码路径，但导入会失败。

### 1.1 `unfold.layout`（`crispy_forms`）

```python
# unfold/layout.py
from crispy_forms.layout import BaseInput, LayoutObject
from crispy_forms.utils import TEMPLATE_PACK
```

- 需要的包：`django-crispy-forms`
- 实测：`import unfold.layout` → `ModuleNotFoundError: No module named 'crispy_forms'`
- 提供的类：`Submit` / `Button` / `FieldsetSubheader` / `Hr`
- 用途：在 crispy-forms 的 `Layout` 里嵌入 Unfold 样式的按钮

### 1.2 `contrib.import_export`

- 需要 `django-import-export`
- 提供 `unfold/contrib/import_export/` 下的模板覆盖与 widget

### 1.3 `contrib.guardian`

- 需要 `django-guardian`
- 对象级权限的后台适配

### 1.4 `contrib.simple_history`

- 需要 `django-simple-history`
- 历史记录页的 Unfold 模板

### 1.5 `contrib.constance`

- 需要 `django-constance`
- 常量配置页的 Unfold 模板

### 1.6 `contrib.hijack`

- 需要 `django-hijack`
- 用户切换的后台入口

### 1.7 `contrib.reversion` / `contrib.reversion_compare`

- 需要 `django-reversion` / `django-reversion-compare`

### 1.8 `contrib.waffle`

- 需要 `django-waffle`

### 1.9 `contrib.location_field`

- 需要 `django-location-field`
- `widgets.py` 里的 `UnfoldAdminLocationFieldWidget` 会 `raise UnfoldException("django-location-field not installed")`

### 1.10 `unfold/overrides.py` 里的 `djmoney`

```python
try:
    from djmoney.models.fields import MoneyField
    FORMFIELD_OVERRIDES.update({MoneyField: {"widget": widgets.UnfoldAdminMoneyWidget}})
except ImportError:
    pass
```

没装就静默跳过。

### 1.11 `jsonschema` 与 `pygments` 两个 extra

`METADATA` 里的三条 `Requires-Dist`（本机实测）：

```text
Requires-Dist: django>=5.2
Requires-Dist: jsonschema; extra == 'jsonschema'
Requires-Dist: pygments; extra == 'pygments'
```

| extra | 用途 | 本工程 |
|---|---|---|
| `jsonschema` | **仅**给 `models.JSONSchemaField.validate()` 用（服务端校验） | 未使用 |
| `pygments` | 代码/traceback 高亮（`unfold.utils.prettify_json`、`prettify_traceback` 会用到） | 未使用 |

> ⚠ **两个 `JSONSchemaField` 不是一回事**，别混淆：
>
> | 类 | 位置 | 需要 `jsonschema` 吗 |
> |---|---|---|
> | `unfold.models.fields.JSONSchemaField` | 模型字段（`models.JSONField` 子类） | **可选** —— 缺包时 `validate()` 直接 `return`，前端照常工作 |
> | `unfold.fields.UnfoldAdminJSONSchemaField` | 表单字段（`forms.JSONField` 子类） | **不需要** —— 只把 `schema` 塞进 widget 属性 |
>
> 本机实测（未装 `jsonschema`）：两者都能正常导入和构造。
> 详见第 14 讲 8.3 节。

安装方式：

```bash
pip install "django-unfold[jsonschema,pygments]"
```

### 1.12 缺口清单的完整核对

`contrib/` 下共有 **12** 个子包，其中 3 个已装（`filters` / `forms` / `inlines`），
**未装的 9 个**：

```text
constance  guardian  hijack  import_export  location_field
reversion  reversion_compare  simple_history  waffle
```

上表的 1.2~1.9 覆盖了这 9 个（9.7 把 `reversion` 与 `reversion_compare` 合并成一条），
外加 1.10 的 `djmoney`（它不在 `contrib/` 下，是 `overrides.py` 里的一个
`try/except` 分支）与 1.11 的两个 extra。

**自查命令**：

```bash
PYTHONUTF8=1 "$PY" -c "
from pathlib import Path
import unfold
root = Path(unfold.__file__).parent / 'contrib'
installed = {'filters', 'forms', 'inlines'}
for d in sorted(root.iterdir()):
    if d.is_dir() and d.name != '__pycache__':
        print(('  已装  ' if d.name in installed else '  未装  ') + d.name)
"
```
