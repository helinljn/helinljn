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

3. MySQL
    创建用户
        CREATE USER 'test'@'127.0.0.1' IDENTIFIED BY 'test';
        GRANT ALL PRIVILEGES ON *.* TO 'test'@'127.0.0.1';
    创建库
        CREATE DATABASE django52 DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
    初始化 & 设置
        config/__init__.py
            import pymysql
            pymysql.install_as_MySQLdb()
        config/settings.py
            DATABASES = {
                'default': {
                    'ENGINE': 'django.db.backends.mysql',
                    'HOST': '127.0.0.1',
                    'PORT': '3306',
                    'NAME': 'django52',
                    'USER': 'test',
                    'PASSWORD': 'test',
                }
            }
