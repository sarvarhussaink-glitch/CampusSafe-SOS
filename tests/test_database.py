import unittest
from contextlib import contextmanager

import database


class FakeResult:
    rowcount = 3

    def fetchone(self):
        return {"alert_id": "alert-1"}


class FakeConnection:
    def __init__(self):
        self.calls = []

    def execute(self, query, params=()):
        self.calls.append((query, params))
        return FakeResult()


class FakePool:
    def __init__(self):
        self.connection_instance = FakeConnection()

    @contextmanager
    def connection(self):
        yield self.connection_instance


class DatabaseSafetyTests(unittest.TestCase):
    def test_pool_requires_tls(self):
        with self.assertRaisesRegex(ValueError, "must enable TLS"):
            database.create_pool("postgresql://localhost/campussafe")

    def test_accepting_contact_requires_confirmed_phone(self):
        with self.assertRaisesRegex(ValueError, "confirmed phone"):
            database.respond_to_contact_request(
                FakePool(), "student@school.edu", "guardian@example.com", True
            )

    def test_resolved_alert_cleanup_is_limited_to_expired_resolved_rows(self):
        pool = FakePool()

        deleted = database.cleanup_resolved_alerts(pool, 90)

        query, params = pool.connection_instance.calls[0]
        self.assertIn("status = 'RESOLVED'", query)
        self.assertIn("resolved_at < NOW()", query)
        self.assertEqual(params, (90,))
        self.assertEqual(deleted, 3)

    def test_alert_status_is_parameterized_and_validated(self):
        pool = FakePool()

        updated = database.update_alert_status(pool, "alert-1", "RESOLVED")

        query, params = pool.connection_instance.calls[0]
        self.assertIn("CASE WHEN %s = 'RESOLVED'", query)
        self.assertEqual(params, ("RESOLVED", "RESOLVED", "alert-1"))
        self.assertEqual(updated["alert_id"], "alert-1")

        with self.assertRaisesRegex(ValueError, "Unsupported alert status"):
            database.update_alert_status(pool, "alert-1", "RESOLVED; DROP TABLE alerts")


if __name__ == "__main__":
    unittest.main()
