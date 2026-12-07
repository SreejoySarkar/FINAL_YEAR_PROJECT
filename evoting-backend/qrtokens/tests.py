
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Admin
from elections.models import Election
from voters.models import Voter, Eligibility
from qrtokens.models import QRToken


def create_admin(role="election_admin"):
    return Admin.objects.create_user(
        username=f"qr_{role}",
        email=f"qr_{role}@example.com",
        password="Pass#12345",
        role=role,
    )


def create_election(admin, status="draft"):
    now = timezone.now()
    return Election.objects.create(
        title="QR Test Election",
        start_time=now - timedelta(hours=1),
        end_time=now + timedelta(hours=2),
        status=status,
        created_by=admin,
    )


@pytest.mark.django_db
def test_election_admin_can_generate_qr_tokens(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)

    admin = create_admin()
    election = create_election(admin)

    voter = Voter.objects.create(
        voter_code="QR001",
        full_name="QR Test Voter",
        email="qr001@example.com",
    )

    Eligibility.objects.create(
        voter=voter,
        election=election,
        is_eligible=True,
    )

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.post(
        f"/api/elections/{election.id}/generate-qr"
    )

    assert response.status_code == 200
    assert response.data["created"] == 1
    assert response.data["total"] == 1
    assert QRToken.objects.filter(election=election).count() == 1


@pytest.mark.django_db
def test_qr_generation_skips_inactive_and_ineligible_voters(
    settings, tmp_path
):
    settings.MEDIA_ROOT = str(tmp_path)

    admin = create_admin()
    election = create_election(admin)

    active_voter = Voter.objects.create(
        voter_code="QR002",
        full_name="Active Voter",
        email="qr002@example.com",
    )

    inactive_voter = Voter.objects.create(
        voter_code="QR003",
        full_name="Inactive Voter",
        email="qr003@example.com",
        is_active=False,
    )

    ineligible_voter = Voter.objects.create(
        voter_code="QR004",
        full_name="Ineligible Voter",
        email="qr004@example.com",
    )

    Eligibility.objects.create(
        voter=active_voter,
        election=election,
        is_eligible=True,
    )

    Eligibility.objects.create(
        voter=inactive_voter,
        election=election,
        is_eligible=True,
    )

    Eligibility.objects.create(
        voter=ineligible_voter,
        election=election,
        is_eligible=False,
    )

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.post(
        f"/api/elections/{election.id}/generate-qr"
    )

    assert response.status_code == 200
    assert response.data["created"] == 1
    assert QRToken.objects.filter(election=election).count() == 1
    assert QRToken.objects.filter(
        election=election,
        voter=active_voter,
    ).exists()


@pytest.mark.django_db
def test_repeated_qr_generation_does_not_create_duplicates(
    settings, tmp_path
):
    settings.MEDIA_ROOT = str(tmp_path)

    admin = create_admin()
    election = create_election(admin)

    voter = Voter.objects.create(
        voter_code="QR005",
        full_name="Repeat Test Voter",
        email="qr005@example.com",
    )

    Eligibility.objects.create(voter=voter, election=election)

    client = APIClient()
    client.force_authenticate(user=admin)

    url = f"/api/elections/{election.id}/generate-qr"

    first = client.post(url)
    second = client.post(url)

    assert first.status_code == 200
    assert first.data["created"] == 1

    assert second.status_code == 200
    assert second.data["created"] == 0
    assert second.data["total"] == 1

    assert QRToken.objects.filter(election=election).count() == 1


@pytest.mark.django_db
def test_qr_generation_is_blocked_after_publishing():
    admin = create_admin()
    election = create_election(admin, status="published")

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.post(
        f"/api/elections/{election.id}/generate-qr"
    )

    assert response.status_code == 400
    assert QRToken.objects.filter(election=election).count() == 0


@pytest.mark.django_db
def test_auditor_cannot_generate_qr_tokens():
    auditor = create_admin("auditor")
    election = create_election(auditor)

    client = APIClient()
    client.force_authenticate(user=auditor)

    response = client.post(
        f"/api/elections/{election.id}/generate-qr"
    )

    assert response.status_code == 403


@pytest.mark.django_db
def test_org_admin_can_download_qr_image(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)

    admin = create_admin()
    election = create_election(admin)

    voter = Voter.objects.create(
        voter_code="QR006",
        full_name="Download Test Voter",
        email="qr006@example.com",
    )

    Eligibility.objects.create(voter=voter, election=election)

    from qrtokens.services import issue_token
    token = issue_token(election, voter)

    assert token.qr_image.name

    client = APIClient()
    client.force_authenticate(user=create_admin("org_admin"))

    response = client.get(
        f"/api/elections/{election.id}/voters/{voter.id}/qr"
    )

    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"

    image_data = b"".join(response.streaming_content)
    assert image_data.startswith(b"\x89PNG")
    response.close()


@pytest.mark.django_db
def test_auditor_cannot_download_qr_image(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)

    admin = create_admin()
    election = create_election(admin)

    voter = Voter.objects.create(
        voter_code="QR007",
        full_name="Protected QR Voter",
        email="qr007@example.com",
    )

    from qrtokens.services import issue_token
    issue_token(election, voter)

    client = APIClient()
    client.force_authenticate(user=create_admin("auditor"))

    response = client.get(
        f"/api/elections/{election.id}/voters/{voter.id}/qr"
    )

    assert response.status_code == 403
