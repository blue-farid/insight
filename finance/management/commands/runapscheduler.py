"""
Run the APScheduler in a dedicated process. Schedules finance fetch/update jobs every 6 hours.

Start with: python manage.py runapscheduler
Keep this process running (e.g. via systemd or supervisor) so jobs run on schedule.
"""
import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.conf import settings
from django.core.management.base import BaseCommand
from django_apscheduler.jobstores import DjangoJobStore
from django_apscheduler.models import DjangoJobExecution
from django_apscheduler import util

from finance.services.update_jobs import run_all_finance_updates

logger = logging.getLogger(__name__)


@util.close_old_connections
def run_finance_updates_job():
    """Scheduled job: fetch prices, update USDT rate, items' last_price, and today's price history."""
    result = run_all_finance_updates()
    logger.info(
        "Scheduled finance updates: usdt_saved=%s, items_updated=%s, history_created=%s",
        result["usdt_saved"],
        result["items_updated"],
        result["history_created"],
    )


@util.close_old_connections
def delete_old_job_executions(max_age=604_800):
    """Delete APScheduler job execution entries older than max_age (default 7 days)."""
    DjangoJobExecution.objects.delete_old_job_executions(max_age)


class Command(BaseCommand):
    help = "Runs APScheduler with finance update job every 6 hours. Run in a dedicated process."

    def handle(self, *args, **options):
        scheduler = BlockingScheduler(timezone=settings.TIME_ZONE)
        scheduler.add_jobstore(DjangoJobStore(), "default")

        scheduler.add_job(
            run_finance_updates_job,
            trigger=IntervalTrigger(hours=6),
            id="finance_updates",
            max_instances=1,
            replace_existing=True,
        )
        logger.info("Added job 'finance_updates' (every 6 hours).")

        scheduler.add_job(
            delete_old_job_executions,
            trigger=IntervalTrigger(days=7),
            id="delete_old_job_executions",
            max_instances=1,
            replace_existing=True,
        )
        logger.info("Added job 'delete_old_job_executions' (weekly).")

        try:
            logger.info("Starting scheduler...")
            scheduler.start()
        except KeyboardInterrupt:
            logger.info("Stopping scheduler...")
            scheduler.shutdown()
            logger.info("Scheduler shut down successfully!")
