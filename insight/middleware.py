from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.core.exceptions import MiddlewareNotUsed

LOCAL_USERNAME = 'me'


class AutoLoginMiddleware:
    """Packaged app only (settings.AUTO_LOGIN): log every request in as the single local user."""

    def __init__(self, get_response):
        if not settings.AUTO_LOGIN:
            raise MiddlewareNotUsed
        self.get_response = get_response

    def __call__(self, request):
        if not request.user.is_authenticated:
            User = get_user_model()
            user = User.objects.filter(is_superuser=True).order_by('pk').first()
            if user is None:
                user = User.objects.create_superuser(LOCAL_USERNAME, 'me@localhost')
                user.set_unusable_password()
                user.save()
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            request.user = user
        return self.get_response(request)
