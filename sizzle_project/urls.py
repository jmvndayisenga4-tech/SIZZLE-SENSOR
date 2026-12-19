from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("i18n/", include("django.conf.urls.i18n")),      # set_language: POST /i18n/setlang/ (no i18n_patterns, URLs stay)
    path("", include("cooker.urls")),
]
