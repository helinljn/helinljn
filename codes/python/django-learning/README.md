# Django 学习任务管理器

这是一个用于 Django 入门与基础实战的学习项目。项目从第一条 HTTP 请求开始，逐步扩展为包含项目管理、任务管理、用户认证、对象级权限、Admin 和自动化测试的迷你任务管理系统。

本项目以学习为目的，使用函数视图、SQLite 和 Django 自带认证系统，保留清晰的实现过程，便于理解和继续修改。

## 已实现功能

### 项目与任务

- 项目列表、项目详情和项目任务数量统计；
- 任务列表、详情、创建、编辑和删除；
- 一个项目包含多个任务，任务也可以暂不归属项目；
- 任务标题必填，且至少需要 3 个字符；
- 新建任务时自动将当前登录用户设为负责人；
- 任务列表支持按完成状态筛选；
- 登录用户可以筛选“我的任务”；
- 任务列表分页，每页 2 条，便于教学验证；
- 创建、更新和删除后显示一次性成功消息。

### 用户与权限

- 用户注册，注册成功后自动登录；
- 用户登录和退出；
- 匿名用户可以查看公开的项目和任务；
- 登录用户才能创建、编辑或删除任务；
- 用户只能编辑和删除自己负责的任务；
- 非负责人即使直接输入 URL，也无法绕过视图层权限检查。

### Admin 与数据访问

- 项目和任务均可通过 Admin 管理；
- 任务后台支持列表展示、状态与项目筛选、标题与项目名称搜索；
- 使用 `select_related` 减少外键关联查询；
- 使用 `annotate` 和 `Count` 统计项目任务数量；
- 使用稳定的 `-id` 排序保证分页结果一致。

### 自动化测试

当前包含 14 项测试，覆盖：

- 模型默认值；
- 表单自定义校验；
- 匿名访问限制；
- 登录用户创建任务及负责人写入；
- 任务更新与删除；
- 对象级越权防护；
- 状态筛选、“我的任务”和分页；
- 项目任务统计及项目详情数据隔离；
- 用户注册与自动登录。

## 技术栈

- Python 3.12
- Django 5.2
- SQLite
- Django 自带模板、认证、Admin、消息和测试框架
- Miniconda 环境管理

## 项目结构

```text
django-learning/
├─ accounts/                 # 账户功能
│  ├─ views.py              # 用户注册
│  └─ tests.py              # 注册与自动登录测试
├─ config/                   # 项目配置
│  ├─ settings.py
│  └─ urls.py               # 项目总路由
├─ tasks/                    # 项目与任务业务
│  ├─ migrations/
│  ├─ templates/tasks/      # 应用模板
│  ├─ admin.py
│  ├─ forms.py
│  ├─ models.py
│  ├─ tests.py
│  ├─ urls.py
│  └─ views.py
├─ templates/
│  └─ registration/         # 登录、注册模板
├─ manage.py
└─ README.md
```

## 环境准备

### 使用现有 Conda 环境

本项目开发时使用的环境名为 `django52`：

```bash
conda activate django52
```

### 创建新的 Conda 环境

核心运行只需要 Python 和 Django：

```bash
conda create -n django52 -c conda-forge python=3.12 django=5.2
conda activate django52
```

请确认实际使用的解释器位于目标 Conda 环境：

```bash
python -c "import sys, django; print(sys.executable); print(django.get_version())"
```

## 初始化与启动

以下命令均在 `manage.py` 所在的项目根目录执行。

### 1. 初始化数据库

```bash
python manage.py migrate
```

### 2. 创建管理员

如果已经有管理员账号，可以跳过：

```bash
python manage.py createsuperuser
```

管理员用于登录 Admin、创建项目和管理已有数据。普通用户则可以通过注册页面自行创建。

### 3. 启动开发服务器

```bash
python manage.py runserver
```

默认地址：

```text
http://127.0.0.1:8000/
```

开发服务器只适合本地学习，不能用于生产部署。

## 主要页面

| 地址 | 功能 |
| --- | --- |
| `/` | 项目首页 |
| `/projects/` | 项目列表及任务数量 |
| `/projects/<id>/` | 项目详情及项目任务 |
| `/tasks/` | 任务列表、筛选和分页 |
| `/tasks/create/` | 新建任务，需要登录 |
| `/tasks/<id>/` | 任务详情 |
| `/tasks/<id>/edit/` | 编辑任务，仅负责人可用 |
| `/tasks/<id>/delete/` | 删除任务，仅负责人可用 |
| `/register/` | 用户注册 |
| `/accounts/login/` | 用户登录 |
| `/admin/` | Django 管理后台 |

## 运行检查与测试

### Django 配置检查

```bash
python manage.py check
```

### 全部自动化测试

```bash
python manage.py test
```

也可以显式指定两个应用：

```bash
python manage.py test tasks accounts
```

### 检查模型与迁移是否一致

```bash
python manage.py makemigrations --check --dry-run
```

如果模型与现有迁移一致，应输出：

```text
No changes detected
```

## 权限规则说明

| 操作 | 匿名用户 | 登录用户 | 任务负责人 |
| --- | --- | --- | --- |
| 查看项目与任务 | 可以 | 可以 | 可以 |
| 创建任务 | 不可以 | 可以 | 创建后自动成为负责人 |
| 编辑任务 | 不可以 | 仅限自己的任务 | 可以 |
| 删除任务 | 不可以 | 仅限自己的任务 | 可以 |
| 使用 Admin | 不可以 | 需要后台权限 | 与前台负责人权限分开 |

模板隐藏无权操作的按钮只用于改善体验，真正的权限边界由视图中的查询条件和登录检查保证。

## 学习阶段限制与后续方向

当前项目仍有以下学习阶段限制：

- 使用 SQLite，尚未切换到 PostgreSQL 或 MySQL；
- 项目创建和编辑主要通过 Admin 完成，尚未提供完整的前台项目管理；
- 页面以功能和模板结构为主，尚未系统美化样式；
- 当前 `DEBUG=True`，使用开发服务器，不能直接用于公网部署；
- 正式部署前仍需处理密钥外置、生产安全设置、静态文件、数据库备份和生产服务器；
- Git 版本控制尚未纳入当前学习流程。

后续可以按“独立扩展功能 → 补充测试 → 部署准备”的顺序继续学习，而不是一次引入过多新框架。
