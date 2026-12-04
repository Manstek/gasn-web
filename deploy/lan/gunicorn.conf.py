"""Начальные лимиты для ВМ с 4 ГБ ОЗУ; уточнить после пробной нагрузки и PDF."""
import os

bind = "0.0.0.0:8000"
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
worker_class = "sync"
timeout = 180
graceful_timeout = 30
max_requests = 500
max_requests_jitter = 50
worker_tmp_dir = "/tmp"
accesslog = "-"
# Не записывать query string: она может содержать реквизиты поиска.
access_log_format = '%(h)s %(m)s %(U)s %(s)s %(L)s'
errorlog = "-"
capture_output = True
# Схема определяется Django по заголовку, который перезаписывает nginx.
secure_scheme_headers = {}
forwarder_headers = ""
