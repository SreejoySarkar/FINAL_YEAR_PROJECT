from django.conf import settings
from django.db import models
from django.utils import timezone


class ElectionResult(models.Model):
    election = models.OneToOneField(
        "elections.Election",
        on_delete=models.CASCADE,
        related_name="result"
    )

    tally = models.JSONField()
    total_votes = models.PositiveIntegerField()
    eligible_voters = models.PositiveIntegerField()
    winner_ids = models.JSONField(default=list)
    verification = models.JSONField()

    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL
    )

    finalized_at = models.DateTimeField(default=timezone.now)
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)


class DemoElectionHistory(models.Model):
    """
    Stores imported historical demonstration results.
    These are NOT verified ballots from the live voting system.
    """

    election = models.OneToOneField(
        "elections.Election",
        on_delete=models.CASCADE,
        related_name="demo_history"
    )

    source_name = models.CharField(
        max_length=150,
        default="Corporate Office Demo Dataset"
    )

    data_label = models.CharField(
        max_length=100,
        default="Imported demonstration history - not cryptographically verified"
    )

    historical_tally = models.JSONField(default=dict)
    historical_total_votes = models.PositiveIntegerField()
    historical_eligible_voters = models.PositiveIntegerField()

    historical_winner_source_ids = models.JSONField(default=list)
    candidate_departments = models.JSONField(default=dict)

    historical_voted_count = models.PositiveIntegerField(default=0)

    source_verification_label = models.CharField(
        max_length=100,
        default="demo_verified"
    )

    historical_finalized_at = models.DateTimeField(
        null=True,
        blank=True
    )

    historical_published_at = models.DateTimeField(
        null=True,
        blank=True
    )

    imported_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Demo history: {self.election.title}"