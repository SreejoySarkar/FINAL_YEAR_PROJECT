import json
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction
from django.contrib.auth import get_user_model

from elections.models import Election, Candidate
from voters.models import Voter, Eligibility
from results.models import DemoElectionHistory


SOURCE_DB = "dataset"
TARGET_DB = "default"

ELECTION_TITLE = "2026 Corporate Office Employee Council Election"


class Command(BaseCommand):
    help = "Safely import the corporate office demonstration election."

    def add_arguments(self, parser):
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Actually import the dataset. Without this option, only a dry-run is performed.",
        )

    def handle(self, *args, **options):
        commit = options["commit"]

        self.stdout.write("Reading corporate source dataset...")

        # 1. Read the source election.
        source_elections = list(
            Election.objects.using(SOURCE_DB).filter(
                title=ELECTION_TITLE
            )
        )

        if len(source_elections) != 1:
            raise CommandError(
                f"Expected exactly one source election; found {len(source_elections)}."
            )

        source_election = source_elections[0]

        # 2. Read source candidates and their departments.
        source_candidates = list(
            Candidate.objects.using(SOURCE_DB)
            .filter(election_id=source_election.id)
            .order_by("id")
        )

        with connections[SOURCE_DB].cursor() as cursor:
            cursor.execute(
                """
                SELECT id, department
                FROM elections_candidate
                WHERE election_id = %s
                ORDER BY id
                """,
                [source_election.id],
            )
            candidate_departments = {
                str(row[0]): row[1] or ""
                for row in cursor.fetchall()
            }

        # 3. Read source voters and eligibility.
        source_voters = list(
            Voter.objects.using(SOURCE_DB).filter(
                id__in=Voter.objects.using(SOURCE_DB).values("id")
            ).order_by("id")
        )

        source_eligibilities = list(
            Eligibility.objects.using(SOURCE_DB)
            .filter(election_id=source_election.id)
            .order_by("id")
        )

        # 4. Read the historical result directly.
        # The source verification column is text, not live cryptographic proof.
        with connections[SOURCE_DB].cursor() as cursor:
            cursor.execute(
                """
                SELECT tally, total_votes, eligible_voters,
                       winner_ids, verification, finalized_at,
                       is_published, published_at
                FROM results_electionresult
                WHERE election_id = %s
                """,
                [source_election.id],
            )
            result_row = cursor.fetchone()

        if result_row is None:
            raise CommandError("No historical result was found.")

        (
            tally,
            total_votes,
            eligible_voters,
            winner_ids,
            verification_label,
            finalized_at,
            is_published,
            published_at,
        ) = result_row

        # Convert PostgreSQL JSON strings into Python objects.
        if isinstance(tally, str):
            tally = json.loads(tally)

        if isinstance(winner_ids, str):
            winner_ids = json.loads(winner_ids)

        # 5. Validate the source data.
        if not source_candidates or not source_voters:
            raise CommandError("Source candidates or voters are missing.")

        if len({v.voter_code for v in source_voters}) != len(source_voters):
            raise CommandError("Duplicate voter codes exist in the source.")

        if len({v.email.casefold() for v in source_voters}) != len(source_voters):
            raise CommandError("Duplicate emails exist in the source.")

        voter_ids = {v.id for v in source_voters}

        for eligibility in source_eligibilities:
            if eligibility.voter_id not in voter_ids:
                raise CommandError(
                    f"Eligibility record {eligibility.id} references a missing voter."
                )

        candidate_ids = {c.id for c in source_candidates}

        if any(str(key) not in {str(cid) for cid in candidate_ids} for key in tally):
            raise CommandError("Historical tally contains an unknown candidate ID.")

        if sum(tally.values()) != total_votes:
            raise CommandError("Historical tally does not match total votes.")

        if eligible_voters != sum(
            1 for e in source_eligibilities if e.is_eligible
        ):
            raise CommandError(
                "Historical eligible-voter count does not match source eligibility."
            )

        historical_voted_count = sum(
            1 for e in source_eligibilities if e.has_voted
        )

        if historical_voted_count != total_votes:
            raise CommandError(
                "Historical voted count does not match the historical result."
            )

        # 6. Check the destination election and administrator.
        if Election.objects.using(TARGET_DB).filter(
            title__iexact=ELECTION_TITLE
        ).exists():
            raise CommandError(
                "An election with this title already exists in the main database. Nothing imported."
            )

        Admin = get_user_model()

        admin = Admin.objects.using(TARGET_DB).filter(
            username="demo_election_admin",
            role="election_admin",
            is_active=True,
        ).first()

        if admin is None:
            raise CommandError(
                "The active demo_election_admin account was not found."
            )

        # 7. Check destination voter conflicts.
        existing_codes = set(
            Voter.objects.using(TARGET_DB).values_list(
                "voter_code", flat=True
            )
        )

        existing_emails = {
            email.casefold()
            for email in Voter.objects.using(TARGET_DB).values_list(
                "email", flat=True
            )
        }

        source_codes = {v.voter_code for v in source_voters}
        source_emails = {v.email.casefold() for v in source_voters}

        code_conflicts = source_codes & existing_codes
        email_conflicts = source_emails & existing_emails

        if code_conflicts or email_conflicts:
            raise CommandError(
                f"Voter conflicts found. Codes: {len(code_conflicts)}, "
                f"emails: {len(email_conflicts)}. Nothing imported."
            )

        # 8. Display the import preview.
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("SOURCE DATA VALIDATED"))
        self.stdout.write(f"Election: {ELECTION_TITLE}")
        self.stdout.write(f"Candidates: {len(source_candidates)}")
        self.stdout.write(f"Voters: {len(source_voters)}")
        self.stdout.write(f"Eligibility records: {len(source_eligibilities)}")
        self.stdout.write(f"Eligible voters: {eligible_voters}")
        self.stdout.write(f"Historical votes: {total_votes}")
        self.stdout.write(f"Historical voted count: {historical_voted_count}")
        self.stdout.write(
            f"Historical turnout: {total_votes / eligible_voters * 100:.1f}%"
        )
        self.stdout.write("Destination election conflicts: 0")
        self.stdout.write("Voter conflicts: 0")
        self.stdout.write("Live ballots to import: 0")
        self.stdout.write("Audit logs to import: 0")

        if not commit:
            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    "DRY RUN ONLY. No destination records were created."
                )
            )
            self.stdout.write(
                "Review this output before running again with --commit."
            )
            return

        # 9. Import everything in one transaction.
        with transaction.atomic(using=TARGET_DB):
            target_election = Election.objects.using(TARGET_DB).create(
                title=source_election.title,
                description=source_election.description,
                eligibility_criteria=source_election.eligibility_criteria,
                start_time=source_election.start_time,
                end_time=source_election.end_time,
                status="closed",
                created_by=admin,
            )

            voter_map = {}

            for source_voter in source_voters:
                new_voter = Voter.objects.using(TARGET_DB).create(
                    voter_code=source_voter.voter_code,
                    full_name=source_voter.full_name,
                    email=source_voter.email,
                    department=source_voter.department,
                    is_active=source_voter.is_active,
                )
                voter_map[source_voter.id] = new_voter

            for source_candidate in source_candidates:
                Candidate.objects.using(TARGET_DB).create(
                    election=target_election,
                    name=source_candidate.name,
                    description=source_candidate.description,
                )

            for source_eligibility in source_eligibilities:
                Eligibility.objects.using(TARGET_DB).create(
                    voter=voter_map[source_eligibility.voter_id],
                    election=target_election,
                    is_eligible=source_eligibility.is_eligible,
                    has_voted=False,
                    voted_at=None,
                )

            DemoElectionHistory.objects.using(TARGET_DB).create(
                election=target_election,
                historical_tally=tally,
                historical_total_votes=total_votes,
                historical_eligible_voters=eligible_voters,
                historical_winner_source_ids=winner_ids,
                candidate_departments=candidate_departments,
                historical_voted_count=historical_voted_count,
                source_verification_label=str(verification_label),
                historical_finalized_at=finalized_at,
                historical_published_at=published_at,
            )

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS("Corporate demonstration dataset imported successfully.")
        )
        self.stdout.write(f"New election ID: {target_election.id}")
        self.stdout.write("Historical result stored separately.")
        self.stdout.write("No ballots or audit logs were imported.")
