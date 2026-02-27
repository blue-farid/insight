"""
Management command to run all finance fetch/update jobs.
Usage: python manage.py run_finance_updates

Schedule every 6 hours with cron (run at 00:00, 06:00, 12:00, 18:00):
  0 */6 * * * cd /path/to/insight && python manage.py run_finance_updates
"""
from django.core.management.base import BaseCommand

from finance.services.update_jobs import run_all_finance_updates


class Command(BaseCommand):
    help = "Run all finance update jobs (USDT rate, items last_price, today's price history). Schedule every 6h with cron: 0 */6 * * *"

    def handle(self, *args, **options):
        result = run_all_finance_updates()
        self.stdout.write(
            self.style.SUCCESS(
                f"Finance updates: USDT saved={result['usdt_saved']}, "
                f"items_updated={result['items_updated']}, history_created={result['history_created']}"
            )
        )
