# docker/ - container deployment notes
#
# This directory holds auxiliary files for containerized deployments.

## gunicorn production serving (Linux servers)

`main.py` runs the werkzeug server + asyncio engine in one process, which is
the recommended layout for this application (the engine owns the main loop).
For socket-based production serving of the dashboard component only, a
gunicorn configuration is provided:

    gunicorn -c docker/gunicorn.conf.py "app.services.app_factory:create_gunicorn_app()"

`create_gunicorn_app()` in app/services/app_factory.py exposes the Flask app
object without binding a port (the engine must be running in the same
process tree - use the default `python main.py` unless you have split the
components deliberately).

## Files

- gunicorn.conf.py - worker settings tuned for Flask-SocketIO (1 worker +
  threads; SocketIO requires sticky single-worker deployments without a
  message queue).

## Health check

GET /health returns {"status": "ok"} for load balancers and Docker.
