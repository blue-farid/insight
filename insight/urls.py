"""
URL configuration for insight project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.contrib import admin
from django.urls import path

admin.site.site_header = "Insight"
admin.site.site_title = "Insight"
admin.site.index_title = "Insight"

if settings.AUTO_LOGIN:
    # The packaged app has one auto-logged-in user and runs its own price updates, so the
    # account and scheduler screens are just noise there.
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django_apscheduler.models import DjangoJob, DjangoJobExecution

    for model in (Group, DjangoJob, DjangoJobExecution, get_user_model()):
        if admin.site.is_registered(model):
            admin.site.unregister(model)

urlpatterns = [
    path('admin/', admin.site.urls),
]
