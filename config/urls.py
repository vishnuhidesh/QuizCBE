from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
    path("accounts/", include("accounts.urls")),
    path("dashboard/", include("participants.urls")),
    path("quizzes/", include("quizzes.urls")),
    path("questions/", include("questions.urls")),
    path("live/", include("live_sessions.urls")),
    path("leaderboard/", include("leaderboard.urls")),
    path("analytics/", include("analytics.urls")),
    path("notifications/", include("notifications.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
