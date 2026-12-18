from django.core.management.base import BaseCommand
from accounts.sheet_sync import sync_participants_workbook


class Command(BaseCommand):
    help = "Generate or refresh the live participants Excel sheet (participants_roster.xlsx)."

    def handle(self, *args, **options):
        paths = sync_participants_workbook()
        for p in paths:
            self.stdout.write(self.style.SUCCESS(f"Updated sheet: {p}"))
