
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Admin
from elections.models import Election
from voters.models import Voter, Eligibility


def create_admin(role="election_admin"):
    return Admin.objects.create_user(
        username=f"voter_{role}",
        email=f"voter_{role}@example.com",
        password="Pass#12345",
        role=role,
    )


def create_election(admin, status="draft"):
    now = timezone.now()
    return Election.objects.create(
        title="Voter Test Election",
        start_time=now - timedelta(hours=1),
        end_time=now + timedelta(hours=2),
        status=status,
        created_by=admin,
    )


@pytest.mark.django_db
def test_election_admin_can_register_voter():
    admin = create_admin()
    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.post(
        reverse("voter-list"),
        {
            "voter_code": "VT001",
            "full_name": "Test Voter",
            "email": "vt001@example.com",
            "department": "IT",
            "is_active": True,
        },
        format="json",
    )

    assert response.status_code == 201
    assert Voter.objects.filter(voter_code="VT001").exists()


@pytest.mark.django_db
def test_auditor_can_list_but_cannot_register_voter():
    auditor = create_admin("auditor")
    client = APIClient()
    client.force_authenticate(user=auditor)

    list_response = client.get(reverse("voter-list"))
    assert list_response.status_code == 200

    create_response = client.post(
        reverse("voter-list"),
        {
            "voter_code": "VT002",
            "full_name": "Unauthorized Voter",
            "email": "vt002@example.com",
        },
        format="json",
    )

    assert create_response.status_code == 403
    assert not Voter.objects.filter(voter_code="VT002").exists()


@pytest.mark.django_db
def test_only_org_admin_can_update_voter():
    org_admin = create_admin("org_admin")

    voter = Voter.objects.create(
        voter_code="VT003",
        full_name="Original Name",
        email="vt003@example.com",
    )

    client = APIClient()
    client.force_authenticate(user=create_admin("election_admin"))

    response = client.patch(
        reverse("voter-detail", kwargs={"pk": voter.id}),
        {"full_name": "Changed Name"},
        format="json",
    )

    assert response.status_code == 403

    voter.refresh_from_db()
    assert voter.full_name == "Original Name"

    client.force_authenticate(user=org_admin)

    response = client.patch(
        reverse("voter-detail", kwargs={"pk": voter.id}),
        {"full_name": "Changed Name"},
        format="json",
    )

    assert response.status_code == 200

    voter.refresh_from_db()
    assert voter.full_name == "Changed Name"


@pytest.mark.django_db
def test_org_admin_can_import_voters_from_csv():
    admin = create_admin("org_admin")
    client = APIClient()
    client.force_authenticate(user=admin)

    csv_content = (
        "voter_code,full_name,email,department\n"
        "CSV001,First Voter,first@example.com,IT\n"
        "CSV002,Second Voter,second@example.com,Sales\n"
    )

    uploaded_file = SimpleUploadedFile(
        "voters.csv",
        csv_content.encode("utf-8"),
        content_type="text/csv",
    )

    response = client.post(
        "/api/voters/import",
        {"file": uploaded_file},
        format="multipart",
    )

    assert response.status_code == 200
    assert response.data["created"] == 2
    assert response.data["skipped"] == 0
    assert Voter.objects.filter(voter_code__startswith="CSV").count() == 2


@pytest.mark.django_db
def test_csv_import_skips_existing_voter_codes():
    admin = create_admin("org_admin")

    Voter.objects.create(
        voter_code="CSV003",
        full_name="Existing Voter",
        email="existing@example.com",
    )

    client = APIClient()
    client.force_authenticate(user=admin)

    csv_content = (
        "voter_code,full_name,email,department\n"
        "CSV003,Duplicate Voter,duplicate@example.com,IT\n"
        "CSV004,New Voter,new@example.com,Sales\n"
    )

    uploaded_file = SimpleUploadedFile(
        "voters.csv",
        csv_content.encode("utf-8"),
        content_type="text/csv",
    )

    response = client.post(
        "/api/voters/import",
        {"file": uploaded_file},
        format="multipart",
    )

    assert response.status_code == 200
    assert response.data["created"] == 1
    assert response.data["skipped"] == 1
    assert Voter.objects.filter(voter_code="CSV003").count() == 1
    assert Voter.objects.filter(voter_code="CSV004").exists()


@pytest.mark.django_db
def test_only_org_admin_can_import_csv():
    admin = create_admin("election_admin")
    client = APIClient()
    client.force_authenticate(user=admin)

    uploaded_file = SimpleUploadedFile(
        "voters.csv",
        b"voter_code,full_name,email\nCSV005,Test,test@example.com\n",
        content_type="text/csv",
    )

    response = client.post(
        "/api/voters/import",
        {"file": uploaded_file},
        format="multipart",
    )

    assert response.status_code == 403
    assert not Voter.objects.filter(voter_code="CSV005").exists()


@pytest.mark.django_db
def test_election_admin_can_add_eligible_voters():
    admin = create_admin()
    election = create_election(admin)

    voter = Voter.objects.create(
        voter_code="VT006",
        full_name="Eligible Voter",
        email="vt006@example.com",
    )

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.post(
        f"/api/elections/{election.id}/eligible-voters",
        {"voter_ids": [voter.id]},
        format="json",
    )

    assert response.status_code == 200
    assert response.data["added"] == 1

    assert Eligibility.objects.filter(
        election=election,
        voter=voter,
        is_eligible=True,
    ).exists()


@pytest.mark.django_db
def test_published_election_cannot_change_eligibility():
    admin = create_admin()
    election = create_election(admin, status="published")

    voter = Voter.objects.create(
        voter_code="VT007",
        full_name="Published Election Voter",
        email="vt007@example.com",
    )

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.post(
        f"/api/elections/{election.id}/eligible-voters",
        {"voter_ids": [voter.id]},
        format="json",
    )

    assert response.status_code == 400
    assert not Eligibility.objects.filter(
        election=election,
        voter=voter,
    ).exists()


@pytest.mark.django_db
def test_eligibility_check_returns_correct_status():
    admin = create_admin()
    election = create_election(admin)

    eligible_voter = Voter.objects.create(
        voter_code="VT008",
        full_name="Eligible Voter",
        email="vt008@example.com",
    )

    inactive_voter = Voter.objects.create(
        voter_code="VT009",
        full_name="Inactive Voter",
        email="vt009@example.com",
        is_active=False,
    )

    Eligibility.objects.create(
        voter=eligible_voter,
        election=election,
        is_eligible=True,
    )

    client = APIClient()
    client.force_authenticate(user=admin)

    url = f"/api/elections/{election.id}/eligibility/check"

    response = client.get(url, {"voter_code": "VT008"})
    assert response.status_code == 200
    assert response.data["eligible"] is True

    response = client.get(url, {"voter_code": "VT009"})
    assert response.status_code == 200
    assert response.data["eligible"] is False
    assert response.data["reason"] == "Not an active member"

    response = client.get(url, {"voter_code": "UNKNOWN"})
    assert response.status_code == 200
    assert response.data["eligible"] is False
    assert response.data["reason"] == "Voter ID not found"
