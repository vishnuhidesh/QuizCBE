from celery import shared_task
from .sheet_sync import sync_participants_workbook


@shared_task(ignore_result=True)
def sync_participants_workbook_task():
    sync_participants_workbook()
