"""Gunicorn 配置：Nginx 反代到 127.0.0.1:8001。

2 核 4G 的机器上不要开多进程跑满：推演是 CPU 轻、IO 少，瓶颈只在导出 docx 时的 Word 冷启动，
所以用 gthread（线程型 worker）而不是 sync，避免长请求把整个 worker 堵死。
"""
import os

bind = os.getenv("ZHITU_BIND", "127.0.0.1:8001")
workers = int(os.getenv("ZHITU_WORKERS", "3"))
threads = int(os.getenv("ZHITU_THREADS", "4"))
worker_class = "gthread"

# 首次导出 docx 要等 Word 算目录页码（25–30 秒），超时给足，否则前端拿到 504 会当成"导出失败"
timeout = 180
graceful_timeout = 30
keepalive = 5

# 定期回收 worker，防止长期运行的内存漂移（python-docx + Word COM 会留句柄）
max_requests = 2000
max_requests_jitter = 200

accesslog = "-"
errorlog = "-"
loglevel = os.getenv("ZHITU_LOG_LEVEL", "info")
proc_name = "zhitu-web"

# 与 Flask 的 MAX_CONTENT_LENGTH（config.yaml: upload_max_mb=20）保持同一量级
limit_request_field_size = 8190
