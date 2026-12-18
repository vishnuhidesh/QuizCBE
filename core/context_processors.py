from core.models import PlatformSettings
from core.permissions import is_host_or_admin, is_super_admin
from notifications.models import Notification


def platform_context(request):
    try:
        settings_obj = PlatformSettings.get_solo()
    except Exception:
        settings_obj = None

    unread_count = 0
    if request.user.is_authenticated:
        try:
            unread_count = Notification.objects.filter(user=request.user, is_read=False).count()
        except Exception:
            unread_count = 0

    return {
        "platform_settings": settings_obj,
        "unread_notifications_count": unread_count,
        "is_super_admin": is_super_admin(request.user),
        "is_host_or_admin": is_host_or_admin(request.user),
    }
