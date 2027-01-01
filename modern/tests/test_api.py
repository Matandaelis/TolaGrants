import base64
from datetime import date

import pytest
from rest_framework.test import APIClient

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
    ProgramReport,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def owner_api(api, workspace):
    api.force_login(workspace[0])
    return api


def grant_payload(organization, donor, **overrides):
    payload = {
        "organization": organization.pk,
        "donor": donor.pk,
        "title": "Water access",
        "reference": "GR-2",
        "amount": "5000.00",
        "currency": "USD",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "status": "active",
    }
    payload.update(overrides)
    return payload


def make_report(grant, user, **overrides):
    data = {
        "grant": grant,
        "title": "Mid-year report",
        "period_start": date(2026, 1, 1),
        "period_end": date(2026, 6, 30),
        "due_date": date(2026, 7, 31),
        "created_by": user,
    }
    data.update(overrides)
    return DonorReport.objects.create(**data)


def make_program(organization, **overrides):
    data = {
        "organization": organization,
        "title": "Clean water",
        "start_date": date(2026, 1, 1),
        "end_date": date(2026, 12, 31),
        "amount": "20000.00",
        "currency": "USD",
    }
    data.update(overrides)
    return Program.objects.create(**data)


def make_grant(organization, donor, reference, **overrides):
    data = {
        "organization": organization,
        "donor": donor,
        "title": f"Grant {reference}",
        "reference": reference,
        "amount": "3000.00",
        "currency": "USD",
        "start_date": date(2026, 1, 1),
        "end_date": date(2026, 12, 31),
    }
    data.update(overrides)
    return Grant.objects.create(**data)


def test_api_requires_authentication(api):
    for path in ["/api/", "/api/me/", "/api/grants/", "/api/donors/", "/api/reports/"]:
        assert api.get(path).status_code == 401


def test_me_and_organizations(owner_api, workspace):
    user, org, _donor, _grant = workspace
    me = owner_api.get("/api/me/")
    assert me.status_code == 200
    assert me.data["username"] == user.username
    assert me.data["memberships"] == [
        {"organization": org.pk, "organization_name": org.name, "role": "owner"}
    ]
    orgs = owner_api.get("/api/organizations/")
    assert orgs.status_code == 200
    assert [row["id"] for row in orgs.data["results"]] == [org.pk]


def test_basic_auth_works(api, workspace):
    user = workspace[0]
    token = base64.b64encode(f"{user.username}:example-password-27".encode()).decode()
    response = api.get("/api/grants/", HTTP_AUTHORIZATION=f"Basic {token}")
    assert response.status_code == 200
    assert response.data["count"] == 1


def test_owner_full_write_flow(owner_api, workspace):
    user, org, donor, grant = workspace
    created_donor = owner_api.post("/api/donors/", {"organization": org.pk, "name": "New Donor"})
    assert created_donor.status_code == 201

    created_grant = owner_api.post("/api/grants/", grant_payload(org, donor), format="json")
    assert created_grant.status_code == 201
    new_grant = created_grant.data["id"]

    kpi_response = owner_api.post(
        "/api/kpis/",
        {"grant": new_grant, "name": "People trained", "unit": "people", "target": "100"},
        format="json",
    )
    assert kpi_response.status_code == 201
    kpi_id = kpi_response.data["id"]

    observation = owner_api.post(
        "/api/observations/",
        {
            "kpi": kpi_id,
            "date": "2026-03-01",
            "value": "25",
            "evidence": "Attendance sheet",
        },
        format="json",
    )
    assert observation.status_code == 201
    assert observation.data["created_by"] == user.pk

    expense = owner_api.post(
        "/api/expenses/",
        {"grant": new_grant, "date": "2026-03-02", "amount": "250.50", "description": "Venue"},
        format="json",
    )
    assert expense.status_code == 201
    assert expense.data["created_by"] == user.pk

    report = owner_api.post(
        "/api/reports/",
        {
            "grant": new_grant,
            "title": "Interim report",
            "period_start": "2026-01-01",
            "period_end": "2026-06-30",
            "due_date": "2026-07-31",
            "narrative": "Good progress",
        },
        format="json",
    )
    assert report.status_code == 201
    assert report.data["created_by"] == user.pk
    report_id = report.data["id"]

    data = owner_api.get(f"/api/reports/{report_id}/data/")
    assert data.status_code == 200
    assert data.data["spent"] == "250.50"
    assert data.data["kpis"][0]["actual"] == "25.00"

    finalized = owner_api.post(f"/api/reports/{report_id}/finalize/")
    assert finalized.status_code == 200
    assert finalized.data["finalized_at"] is not None
    assert finalized.data["snapshot"]["spent"] == "250.50"

    summary = owner_api.get(f"/api/grants/{new_grant}/summary/")
    assert summary.status_code == 200
    assert summary.data["spent"] == "250.50"
    assert summary.data["remaining"] == "4749.50"
    assert summary.data["kpis"][0]["actual"] == "25.00"


def test_viewer_can_read_but_not_write(api, workspace, django_user_model):
    _owner, org, donor, grant = workspace
    viewer = django_user_model.objects.create_user(username="viewer", password="viewer-pass-12345")
    Membership.objects.create(user=viewer, organization=org, role="viewer")
    kpi = KPI.objects.create(grant=grant, name="Reach", target=100)
    report = make_report(grant, viewer)
    api.force_login(viewer)

    assert api.get("/api/grants/").data["count"] == 1
    assert api.get(f"/api/grants/{grant.pk}/").status_code == 200
    assert api.get(f"/api/kpis/{kpi.pk}/").status_code == 200

    assert api.post("/api/donors/", {"organization": org.pk, "name": "Nope"}).status_code == 403
    assert api.post("/api/grants/", grant_payload(org, donor)).status_code == 403
    assert api.post("/api/kpis/", {"grant": grant.pk, "name": "X", "target": 5}).status_code == 403
    assert api.patch(f"/api/grants/{grant.pk}/", {"title": "Changed"}).status_code == 403
    assert api.delete(f"/api/grants/{grant.pk}/").status_code == 403
    assert api.post(f"/api/reports/{report.pk}/finalize/").status_code == 403
    assert (
        api.post(
            "/api/observations/",
            {"kpi": kpi.pk, "value": "5", "evidence": "x"},
            format="json",
        ).status_code
        == 403
    )


def test_tenant_isolation(api, workspace, django_user_model):
    user = workspace[0]
    other = Organization.objects.create(name="Private Org")
    other_donor = Donor.objects.create(organization=other, name="Private Donor")
    other_grant = Grant.objects.create(
        organization=other,
        donor=other_donor,
        title="Hidden grant",
        reference="GR-1",
        amount=500,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
    )
    other_report = make_report(other_grant, user)
    api.force_login(user)

    assert api.get("/api/grants/").data["count"] == 1
    for path in [
        f"/api/grants/{other_grant.pk}/",
        f"/api/donors/{other_donor.pk}/",
        f"/api/reports/{other_report.pk}/",
        f"/api/grants/{other_grant.pk}/summary/",
        f"/api/reports/{other_report.pk}/finalize/",
    ]:
        assert api.get(path).status_code in (404, 405)
    assert api.patch(f"/api/grants/{other_grant.pk}/", {"title": "Hijack"}).status_code == 404
    assert api.delete(f"/api/donors/{other_donor.pk}/").status_code == 404
    assert [row["id"] for row in api.get("/api/organizations/").data["results"]] == [
        workspace[1].pk
    ]

    # A membership is never enough to create records in someone else's organization.
    assert api.post("/api/donors/", {"organization": other.pk, "name": "Nope"}).status_code == 400
    assert api.post("/api/donors/", {"organization": 9999, "name": "Nope"}).status_code == 400


def test_filters_and_search(owner_api, workspace):
    _user, org, _donor, grant = workspace
    assert owner_api.get("/api/grants/?status=active").data["count"] == 1
    assert owner_api.get("/api/grants/?status=draft").data["count"] == 0
    assert owner_api.get(f"/api/grants/?q=community&organization={org.pk}").data["count"] == 1
    assert owner_api.get("/api/grants/?organization=not-an-id").data["count"] == 0
    assert owner_api.get("/api/grants/?q=missing").data["count"] == 0


def test_validation_errors_are_400(owner_api, workspace):
    user, org, donor, grant = workspace
    other_org = Organization.objects.create(name="Other")
    other_donor = Donor.objects.create(organization=other_org, name="Elsewhere")
    Membership.objects.create(user=user, organization=other_org, role="owner")

    response = owner_api.post(
        "/api/grants/", grant_payload(org, donor, reference="GR-1"), format="json"
    )
    assert response.status_code == 400
    assert "reference" in response.data or "non_field_errors" in response.data

    bad_dates = owner_api.post(
        "/api/grants/", grant_payload(org, donor, reference="GR-X", end_date="2025-12-31")
    )
    assert bad_dates.status_code == 400

    wrong_donor = owner_api.post("/api/grants/", grant_payload(org, other_donor, reference="GR-Y"))
    assert wrong_donor.status_code == 400
    assert "donor" in wrong_donor.data

    bad_currency = owner_api.post(
        "/api/grants/", grant_payload(org, donor, reference="GR-Z", currency="usd")
    )
    assert bad_currency.status_code == 400

    kpi = KPI.objects.create(grant=grant, name="Reach", target=100)
    out_of_range = owner_api.post(
        "/api/observations/",
        {"kpi": kpi.pk, "date": "2024-01-01", "value": "5", "evidence": "Old"},
        format="json",
    )
    assert out_of_range.status_code == 400
    assert "date" in out_of_range.data

    empty_expense = owner_api.post(
        "/api/expenses/",
        {"grant": grant.pk, "date": "2026-02-01", "amount": "0", "description": "Zero"},
        format="json",
    )
    assert empty_expense.status_code == 400


def test_parent_links_and_organization_are_immutable(owner_api, workspace):
    user, org, donor, grant = workspace
    second_donor = Donor.objects.create(organization=org, name="Second Donor")
    other_org = Organization.objects.create(name="Joinable")
    Membership.objects.create(user=user, organization=other_org, role="owner")
    kpi = KPI.objects.create(grant=grant, name="Reach", target=100)
    report = make_report(grant, user)

    move_org = owner_api.patch(f"/api/grants/{grant.pk}/", {"organization": other_org.pk})
    assert move_org.status_code == 400
    assert "organization" in move_org.data

    assert (
        owner_api.patch(f"/api/kpis/{kpi.pk}/", {"grant": grant.pk, "name": "Renamed"}).data["name"]
        == "Renamed"
    )
    other_grant = Grant.objects.create(
        organization=org,
        donor=second_donor,
        title="Second",
        reference="GR-9",
        amount=100,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
    )
    moved_kpi = owner_api.patch(f"/api/kpis/{kpi.pk}/", {"grant": other_grant.pk})
    assert moved_kpi.status_code == 400
    assert "grant" in moved_kpi.data
    assert (
        owner_api.patch(f"/api/reports/{report.pk}/", {"grant": other_grant.pk}).status_code == 400
    )


def test_grant_update_respects_recorded_activity(owner_api, workspace):
    user, org, donor, grant = workspace
    KPI.objects.create(grant=grant, name="Reach", target=100)
    Expense.objects.create(
        grant=grant, date=date(2026, 6, 1), amount="100", description="x", created_by=user
    )
    shorten = owner_api.patch(f"/api/grants/{grant.pk}/", {"end_date": "2026-05-01"})
    assert shorten.status_code == 400

    change_currency = owner_api.patch(f"/api/grants/{grant.pk}/", {"currency": "EUR"})
    assert change_currency.status_code == 400
    assert "currency" in change_currency.data

    fine = owner_api.patch(f"/api/grants/{grant.pk}/", {"title": "Renamed grant"})
    assert fine.status_code == 200


def test_kpi_unit_locked_after_results(owner_api, workspace):
    user, org, donor, grant = workspace
    kpi = KPI.objects.create(grant=grant, name="Reach", unit="people", target=100)
    Observation.objects.create(
        kpi=kpi, date=date(2026, 2, 1), value=5, evidence="x", created_by=user
    )
    locked = owner_api.patch(f"/api/kpis/{kpi.pk}/", {"unit": "households"})
    assert locked.status_code == 400
    assert "unit" in locked.data
    assert owner_api.patch(f"/api/kpis/{kpi.pk}/", {"name": "People reached"}).status_code == 200


def test_finalized_report_is_immutable(owner_api, workspace):
    user, org, donor, grant = workspace
    report = make_report(grant, user)
    assert owner_api.post(f"/api/reports/{report.pk}/finalize/").status_code == 200
    report.refresh_from_db()
    assert report.finalized_at is not None

    edit = owner_api.patch(f"/api/reports/{report.pk}/", {"title": "Changed"})
    assert edit.status_code == 403
    assert owner_api.delete(f"/api/reports/{report.pk}/").status_code == 403

    grant.title = "Renamed after finalization"
    grant.save()
    snapshot = owner_api.get(f"/api/reports/{report.pk}/data/").data
    assert snapshot["grant"] == "Community health"


def test_protected_deletes_return_400(owner_api, workspace):
    user, org, donor, grant = workspace
    response = owner_api.delete(f"/api/donors/{donor.pk}/")
    assert response.status_code == 400
    assert Donor.objects.filter(pk=donor.pk).exists()

    make_report(grant, user)
    grant_delete = owner_api.delete(f"/api/grants/{grant.pk}/")
    assert grant_delete.status_code == 400
    assert Grant.objects.filter(pk=grant.pk).exists()


def test_programs_endpoint(owner_api, workspace):
    _user, org, _donor, _grant = workspace
    payload = {
        "organization": org.pk,
        "title": "Clean water",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "amount": "20000.00",
        "currency": "USD",
    }
    created = owner_api.post("/api/programs/", payload, format="json")
    assert created.status_code == 201
    bad = owner_api.post(
        "/api/programs/", {**payload, "title": "Backwards", "end_date": "2025-01-01"}, format="json"
    )
    assert bad.status_code == 400
    assert owner_api.get("/api/programs/").data["count"] == 1
    assert Program.objects.filter(organization=org).count() == 1


def test_report_filters(owner_api, workspace):
    user, org, donor, grant = workspace
    make_report(grant, user, title="Draft report")
    finalized = make_report(grant, user, title="Done report")
    finalized.snapshot = {"ok": True}
    finalized.finalized_at = finalized.created_at
    finalized.save()
    assert owner_api.get("/api/reports/?finalized=true").data["count"] == 1
    assert owner_api.get("/api/reports/?finalized=false").data["count"] == 1
    assert owner_api.get(f"/api/reports/?grant={grant.pk}").data["count"] == 2


def test_program_funding_endpoints(owner_api, workspace):
    _user, org, donor, grant = workspace
    program = make_program(org)
    other_program = make_program(org, title="Nutrition")
    second_grant = make_grant(org, donor, "GR-2")

    created = owner_api.post(
        "/api/program-funding/",
        {"program": program.pk, "grant": grant.pk, "amount": "1200.00"},
        format="json",
    )
    assert created.status_code == 201
    assert created.data["currency"] == "USD"
    assert created.data["grant_title"] == grant.title
    assert created.data["donor_name"] == donor.name
    funding_id = created.data["id"]

    duplicate = owner_api.post(
        "/api/program-funding/",
        {"program": program.pk, "grant": grant.pk, "amount": "50.00"},
        format="json",
    )
    assert duplicate.status_code == 400

    negative = owner_api.post(
        "/api/program-funding/",
        {"program": other_program.pk, "grant": second_grant.pk, "amount": "-5.00"},
        format="json",
    )
    assert negative.status_code == 400

    assert owner_api.get(f"/api/program-funding/?program={program.pk}").data["count"] == 1
    assert owner_api.get(f"/api/program-funding/?program={other_program.pk}").data["count"] == 0
    assert owner_api.get(f"/api/program-funding/?grant={grant.pk}").data["count"] == 1
    assert owner_api.get("/api/program-funding/?q=Community").data["count"] == 1

    updated = owner_api.patch(
        f"/api/program-funding/{funding_id}/", {"amount": "1500.50"}, format="json"
    )
    assert updated.status_code == 200
    assert updated.data["amount"] == "1500.50"

    assert (
        owner_api.patch(
            f"/api/program-funding/{funding_id}/", {"program": other_program.pk}, format="json"
        ).status_code
        == 400
    )
    assert (
        owner_api.patch(
            f"/api/program-funding/{funding_id}/", {"grant": second_grant.pk}, format="json"
        ).status_code
        == 400
    )

    assert owner_api.delete(f"/api/program-funding/{funding_id}/").status_code == 204
    assert not ProgramFunding.objects.filter(pk=funding_id).exists()


def test_program_funding_rules_and_access(api, owner_api, workspace, django_user_model):
    user, org, donor, grant = workspace
    program = make_program(org)

    other_org = Organization.objects.create(name="Other org")
    Membership.objects.create(user=user, organization=other_org, role="owner")
    other_donor = Donor.objects.create(organization=other_org, name="Elsewhere donor")
    other_grant = make_grant(other_org, other_donor, "GR-OTHER")
    cross_org = owner_api.post(
        "/api/program-funding/",
        {"program": program.pk, "grant": other_grant.pk, "amount": "100.00"},
        format="json",
    )
    assert cross_org.status_code == 400

    eur_grant = make_grant(org, donor, "GR-EUR", currency="EUR")
    mismatch = owner_api.post(
        "/api/program-funding/",
        {"program": program.pk, "grant": eur_grant.pk, "amount": "100.00"},
        format="json",
    )
    assert mismatch.status_code == 400

    other_program = make_program(other_org, title="Other program")
    private = ProgramFunding.objects.create(program=other_program, grant=other_grant, amount=10)
    assert owner_api.get(f"/api/program-funding/{private.pk}/").status_code == 200

    outsider_org = Organization.objects.create(name="Outsider org")
    outsider_donor = Donor.objects.create(organization=outsider_org, name="Outsider donor")
    outsider_grant = make_grant(outsider_org, outsider_donor, "GR-OUT")
    outsider_program = make_program(outsider_org, title="Outsider program")
    hidden = ProgramFunding.objects.create(
        program=outsider_program, grant=outsider_grant, amount=10
    )
    assert owner_api.get(f"/api/program-funding/{hidden.pk}/").status_code == 404

    funding = ProgramFunding.objects.create(program=program, grant=grant, amount=10)
    assert owner_api.get("/api/program-funding/").data["count"] == 2

    viewer = django_user_model.objects.create_user(username="viewer", password="viewer-pass-12345")
    Membership.objects.create(user=viewer, organization=org, role="viewer")
    api.force_login(viewer)
    assert api.get("/api/program-funding/").data["count"] == 1
    assert api.get(f"/api/program-funding/{funding.pk}/").status_code == 200
    assert (
        api.post(
            "/api/program-funding/",
            {"program": program.pk, "grant": grant.pk, "amount": "1.00"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        api.patch(
            f"/api/program-funding/{funding.pk}/", {"amount": "1.00"}, format="json"
        ).status_code
        == 403
    )
    assert api.delete(f"/api/program-funding/{funding.pk}/").status_code == 403


def test_program_funding_delete_protects_scheduled_reports(owner_api, workspace):
    _user, org, donor, grant = workspace
    program = make_program(org)
    funding = ProgramFunding.objects.create(program=program, grant=grant, amount=1000)
    ProgramReport.objects.create(
        program=program,
        donor=donor,
        start=date(2026, 1, 1),
        end=date(2026, 6, 30),
        due=date(2026, 7, 31),
    )

    blocked = owner_api.delete(f"/api/program-funding/{funding.pk}/")
    assert blocked.status_code == 400
    assert ProgramFunding.objects.filter(pk=funding.pk).exists()

    second_grant = make_grant(org, donor, "GR-2")
    second_funding = ProgramFunding.objects.create(program=program, grant=second_grant, amount=500)
    assert owner_api.delete(f"/api/program-funding/{funding.pk}/").status_code == 204
    assert owner_api.delete(f"/api/program-funding/{second_funding.pk}/").status_code == 400


def test_api_token_lifecycle(owner_api, workspace):
    user, org, _donor, _grant = workspace
    created = owner_api.post("/api/tokens/", {"name": "CI import"}, format="json")
    assert created.status_code == 201
    raw = created.data["token"]
    token_id = created.data["id"]
    assert raw.startswith("tola_")
    assert created.data["name"] == "CI import"

    token = ApiToken.objects.get(pk=token_id)
    assert token.user == user
    assert token.prefix == raw.split("_")[1]
    assert raw not in token.token_hash
    assert len(token.token_hash) == 64

    listing = owner_api.get("/api/tokens/")
    assert listing.status_code == 200
    assert [row["id"] for row in listing.data["results"]] == [token_id]
    assert "token" not in listing.data["results"][0]

    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    grants = api.get("/api/grants/")
    assert grants.status_code == 200
    assert grants.data["count"] == 1
    assert api.get("/api/me/").data["username"] == user.username
    created_donor = api.post("/api/donors/", {"organization": org.pk, "name": "Via token"})
    assert created_donor.status_code == 201
    token.refresh_from_db()
    assert token.last_used_at is not None

    # Token management needs a password or browser session.
    second = api.post("/api/tokens/", {"name": "Shadow"}, format="json")
    assert second.status_code == 403
    assert api.delete(f"/api/tokens/{token_id}/").status_code == 403

    assert owner_api.delete(f"/api/tokens/{token_id}/").status_code == 204
    assert not ApiToken.objects.filter(pk=token_id).exists()
    assert api.get("/api/grants/").status_code == 401


def test_api_token_keeps_role_and_tenant_boundaries(api, workspace, django_user_model):
    user, org, _donor, _grant = workspace
    api.force_login(user)
    owner_raw = api.post("/api/tokens/", {"name": "Owner CLI"}, format="json").data["token"]
    owner_token = ApiToken.objects.get(user=user)

    viewer = django_user_model.objects.create_user(username="viewer", password="viewer-pass-12345")
    Membership.objects.create(user=viewer, organization=org, role="viewer")
    viewer_client = APIClient()
    viewer_client.force_login(viewer)
    viewer_raw = viewer_client.post("/api/tokens/", {"name": "Viewer CLI"}, format="json").data[
        "token"
    ]
    viewer_client.logout()
    viewer_client.credentials(HTTP_AUTHORIZATION=f"Bearer {viewer_raw}")
    assert viewer_client.get("/api/grants/").data["count"] == 1
    assert (
        viewer_client.post("/api/donors/", {"organization": org.pk, "name": "No"}).status_code
        == 403
    )

    outsider = django_user_model.objects.create_user(
        username="outsider", password="outsider-pass-12345"
    )
    outsider_client = APIClient()
    outsider_client.force_login(outsider)
    outsider_raw = outsider_client.post(
        "/api/tokens/", {"name": "Outsider CLI"}, format="json"
    ).data["token"]
    outsider_client.logout()
    outsider_client.credentials(HTTP_AUTHORIZATION=f"Bearer {outsider_raw}")
    assert outsider_client.get("/api/grants/").data["count"] == 0
    assert outsider_client.get("/api/organizations/").data["count"] == 0
    assert outsider_client.get("/api/tokens/").data["count"] == 1
    assert outsider_client.delete(f"/api/tokens/{owner_token.pk}/").status_code == 403

    outsider_session = APIClient()
    outsider_session.force_login(outsider)
    assert outsider_session.delete(f"/api/tokens/{owner_token.pk}/").status_code == 404
    assert ApiToken.objects.filter(pk=owner_token.pk).exists()

    owner_client = APIClient()
    owner_client.credentials(HTTP_AUTHORIZATION=f"Bearer {owner_raw}")
    assert owner_client.get("/api/tokens/").data["count"] == 1
    assert owner_client.get(f"/api/tokens/{owner_token.pk}/").status_code == 200
    assert owner_client.delete(f"/api/tokens/{owner_token.pk}/").status_code == 403

    owner_session = APIClient()
    owner_session.force_login(user)
    viewer_token = ApiToken.objects.get(user=viewer)
    assert owner_session.delete(f"/api/tokens/{viewer_token.pk}/").status_code == 404
    assert ApiToken.objects.filter(pk=viewer_token.pk).exists()


def test_api_token_rejects_bad_credentials_and_inactive_users(api, workspace):
    user, _org, _donor, _grant = workspace
    api.force_login(user)
    raw = api.post("/api/tokens/", {"name": "CLI"}, format="json").data["token"]
    api.logout()

    prefix, secret = raw.rsplit("_", 1)
    bad_headers = [
        "Bearer",
        "Bearer not-a-token",
        f"Bearer {raw[:18]}",
        f"Bearer {prefix}_wrong-secret",
        f"Bearer tola_00000000_{secret}",
        f"Bearer tola {prefix} {secret}",
        f"Token {raw}",
    ]
    for header in bad_headers:
        response = api.get("/api/grants/", HTTP_AUTHORIZATION=header)
        assert response.status_code == 401, header

    api.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert api.get("/api/grants/").status_code == 200
    user.is_active = False
    user.save(update_fields=["is_active"])
    assert api.get("/api/grants/").status_code == 401
