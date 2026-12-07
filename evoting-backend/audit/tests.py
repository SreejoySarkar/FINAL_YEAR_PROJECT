from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import close_old_connections, connections
from django.test import TransactionTestCase, TestCase

from audit.models import AuditLog, AuditRecoveryCheckpoint
from audit.services import (
    compute_hash,
    log_event,
    verify_chain,
    verify_after_checkpoint,
)

class AuditLogConcurrencyTests(TransactionTestCase):

    reset_sequences = True

    def test_concurrent_events_form_a_valid_chain(self):
        number_of_events = 8
        barrier = Barrier(number_of_events)

        def create_event(worker_number):
            close_old_connections()

            try:
                barrier.wait(timeout=15)

                log_event(
                    action="AUDIT_CONCURRENCY_TEST",
                    details={"worker": worker_number},
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(
            max_workers=number_of_events
        ) as executor:
            list(
                executor.map(
                    create_event,
                    range(number_of_events),
                )
            )

        records = list(AuditLog.objects.order_by("id"))

        self.assertEqual(len(records), number_of_events)

        previous_hash = "GENESIS"

        for record in records:
            self.assertEqual(record.prev_hash, previous_hash)

            expected_hash = compute_hash(
                previous_hash,
                record.action,
                record.actor_id,
                record.details,
                record.created_at,
            )

            self.assertEqual(record.event_hash, expected_hash)

            previous_hash = record.event_hash

    def test_failed_transaction_does_not_leave_audit_record(self):
        from django.db import transaction

        initial_count = AuditLog.objects.count()

        try:
            with transaction.atomic():
                log_event(
                    action="AUDIT_ROLLBACK_TEST",
                    details={"test": True},
                )

                raise RuntimeError("Simulated transaction failure")

        except RuntimeError:
            pass

        self.assertEqual(
            AuditLog.objects.count(),
            initial_count,
        )


from django.test import TestCase

from audit.models import AuditRecoveryCheckpoint
from audit.services import verify_chain, verify_after_checkpoint


class AuditVerificationTests(TestCase):

    def create_audit_record(self, action="TEST_EVENT", details=None):
        return log_event(
            action=action,
            details=details or {"test": True},
        )

    def test_valid_complete_chain_passes(self):
        self.create_audit_record("FIRST")
        self.create_audit_record("SECOND")

        self.assertEqual(verify_chain(), (True, None))

    def test_modified_record_fails_complete_chain(self):
        record = self.create_audit_record()
        AuditLog.objects.filter(id=record.id).update(
            details={"tampered": True}
        )

        valid, bad_id = verify_chain()

        self.assertFalse(valid)
        self.assertEqual(bad_id, record.id)

    def test_valid_checkpoint_passes(self):
        anchor = self.create_audit_record("ANCHOR")

        AuditRecoveryCheckpoint.objects.create(
            anchor_record_id=anchor.id,
            anchor_event_hash=anchor.event_hash,
            historical_broken_links=0,
            reason="Test recovery checkpoint",
        )

        self.create_audit_record("AFTER_CHECKPOINT")

        self.assertEqual(verify_after_checkpoint(), (True, None))

    def test_modified_post_checkpoint_record_fails(self):
        anchor = self.create_audit_record("ANCHOR")

        AuditRecoveryCheckpoint.objects.create(
            anchor_record_id=anchor.id,
            anchor_event_hash=anchor.event_hash,
            historical_broken_links=0,
            reason="Test recovery checkpoint",
        )

        record = self.create_audit_record("AFTER_CHECKPOINT")

        AuditLog.objects.filter(id=record.id).update(
            details={"tampered": True}
        )

        valid, bad_id = verify_after_checkpoint()

        self.assertFalse(valid)
        self.assertEqual(bad_id, record.id)

    def test_modified_checkpoint_anchor_fails(self):
        anchor = self.create_audit_record("ANCHOR")

        AuditRecoveryCheckpoint.objects.create(
            anchor_record_id=anchor.id,
            anchor_event_hash="0" * 64,
            historical_broken_links=1,
            reason="Test recovery checkpoint",
        )

        valid, error = verify_after_checkpoint()

        self.assertFalse(valid)
        self.assertEqual(error, "Checkpoint anchor hash does not match")

    def test_missing_checkpoint_fails(self):
        valid, error = verify_after_checkpoint()

        self.assertFalse(valid)
        self.assertEqual(error, "No recovery checkpoint exists")

        
