1. 创建项目
    mkdir polls
    cd polls
    conda activate django52
    django-admin startproject config .
    django-admin startapp polls

2. 修改 config/settings.py 默认设置
    LANGUAGE_CODE = 'zh-hans'
    TIME_ZONE = 'Asia/Shanghai'
    USE_I18N = True
    USE_TZ = False
