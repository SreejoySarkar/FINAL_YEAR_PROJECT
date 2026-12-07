
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Admin
from elections.models import Election, Candidate
from voters.models import Voter, Eligibility
from voting.helpers import create_token_row


def create_admin(role="election_admin"):
    return Admin.objects.create_user(
        username=f"test_{role}",
        email=f"test_{role}@example.com",
        password="Pass#12345",
        role=role,
    )


def create_election(admin, status="draft"):
    now = timezone.now()
    return Election.objects.create(
        title="Test Election",
        description="Election API test",
        start_time=now - timedelta(hours=1),
        end_time=now + timedelta(hours=2),
        status=status,
        created_by=admin,
    )


@pytest.mark.django_db
def test_election_admin_can_create_election():
    admin = create_admin()
    client = APIClient()
    client.force_authenticate(user=admin)

    now = timezone.now()

    response = client.post(
        reverse("election-list"),
        {
            "title": "New Test Election",
            "description": "Testing election creation",
            "eligibility_criteria": "Registered voters",
            "start_time": (now + timedelta(hours=1)).isoformat(),
            "end_time": (now + timedelta(hours=3)).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 201
    assert Election.objects.filter(title="New Test Election").exists()


@pytest.mark.django_db
def test_auditor_can_list_but_cannot_create_election():
    auditor = create_admin("auditor")
    client = APIClient()
    client.force_authenticate(user=auditor)

    list_response = client.get(reverse("election-list"))
    assert list_response.status_code == 200

    now = timezone.now()
    create_response = client.post(
        reverse("election-list"),
        {
            "title": "Unauthorized Election",
            "start_time": (now + timedelta(hours=1)).isoformat(),
            "end_time": (now + timedelta(hours=2)).isoformat(),
        },
        format="json",
    )

    assert create_response.status_code == 403
    assert not Election.objects.filter(
        title="Unauthorized Election"
    ).exists()


@pytest.mark.django_db
def test_invalid_election_dates_are_rejected():
    admin = create_admin()
    client = APIClient()
    client.force_authenticate(user=admin)

    now = timezone.now()

    response = client.post(
        reverse("election-list"),
        {
            "title": "Invalid Election",
            "start_time": (now + timedelta(hours=3)).isoformat(),
            "end_time": (now + timedelta(hours=1)).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 400
    assert not Election.objects.filter(
        title="Invalid Election"
    ).exists()


@pytest.mark.django_db
def test_election_admin_can_edit_draft_election():
    admin = create_admin()
    election = create_election(admin)

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.patch(
        reverse("election-detail", kwargs={"pk": election.id}),
        {"title": "Updated Election"},
        format="json",
    )

    assert response.status_code == 200

    election.refresh_from_db()
    assert election.title == "Updated Election"


@pytest.mark.django_db
def test_published_election_cannot_be_edited():
    admin = create_admin()
    election = create_election(admin, status="published")

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.patch(
        reverse("election-detail", kwargs={"pk": election.id}),
        {"title": "Changed Election"},
        format="json",
    )

    assert response.status_code == 400

    election.refresh_from_db()
    assert election.title == "Test Election"


@pytest.mark.django_db
def test_publish_requires_candidates_eligible_voters_and_qr_tokens():
    admin = create_admin()
    election = create_election(admin)

    Candidate.objects.create(election=election, name="Candidate A")
    Candidate.objects.create(election=election, name="Candidate B")

    client = APIClient()
    client.force_authenticate(user=admin)

    publish_url = reverse(
        "election-publish",
        kwargs={"pk": election.id},
    )

    # Publishing must fail without eligible voters.
    response = client.post(publish_url)
    assert response.status_code == 400

    voter = Voter.objects.create(
        voter_code="TEST001",
        full_name="Test Voter",
        email="testvoter@example.com",
    )

    Eligibility.objects.create(
        voter=voter,
        election=election,
        is_eligible=True,
    )

    # Publishing must fail without a QR token.
    response = client.post(publish_url)
    assert response.status_code == 400

    create_token_row(election, voter)

    # Publishing should now succeed.
    response = client.post(publish_url)
    assert response.status_code == 200

    election.refresh_from_db()
    assert election.status == "published"


@pytest.mark.django_db
def test_only_published_election_can_be_closed():
    admin = create_admin()
    election = create_election(admin)

    client = APIClient()
    client.force_authenticate(user=admin)

    close_url = reverse(
        "election-close",
        kwargs={"pk": election.id},
    )

    # A draft election cannot be closed.
    response = client.post(close_url)
    assert response.status_code == 400

    election.status = "published"
    election.save(update_fields=["status"])

    response = client.post(close_url)
    assert response.status_code == 200

    election.refresh_from_db()
    assert election.status == "closed"


@pytest.mark.django_db
def test_candidate_cannot_be_added_to_published_election():
    admin = create_admin()
    election = create_election(admin, status="published")

    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.post(
        reverse("candidate-list"),
        {
            "election": election.id,
            "name": "Late Candidate",
            "description": "Should not be added",
        },
        format="json",
    )

    assert response.status_code == 400
    assert not Candidate.objects.filter(
        name="Late Candidate",
        election=election,
    ).exists()
