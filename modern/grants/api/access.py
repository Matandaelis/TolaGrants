"""Organization membership checks shared by the REST API."""

from django.db.models import QuerySet

from grants.models import Membership

EDITOR_ROLES = ("owner", "editor")


def member_organization_ids(user: object) -> QuerySet:
    return Membership.objects.filter(user=user).values("organization_id")


def edit_membership(user: object, organization_id: int) -> Membership | None:
    return Membership.objects.filter(
        user=user, organization_id=organization_id, role__in=EDITOR_ROLES
    ).first()
