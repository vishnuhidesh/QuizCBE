from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from .models import Notification


@login_required
def notification_list_view(request):
    qs = Notification.objects.filter(user=request.user)
    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(request, "notifications/notification_list.html", {"page_obj": page_obj})


@login_required
@require_POST
def mark_read_view(request, notif_id):
    notif = get_object_or_404(Notification, pk=notif_id, user=request.user)
    notif.is_read = True
    notif.save(update_fields=["is_read"])
    if notif.link_url:
        return redirect(notif.link_url)
    return redirect("notifications:list")


@login_required
@require_POST
def mark_all_read_view(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return redirect("notifications:list")
