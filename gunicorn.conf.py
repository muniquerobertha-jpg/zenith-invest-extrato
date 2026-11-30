import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
threads = 2
timeout = 120          # OCR de PDFs digitalizados pode levar alguns segundos
limit_request_line = 4094
accesslog = "-"
# Registra apenas método, caminho e status — sem corpo, sem query string.
access_log_format = '%(h)s "%(m)s %(U)s" %(s)s %(D)sµs'
forwarded_allow_ips = "*"
