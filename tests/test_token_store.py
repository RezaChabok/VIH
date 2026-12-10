import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from vih_ai.auth.token_store import TokenStore, TokenStoreError


class TokenStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = TokenStore(Path(self.temp_dir.name) / "credentials")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_host_id_is_stable_and_uses_urn_uuid_format(self):
        first = self.store.get_or_create_host_id()
        second = self.store.get_or_create_host_id()

        self.assertEqual(first, second)
        self.assertRegex(first, r"^urn:uuid:[0-9a-f-]{36}$")
        self.assertEqual(self.store.directory.stat().st_mode & 0o777, 0o700)

    def test_credentials_are_atomically_written_with_private_permissions(self):
        record = {
            "schema_version": 1,
            "access_token": "mock-access-token",
            "refresh_token": "mock-refresh-token",
            "id_token": "mock-id-token",
            "client_id": "issued-client-id",
            "host_id": "urn:uuid:00000000-0000-4000-8000-000000000001",
            "subject": "mock-subject",
            "scopes": ["openid", "resource.invoke", "chatgpt.tokens.use.direct", "offline_access"],
            "access_expires_at": 4_000_000_000,
            "refresh_earliest_at": 0,
            "refresh_expires_at": 4_002_592_000,
        }
        self.store.save(record)

        self.assertEqual(self.store.load(), record)
        self.assertEqual(self.store.credentials_path.stat().st_mode & 0o777, 0o600)
        leftovers = list(self.store.directory.glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_profile_allows_id_token_but_rejects_access_refresh_and_invalid_plan_usage_flag(self):
        host_id = self.store.get_or_create_host_id()
        base_profile = {
            "schema_version": 1,
            "client_id": "issued-client-id",
            "host_id": host_id,
            "subject": "mock-subject",
            "id_token": "mock-id-token",
            "plan_usage_enabled": False,
            "scopes": ["openid", "profile"],
        }

        with self.assertRaises(TokenStoreError):
            self.store.save_profile({**base_profile, "access_token": "must-not-be-stored-here"})

        with self.assertRaises(TokenStoreError):
            self.store.save_profile({**base_profile, "refresh_token": "must-not-be-stored-here"})

        with self.assertRaises(TokenStoreError):
            self.store.save_profile({**base_profile, "plan_usage_enabled": "false"})

        self.store.save_profile(base_profile)
        self.assertEqual(self.store.load_profile(), base_profile)
        self.assertEqual(self.store.profile_path.stat().st_mode & 0o777, 0o600)

    def test_lock_serializes_threads_using_the_same_store(self):
        active = 0
        max_active = 0
        guard = threading.Lock()
        barrier = threading.Barrier(3)

        def worker():
            nonlocal active, max_active
            barrier.wait()
            with self.store.locked():
                with guard:
                    active += 1
                    max_active = max(max_active, active)
                time.sleep(0.05)
                with guard:
                    active -= 1

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=2)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(max_active, 1)

    def test_clear_removes_credentials_but_keeps_stable_host_id(self):
        host_id = self.store.get_or_create_host_id()
        record = {
            "schema_version": 1,
            "access_token": "mock-access-token",
            "refresh_token": "mock-refresh-token",
            "id_token": "mock-id-token",
            "client_id": "issued-client-id",
            "host_id": host_id,
            "subject": "mock-subject",
            "scopes": [],
            "access_expires_at": 4_000_000_000,
            "refresh_earliest_at": 0,
            "refresh_expires_at": 4_002_592_000,
        }
        profile = {"schema_version": 1, "client_id": "issued-client-id", "host_id": host_id, "subject": "mock-subject"}
        self.store.save(record)
        self.store.save_profile(profile)

        self.store.clear()

        self.assertIsNone(self.store.load())
        self.assertEqual(self.store.get_or_create_host_id(), host_id)
        self.assertEqual(self.store.load_profile(), profile)


if __name__ == "__main__":
    unittest.main()
