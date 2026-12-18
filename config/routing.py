from django.urls import path
from live_sessions.consumers import LiveQuizConsumer, HostControlConsumer

websocket_urlpatterns = [
    path("ws/session/<uuid:session_id>/live/", LiveQuizConsumer.as_asgi()),
    path("ws/session/<uuid:session_id>/host/", HostControlConsumer.as_asgi()),
]
