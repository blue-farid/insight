"""
Runs the Django project inside the packaged app: an in-process WSGI server on 127.0.0.1
(static files included, so no collectstatic) plus the 6-hourly price updates that
`runapscheduler` does on a server.
"""
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

UPDATE_INTERVAL = 6 * 60 * 60


def start(data_dir):
    """Set up Django against `data_dir`, migrate, and serve it. Returns the port."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "insight.settings")
    os.environ["INSIGHT_DATA_DIR"] = str(data_dir)
    os.environ["INSIGHT_AUTO_LOGIN"] = "1"
    os.environ["INSIGHT_DEBUG"] = "0"

    import django
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.management import call_command
    from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler
    from django.core.wsgi import get_wsgi_application

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)

    httpd = ThreadedWSGIServer(("127.0.0.1", 0), WSGIRequestHandler)
    httpd.set_app(StaticFilesHandler(get_wsgi_application()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    threading.Thread(target=_update_loop, daemon=True).start()
    return httpd.server_port


def _update_loop():
    from django.db import connection

    from finance.services.update_jobs import run_all_finance_updates

    while True:
        try:
            logger.info("Price update: %s", run_all_finance_updates())
        except Exception:
            logger.exception("Price update failed")
        finally:
            connection.close()
        time.sleep(UPDATE_INTERVAL)
