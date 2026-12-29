from django.urls import path

from apps.api import views

urlpatterns = [
    path("health/", views.health, name="api_health"),
    path("reports/trial-balance/", views.trial_balance, name="api_trial_balance"),
]
