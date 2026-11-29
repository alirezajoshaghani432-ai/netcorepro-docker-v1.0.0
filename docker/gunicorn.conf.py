# docker/gunicorn.conf.py
# Gunicorn settings for serving the dashboard component on Linux servers.
#
# IMPORTANT (Flask-SocketIO):
#   * SocketIO server state lives in one process -> workers = 1 unless a
#     message queue is configured.
#   * async_mode="threading" + simple-websocket pairs with the gthread
#     worker class; WebSocket upgrade and long-polling fallback both work.
bind = "0.0.0.0:5000"
workers = 1
worker_class = "gthread"
threads = 8
timeout = 120
graceful_timeout = 30
accesslog = "-"
errorlog = "-"

def on_starting(server):
    server.log.info("Tehran Trading Bot dashboard starting (gunicorn gthread)")
