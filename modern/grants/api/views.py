"""Organization-scoped REST endpoints with role-based write access."""

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.http import HttpRequest
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.response import Response

from grants.models import (
    KPI,
    ApiToken,
    Donor,
    DonorReport,
    Expense,
    Grant,
    Membership,
    Observation,
    Organization,
    Program,
    ProgramFunding,
)
from grants.services import grant_spent, kpi_summary, report_snapshot

from .access import edit_membership, member_organization_ids
from .serializers import (
    ApiTokenSerializer,
    DonorReportSerializer,
    DonorSerializer,
    ExpenseSerializer,
    GrantSerializer,
    KPISerializer,
    ObservationSerializer,
    OrganizationSerializer,
    ProgramFundingSerializer,
    ProgramSerializer,
)


class MembershipPermission(BasePermission):
    """Members read their organizations; only owners and editors may write."""

    def has_permission(self, request: HttpRequest, view: object) -> bool:
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request: HttpRequest, view: object, obj: object) -> bool:
        if request.method in SAFE_METHODS:
            return True
        return edit_membership(request.user, view.organization_id(obj)) is not None


class OrgScopedViewSet(viewsets.ModelViewSet):
    permission_classes = [MembershipPermission]
    org_path = "organization"
    query_filters: dict[str, str] = {}
    search_fields: tuple[str, ...] = ()

    def organization_id(self, obj: object) -> int:
        value = obj
        for part in self.org_path.split("__"):
            value = getattr(value, part)
        return value.pk

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .filter(**{f"{self.org_path}__in": member_organization_ids(self.request.user)})
        )
        for param, lookup in self.query_filters.items():
            raw = self.request.query_params.get(param)
            if raw is None or raw == "":
                continue
            try:
                queryset = queryset.filter(**{lookup: raw})
            except (ValueError, TypeError, DjangoValidationError):
                return queryset.none()
        if self.search_fields:
            term = self.request.query_params.get("q", "").strip()[:200]
            if term:
                condition = Q()
                for field in self.search_fields:
                    condition |= Q(**{f"{field}__icontains": term})
                queryset = queryset.filter(condition)
        return queryset

    def perform_destroy(self, instance: object) -> None:
        try:
            instance.delete()
        except ProtectedError as exc:
            raise ValidationError(
                {"detail": "This record is referenced by other records and cannot be deleted."}
            ) from exc


class OrganizationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OrganizationSerializer
    permission_classes = [MembershipPermission]
    queryset = Organization.objects.all()

    def get_queryset(self):
        return Organization.objects.filter(membership__user=self.request.user).order_by("name")


class DonorViewSet(OrgScopedViewSet):
    serializer_class = DonorSerializer
    queryset = Donor.objects.all()
    query_filters = {"organization": "organization_id"}
    search_fields = ("name", "email")


class GrantViewSet(OrgScopedViewSet):
    serializer_class = GrantSerializer
    queryset = Grant.objects.select_related("donor", "organization")
    query_filters = {"organization": "organization_id", "status": "status"}
    search_fields = ("title", "reference", "donor__name")

    @action(detail=True, methods=["get"])
    def summary(self, request: HttpRequest, pk: int | None = None) -> Response:
        grant = self.get_object()
        amount = Decimal(grant.amount)
        spent = Decimal(str(grant_spent(grant)))
        return Response(
            {
                "grant": grant.pk,
                "currency": grant.currency,
                "amount": format(amount, ".2f"),
                "spent": format(spent, ".2f"),
                "remaining": format(amount - spent, ".2f"),
                "kpis": [kpi_summary(kpi) for kpi in grant.kpis.prefetch_related("observations")],
            }
        )


class KPIViewSet(OrgScopedViewSet):
    serializer_class = KPISerializer
    queryset = KPI.objects.select_related("grant")
    org_path = "grant__organization"
    query_filters = {"grant": "grant_id"}
    search_fields = ("name",)


class ObservationViewSet(OrgScopedViewSet):
    serializer_class = ObservationSerializer
    queryset = Observation.objects.select_related("kpi__grant")
    org_path = "kpi__grant__organization"
    query_filters = {"kpi": "kpi_id", "grant": "kpi__grant_id"}

    def perform_create(self, serializer: ObservationSerializer) -> None:
        serializer.save(created_by=self.request.user)


class ExpenseViewSet(OrgScopedViewSet):
    serializer_class = ExpenseSerializer
    queryset = Expense.objects.select_related("grant")
    org_path = "grant__organization"
    query_filters = {"grant": "grant_id"}

    def perform_create(self, serializer: ExpenseSerializer) -> None:
        serializer.save(created_by=self.request.user)


class DonorReportViewSet(OrgScopedViewSet):
    serializer_class = DonorReportSerializer
    queryset = DonorReport.objects.select_related("grant", "grant__organization")
    org_path = "grant__organization"
    query_filters = {"grant": "grant_id"}

    def get_queryset(self):
        queryset = super().get_queryset()
        finalized = self.request.query_params.get("finalized")
        if finalized in {"true", "false"}:
            queryset = queryset.filter(finalized_at__isnull=(finalized == "false"))
        return queryset

    def perform_create(self, serializer: DonorReportSerializer) -> None:
        serializer.save(created_by=self.request.user)

    def perform_destroy(self, instance: DonorReport) -> None:
        if instance.finalized_at:
            raise PermissionDenied("Finalized reports cannot be deleted.")
        super().perform_destroy(instance)

    @action(detail=True, methods=["get"])
    def data(self, request: HttpRequest, pk: int | None = None) -> Response:
        report = self.get_object()
        return Response(report.snapshot if report.finalized_at else report_snapshot(report))

    @action(detail=True, methods=["post"])
    def finalize(self, request: HttpRequest, pk: int | None = None) -> Response:
        with transaction.atomic():
            report = get_object_or_404(self.get_queryset().select_for_update(), pk=pk)
            self.check_object_permissions(request, report)
            if not report.finalized_at:
                report.snapshot = report_snapshot(report)
                report.finalized_at = timezone.now()
                report.save(update_fields=["snapshot", "finalized_at"])
        return Response(self.get_serializer(report).data)


class ProgramViewSet(OrgScopedViewSet):
    serializer_class = ProgramSerializer
    queryset = Program.objects.select_related("organization")
    query_filters = {"organization": "organization_id", "status": "status"}
    search_fields = ("title",)


class ProgramFundingViewSet(OrgScopedViewSet):
    serializer_class = ProgramFundingSerializer
    queryset = ProgramFunding.objects.select_related("program", "grant", "grant__donor").order_by(
        "program_id", "pk"
    )
    org_path = "program__organization"
    query_filters = {"program": "program_id", "grant": "grant_id"}
    search_fields = ("grant__title", "grant__reference", "grant__donor__name")

    def perform_destroy(self, instance: ProgramFunding) -> None:
        donor_id = instance.grant.donor_id
        donor_still_funded = (
            instance.program.funding.filter(grant__donor_id=donor_id)
            .exclude(pk=instance.pk)
            .exists()
        )
        if not donor_still_funded and instance.program.deadlines.filter(donor_id=donor_id).exists():
            raise ValidationError(
                {
                    "detail": (
                        "This donor has scheduled reports for this program. "
                        "Remove them before unlinking its only funding grant."
                    )
                }
            )
        super().perform_destroy(instance)


class ApiTokenViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = ApiTokenSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return ApiToken.objects.filter(user=self.request.user)

    def create(self, request: HttpRequest, *args: object, **kwargs: object) -> Response:
        self.require_account_auth(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token, raw = ApiToken.issue(request.user, serializer.validated_data["name"])
        data = self.get_serializer(token).data
        data["token"] = raw
        return Response(data, status=201)

    def destroy(self, request: HttpRequest, *args: object, **kwargs: object) -> Response:
        self.require_account_auth(request)
        return super().destroy(request, *args, **kwargs)

    @staticmethod
    def require_account_auth(request: HttpRequest) -> None:
        # A leaked token must not be able to mint replacements that survive its revocation.
        if isinstance(request.auth, ApiToken):
            raise PermissionDenied(
                "Manage API tokens with your password or browser session, not with an API token."
            )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request: HttpRequest) -> Response:
    memberships = Membership.objects.filter(user=request.user).select_related("organization")
    return Response(
        {
            "id": request.user.pk,
            "username": request.user.username,
            "email": request.user.email,
            "memberships": [
                {
                    "organization": member.organization_id,
                    "organization_name": member.organization.name,
                    "role": member.role,
                }
                for member in memberships
            ],
        }
    )
