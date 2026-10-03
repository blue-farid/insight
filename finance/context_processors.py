from django.contrib import admin


def admin_site(request):
    """
    Give the custom finance pages the same context the admin's own views get (site header,
    sidebar app list, user links, theme toggle). Admin views pass these themselves and win,
    so this only fills the gap for our plain ``render()`` views.
    """
    if request.path.startswith("/admin/") and getattr(request.user, "is_staff", False):
        return admin.site.each_context(request)
    return {}
