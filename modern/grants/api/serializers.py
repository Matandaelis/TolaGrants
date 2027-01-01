"""Serializers mirror the workspace forms: same scoping, rules and model validation."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from grants.models import (
    KPI,
    ApiToken,
    Donor,
    DonorReport,
    Expense,
    Grant,
    Observation,
    Organization,
    Program,
    ProgramFunding,
)

from .access import edit_membership, member_organization_ids


def to_rest_error(exc: DjangoValidationError) -> serializers.ValidationError:
    if hasattr(exc, "message_dict"):
        detail = {
            ("non_field_errors" if field == "__all__" else field): messages
            for field, messages in exc.message_dict.items()
        }
        return serializers.ValidationError(detail)
    return serializers.ValidationError({"non_field_errors": exc.messages})


def request_user(serializer: serializers.Serializer) -> object | None:
    request = serializer.context.get("request")
    user = getattr(request, "user", None)
    return user if user is not None and user.is_authenticated else None


class ValidatedModelSerializer(serializers.ModelSerializer):
    """Runs the model's full_clean() so API writes keep every business rule."""

    def build_validated(self, validated_data: dict) -> object:
        instance = self.Meta.model(**validated_data)
        try:
            instance.full_clean()
        except DjangoValidationError as exc:
            raise to_rest_error(exc) from exc
        return instance

    def create(self, validated_data: dict) -> object:
        instance = self.build_validated(validated_data)
        instance.save()
        return instance

    def update(self, instance: object, validated_data: dict) -> object:
        for field, value in validated_data.items():
            setattr(instance, field, value)
        try:
            instance.full_clean()
        except DjangoValidationError as exc:
            raise to_rest_error(exc) from exc
        instance.save()
        return instance

    def require_edit_access(self, organization_id: int) -> None:
        user = request_user(self)
        if user is None or edit_membership(user, organization_id) is None:
            raise PermissionDenied("Your membership is read-only.")


class OrganizationOwnedSerializer(ValidatedModelSerializer):
    """Top-level resources carry an explicit organization the caller may edit."""

    def get_fields(self) -> dict:
        fields = super().get_fields()
        user = request_user(self)
        if user is not None and "organization" in fields:
            fields["organization"].queryset = Organization.objects.filter(membership__user=user)
        return fields

    def validate_organization(self, organization: Organization) -> Organization:
        if self.instance is not None and self.instance.organization_id != organization.pk:
            raise serializers.ValidationError({"organization": "Organization cannot be changed."})
        self.require_edit_access(organization.pk)
        return organization


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ["id", "name", "created_at"]
        read_only_fields = fields


class ApiTokenSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApiToken
        fields = ["id", "name", "prefix", "created_at", "last_used_at"]
        read_only_fields = ["prefix", "created_at", "last_used_at"]


class DonorSerializer(OrganizationOwnedSerializer):
    class Meta:
        model = Donor
        fields = ["id", "organization", "name", "email", "notes"]


class GrantSerializer(OrganizationOwnedSerializer):
    class Meta:
        model = Grant
        fields = [
            "id",
            "organization",
            "donor",
            "title",
            "reference",
            "description",
            "amount",
            "currency",
            "start_date",
            "end_date",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_fields(self) -> dict:
        fields = super().get_fields()
        user = request_user(self)
        if user is not None:
            fields["donor"].queryset = Donor.objects.filter(
                organization__in=member_organization_ids(user)
            )
        return fields

    def validate(self, attrs: dict) -> dict:
        instance = self.instance
        organization = attrs.get("organization", getattr(instance, "organization", None))
        donor = attrs.get("donor", getattr(instance, "donor", None))
        if organization and donor and donor.organization_id != organization.pk:
            raise serializers.ValidationError({"donor": ["Choose a donor in this organization."]})
        if instance is not None:
            start = attrs.get("start_date", instance.start_date)
            end = attrs.get("end_date", instance.end_date)
            currency = attrs.get("currency", instance.currency)
            if start and end and end < start:
                raise serializers.ValidationError(
                    {"end_date": ["End date must be on or after the start date."]}
                )
            dates_invalid = (
                Observation.objects.filter(kpi__grant=instance)
                .filter(Q(date__lt=start) | Q(date__gt=end))
                .exists()
                or instance.expenses.filter(Q(date__lt=start) | Q(date__gt=end)).exists()
                or instance.reports.filter(
                    Q(period_start__lt=start) | Q(period_end__gt=end)
                ).exists()
            )
            if dates_invalid:
                raise serializers.ValidationError(
                    {
                        "non_field_errors": [
                            "Grant dates must include all existing results, expenses and reports."
                        ]
                    }
                )
            if currency != instance.currency and (
                instance.expenses.exists() or instance.reports.exists()
            ):
                raise serializers.ValidationError(
                    {
                        "currency": [
                            "Currency cannot change after expenses or reports have been recorded."
                        ]
                    }
                )
        return attrs


class KPISerializer(ValidatedModelSerializer):
    class Meta:
        model = KPI
        fields = [
            "id",
            "grant",
            "name",
            "unit",
            "baseline",
            "target",
            "direction",
            "aggregation",
            "description",
        ]

    def get_fields(self) -> dict:
        fields = super().get_fields()
        user = request_user(self)
        if user is not None:
            fields["grant"].queryset = Grant.objects.filter(
                organization__in=member_organization_ids(user)
            )
        return fields

    def validate_grant(self, grant: Grant) -> Grant:
        if self.instance is not None and self.instance.grant_id != grant.pk:
            raise serializers.ValidationError({"grant": "Grant cannot be changed."})
        self.require_edit_access(grant.organization_id)
        return grant

    def validate(self, attrs: dict) -> dict:
        if self.instance is not None and self.instance.observations.exists():
            for field in ("unit", "aggregation"):
                if field in attrs and attrs[field] != getattr(self.instance, field):
                    raise serializers.ValidationError(
                        {
                            field: [
                                "This KPI already has results. "
                                "Create a new KPI to change its unit or aggregation."
                            ]
                        }
                    )
        return attrs


class ObservationSerializer(ValidatedModelSerializer):
    class Meta:
        model = Observation
        fields = ["id", "kpi", "date", "value", "evidence", "created_by", "created_at"]
        read_only_fields = ["created_by", "created_at"]

    def get_fields(self) -> dict:
        fields = super().get_fields()
        user = request_user(self)
        if user is not None:
            fields["kpi"].queryset = KPI.objects.filter(
                grant__organization__in=member_organization_ids(user)
            )
        return fields

    def validate_kpi(self, kpi: KPI) -> KPI:
        if self.instance is not None and self.instance.kpi_id != kpi.pk:
            raise serializers.ValidationError({"kpi": "KPI cannot be changed."})
        self.require_edit_access(kpi.grant.organization_id)
        return kpi


class ExpenseSerializer(ValidatedModelSerializer):
    class Meta:
        model = Expense
        fields = ["id", "grant", "date", "amount", "description", "created_by", "created_at"]
        read_only_fields = ["created_by", "created_at"]

    def get_fields(self) -> dict:
        fields = super().get_fields()
        user = request_user(self)
        if user is not None:
            fields["grant"].queryset = Grant.objects.filter(
                organization__in=member_organization_ids(user)
            )
        return fields

    def validate_grant(self, grant: Grant) -> Grant:
        if self.instance is not None and self.instance.grant_id != grant.pk:
            raise serializers.ValidationError({"grant": "Grant cannot be changed."})
        self.require_edit_access(grant.organization_id)
        return grant


class DonorReportSerializer(ValidatedModelSerializer):
    class Meta:
        model = DonorReport
        fields = [
            "id",
            "grant",
            "title",
            "period_start",
            "period_end",
            "due_date",
            "narrative",
            "snapshot",
            "finalized_at",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["snapshot", "finalized_at", "created_by", "created_at"]

    def get_fields(self) -> dict:
        fields = super().get_fields()
        user = request_user(self)
        if user is not None:
            fields["grant"].queryset = Grant.objects.filter(
                organization__in=member_organization_ids(user)
            )
        return fields

    def validate_grant(self, grant: Grant) -> Grant:
        if self.instance is not None and self.instance.grant_id != grant.pk:
            raise serializers.ValidationError({"grant": "Grant cannot be changed."})
        self.require_edit_access(grant.organization_id)
        return grant

    def validate(self, attrs: dict) -> dict:
        if self.instance is not None and self.instance.finalized_at:
            raise PermissionDenied("Finalized reports cannot be edited. Create a corrected report.")
        return attrs


class ProgramSerializer(OrganizationOwnedSerializer):
    class Meta:
        model = Program
        fields = [
            "id",
            "organization",
            "title",
            "description",
            "start_date",
            "end_date",
            "amount",
            "currency",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]


class ProgramFundingSerializer(ValidatedModelSerializer):
    """Links a grant to a program; both must belong to a workspace the caller can edit."""

    grant_title = serializers.CharField(source="grant.title", read_only=True)
    donor_name = serializers.CharField(source="grant.donor.name", read_only=True)
    currency = serializers.CharField(source="program.currency", read_only=True)

    class Meta:
        model = ProgramFunding
        fields = [
            "id",
            "program",
            "grant",
            "amount",
            "currency",
            "grant_title",
            "donor_name",
        ]
        read_only_fields = ["currency", "grant_title", "donor_name"]

    def get_fields(self) -> dict:
        fields = super().get_fields()
        user = request_user(self)
        if user is not None:
            fields["program"].queryset = Program.objects.filter(
                organization__in=member_organization_ids(user)
            )
            fields["grant"].queryset = Grant.objects.filter(
                organization__in=member_organization_ids(user)
            )
        return fields

    def validate_program(self, program: Program) -> Program:
        if self.instance is not None and self.instance.program_id != program.pk:
            raise serializers.ValidationError({"program": "Program cannot be changed."})
        self.require_edit_access(program.organization_id)
        return program

    def validate_grant(self, grant: Grant) -> Grant:
        if self.instance is not None and self.instance.grant_id != grant.pk:
            raise serializers.ValidationError({"grant": "Grant cannot be changed."})
        self.require_edit_access(grant.organization_id)
        return grant
