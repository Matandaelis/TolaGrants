from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("organizations", views.OrganizationViewSet, basename="organization")
router.register("donors", views.DonorViewSet, basename="donor")
router.register("grants", views.GrantViewSet, basename="grant")
router.register("kpis", views.KPIViewSet, basename="kpi")
router.register("observations", views.ObservationViewSet, basename="observation")
router.register("expenses", views.ExpenseViewSet, basename="expense")
router.register("reports", views.DonorReportViewSet, basename="report")
router.register("programs", views.ProgramViewSet, basename="program")
router.register("program-funding", views.ProgramFundingViewSet, basename="program-funding")
router.register("tokens", views.ApiTokenViewSet, basename="token")

urlpatterns = [
    path("me/", views.me, name="api_me"),
    path("", include(router.urls)),
]
