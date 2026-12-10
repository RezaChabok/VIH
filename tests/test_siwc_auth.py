import base64
import hashlib
import unittest
from urllib.parse import parse_qs

from vih_ai.auth.siwc import create_pkce_pair, validate_callback_params


class SIWCCodeExchangeTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from vih_ai.auth.token_store import TokenStore

        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = TokenStore(Path(self.temp_dir.name) / "credentials")
        self.host_id = self.store.get_or_create_host_id()
        self.scopes = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_code_exchange_uses_issued_client_id_and_persists_rotating_credentials(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import OIDC_DISCOVERY_URL, RESOURCE, SIWCAuthClient

        class Response:
            status_code = 200

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

        discovery = {
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
            "revocation_endpoint": "https://auth.openai.com/api/accounts/oauth/revoke",
        }
        token_payload = {
            "access_token": "mock-access-token",
            "refresh_token": "mock-refresh-token",
            "id_token": "mock-id-token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "earliest_refresh_at": 1000,
            "scope": self.scopes,
        }
        session = Mock()
        session.get.return_value = Response(discovery)
        session.post.return_value = Response(token_payload)
        client = SIWCAuthClient(
            self.store,
            session=session,
            clock=lambda: 1000,
            id_token_validator=lambda *args, **kwargs: {"sub": "account-subject"},
        )

        result = client.exchange_authorization_code(
            code="one-time-code",
            code_verifier="A" * 43,
            redirect_uri="http://127.0.0.1:49152/auth/callback",
            nonce="expected-nonce",
            client_id="issued-client-id",
            host_id=self.host_id,
            callback_scopes=self.scopes.split(),
        )

        session.get.assert_called_once_with(OIDC_DISCOVERY_URL, timeout=10, allow_redirects=False)
        _, kwargs = session.post.call_args
        self.assertEqual(kwargs["data"]["client_id"], "issued-client-id")
        self.assertEqual(kwargs["data"]["code"], "one-time-code")
        self.assertEqual(kwargs["data"]["code_verifier"], "A" * 43)
        self.assertEqual(kwargs["data"]["redirect_uri"], "http://127.0.0.1:49152/auth/callback")
        self.assertEqual(kwargs["data"]["resource"], RESOURCE)
        self.assertNotIn("client_secret", kwargs["data"])
        self.assertEqual(result["subject"], "account-subject")
        self.assertEqual(self.store.load()["refresh_token"], "mock-refresh-token")
        self.assertEqual(self.store.load_profile()["client_id"], "issued-client-id")

    def test_identity_signin_without_plan_scope_retains_identity_and_disables_usage(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import ConsentRequired, SIWCAuthClient

        class Response:
            status_code = 200

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

        discovery = {
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
        }
        session = Mock()
        session.get.return_value = Response(discovery)
        session.post.return_value = Response({
            "access_token": "mock-access-token",
            "id_token": "mock-id-token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": "openid profile email",
        })
        client = SIWCAuthClient(
            self.store,
            session=session,
            clock=lambda: 1000,
            id_token_validator=lambda *args, **kwargs: {"sub": "account-subject"},
        )

        result = client.exchange_authorization_code(
            code="one-time-code",
            code_verifier="A" * 43,
            redirect_uri="http://127.0.0.1:49152/auth/callback",
            nonce="expected-nonce",
            client_id="issued-client-id",
            host_id=self.host_id,
            callback_scopes=["openid", "profile", "email"],
        )

        self.assertEqual(result["subject"], "account-subject")
        self.assertFalse(result["plan_usage_enabled"])
        self.assertIsNone(self.store.load())
        profile = self.store.load_profile()
        assert profile is not None
        self.assertEqual(profile["subject"], "account-subject")
        self.assertEqual(profile["id_token"], "mock-id-token")
        self.assertFalse(profile["plan_usage_enabled"])
        self.assertTrue(client.status()["identity_verified"])
        self.assertFalse(client.status()["plan_usage_consent"])
        with self.assertRaises(ConsentRequired):
            client.get_access_token()
        session.post.assert_called_once()

    def test_plan_usage_scopes_without_rotating_refresh_token_are_rejected(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import SIWCError, SIWCAuthClient

        class Response:
            status_code = 200

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

        session = Mock()
        session.get.return_value = Response({
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
        })
        session.post.return_value = Response({
            "access_token": "mock-access-token",
            "id_token": "mock-id-token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "earliest_refresh_at": 1000,
            "scope": self.scopes,
        })
        client = SIWCAuthClient(
            self.store,
            session=session,
            clock=lambda: 1000,
            id_token_validator=lambda *args, **kwargs: {"sub": "account-subject"},
        )

        with self.assertRaises(SIWCError):
            client.exchange_authorization_code(
                code="one-time-code",
                code_verifier="A" * 43,
                redirect_uri="http://127.0.0.1:49152/auth/callback",
                nonce="expected-nonce",
                client_id="issued-client-id",
                host_id=self.host_id,
                callback_scopes=self.scopes.split(),
            )

        self.assertIsNone(self.store.load())
        self.assertIsNone(self.store.load_profile())

    def test_login_aborts_without_saving_credentials_when_desktop_browser_is_unavailable(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import SIWCError, SIWCAuthClient

        session = Mock()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)
        client.get_discovery = Mock(return_value={
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
        })
        opened_urls = []

        with self.assertRaisesRegex(SIWCError, "browser"):
            client.login(browser_open=lambda url: opened_urls.append(url) or False)

        self.assertEqual(len(opened_urls), 1)
        self.assertIn("/api/accounts/authorize?", opened_urls[0])
        self.assertIsNone(self.store.load())
        self.assertIsNone(self.store.load_profile())
        session.get.assert_not_called()
        session.post.assert_not_called()

    def test_login_completes_only_after_state_checked_loopback_callback(self):
        import threading
        from urllib.parse import parse_qs, urlencode, urlsplit
        from urllib.request import urlopen
        from unittest.mock import Mock

        from vih_ai.auth.siwc import OAUTH_SCOPES, SIWCAuthClient

        client = SIWCAuthClient(self.store, clock=lambda: 1000)
        client.get_discovery = Mock(return_value={
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
        })
        client.exchange_authorization_code = Mock(return_value={"connected": True})
        callback_errors = []
        callback_threads = []

        def open_local_callback(authorization_url):
            query = parse_qs(urlsplit(authorization_url).query)
            redirect_uri = query["redirect_uri"][0]
            params = {
                "code": "mock-one-time-code",
                "state": query["state"][0],
                "client_id": "issued-client-id",
                "scope": " ".join(OAUTH_SCOPES),
            }
            callback_url = f"{redirect_uri}?{urlencode(params)}"

            def send_callback():
                try:
                    with urlopen(callback_url, timeout=3) as response:
                        self.assertEqual(response.status, 200)
                except Exception as exc:
                    callback_errors.append(exc)

            thread = threading.Thread(target=send_callback)
            thread.start()
            callback_threads.append(thread)
            return True

        result = client.login(timeout_seconds=3, browser_open=open_local_callback)
        for thread in callback_threads:
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())

        self.assertEqual(result, {"connected": True})
        self.assertFalse(callback_errors)
        exchange_kwargs = client.exchange_authorization_code.call_args.kwargs
        self.assertEqual(exchange_kwargs["code"], "mock-one-time-code")
        self.assertEqual(exchange_kwargs["client_id"], "issued-client-id")
        self.assertEqual(exchange_kwargs["callback_scopes"], sorted(OAUTH_SCOPES))
        self.assertTrue(exchange_kwargs["redirect_uri"].startswith("http://127.0.0.1:"))
        self.assertEqual(len(exchange_kwargs["code_verifier"]), 43)

    def test_login_after_identity_only_signin_requests_plan_usage_reconsent(self):
        import threading
        from urllib.parse import parse_qs, urlencode, urlsplit
        from urllib.request import urlopen
        from unittest.mock import Mock

        from vih_ai.auth.siwc import OAUTH_SCOPES, SIWCAuthClient

        self.store.save_profile({
            "schema_version": 1,
            "client_id": "issued-client-id",
            "host_id": self.host_id,
            "subject": "account-subject",
            "id_token": "previous-id-token",
            "plan_usage_enabled": False,
            "scopes": ["openid", "profile", "email"],
        })
        client = SIWCAuthClient(self.store, clock=lambda: 1000)
        client.get_discovery = Mock(return_value={
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
        })
        client.exchange_authorization_code = Mock(return_value={"plan_usage_enabled": True})
        callback_errors = []
        callback_threads = []

        def open_local_callback(authorization_url):
            query = parse_qs(urlsplit(authorization_url).query)
            self.assertEqual(query["prompt"], ["consent"])
            self.assertEqual(query["id_token_hint"], ["previous-id-token"])
            params = {
                "code": "mock-one-time-code",
                "state": query["state"][0],
                "client_id": "issued-client-id",
                "scope": " ".join(OAUTH_SCOPES),
            }
            callback_url = f"{query['redirect_uri'][0]}?{urlencode(params)}"

            def send_callback():
                try:
                    with urlopen(callback_url, timeout=3) as response:
                        self.assertEqual(response.status, 200)
                except Exception as exc:
                    callback_errors.append(exc)

            thread = threading.Thread(target=send_callback)
            thread.start()
            callback_threads.append(thread)
            return True

        result = client.login(timeout_seconds=3, browser_open=open_local_callback)

        for thread in callback_threads:
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(result, {"plan_usage_enabled": True})
        self.assertFalse(callback_errors)
        client.exchange_authorization_code.assert_called_once()

    def test_existing_account_subject_cannot_be_silently_replaced(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import AuthenticationRequired, SIWCAuthClient

        profile = {
            "schema_version": 1,
            "client_id": "issued-client-id",
            "host_id": self.host_id,
            "subject": "original-subject",
        }
        self.store.save_profile(profile)
        existing = {
            "schema_version": 1,
            "access_token": "old-access-token",
            "refresh_token": "old-refresh-token",
            "id_token": "old-id-token",
            "client_id": "issued-client-id",
            "host_id": self.host_id,
            "subject": "original-subject",
            "scopes": self.scopes.split(),
            "access_expires_at": 4000,
            "refresh_earliest_at": 0,
            "refresh_expires_at": 5000,
        }
        self.store.save(existing)
        session = Mock()
        client = SIWCAuthClient(
            self.store,
            session=session,
            clock=lambda: 1000,
            id_token_validator=lambda *args, **kwargs: {"sub": "different-subject"},
        )
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
        }
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {
            "access_token": "new-access-token",
            "refresh_token": "new-refresh-token",
            "id_token": "new-id-token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "earliest_refresh_at": 1000,
            "scope": self.scopes,
        }

        with self.assertRaises(AuthenticationRequired):
            client.exchange_authorization_code(
                code="one-time-code",
                code_verifier="A" * 43,
                redirect_uri="http://127.0.0.1:49152/auth/callback",
                nonce="expected-nonce",
                client_id="issued-client-id",
                host_id=self.host_id,
                callback_scopes=self.scopes.split(),
            )

        self.assertEqual(self.store.load()["access_token"], "old-access-token")


class SIWCIDTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import time

        try:
            import jwt
            from cryptography.hazmat.primitives.asymmetric import rsa
        except ImportError as exc:
            raise unittest.SkipTest("SIWC crypto tests require `pip install -r requirements-siwc.txt`") from exc

        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public_key = cls.private_key.public_key()
        cls.claims = {
            "iss": "https://auth.openai.com",
            "aud": "issued-client-id",
            "sub": "account-subject",
            "iat": int(time.time()),
            "exp": int(time.time()) + 600,
            "nonce": "expected-nonce",
        }
        cls.token = jwt.encode(cls.claims, cls.private_key, algorithm="RS256")

    def test_id_token_validates_signature_issuer_audience_and_nonce(self):
        from vih_ai.auth.siwc import validate_id_token

        class Key:
            key = SIWCIDTokenTests.public_key

        class FakeJWKClient:
            def get_signing_key_from_jwt(self, token):
                return Key()

        claims = validate_id_token(
            self.token,
            expected_nonce="expected-nonce",
            client_id="issued-client-id",
            jwks_uri="https://auth.openai.com/.well-known/jwks.json",
            jwks_client_factory=lambda uri, timeout: FakeJWKClient(),
        )

        self.assertEqual(claims["sub"], "account-subject")

    def test_id_token_nonce_mismatch_is_rejected(self):
        from vih_ai.auth.siwc import SIWCError, validate_id_token

        class Key:
            key = SIWCIDTokenTests.public_key

        class FakeJWKClient:
            def get_signing_key_from_jwt(self, token):
                return Key()

        with self.assertRaisesRegex(SIWCError, "validation"):
            validate_id_token(
                self.token,
                expected_nonce="different-nonce",
                client_id="issued-client-id",
                jwks_uri="https://auth.openai.com/.well-known/jwks.json",
                jwks_client_factory=lambda uri, timeout: FakeJWKClient(),
            )

    def test_id_token_wrong_audience_is_rejected(self):
        from vih_ai.auth.siwc import SIWCError, validate_id_token

        class Key:
            key = SIWCIDTokenTests.public_key

        class FakeJWKClient:
            def get_signing_key_from_jwt(self, token):
                return Key()

        with self.assertRaisesRegex(SIWCError, "validation"):
            validate_id_token(
                self.token,
                expected_nonce="expected-nonce",
                client_id="another-client-id",
                jwks_uri="https://auth.openai.com/.well-known/jwks.json",
                jwks_client_factory=lambda uri, timeout: FakeJWKClient(),
            )


class SIWCRefreshTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from vih_ai.auth.token_store import TokenStore

        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = TokenStore(Path(self.temp_dir.name) / "credentials")
        self.record = {
            "schema_version": 1,
            "access_token": "expired-access-token",
            "refresh_token": "old-refresh-token",
            "id_token": "verified-id-token",
            "client_id": "issued-client-id",
            "host_id": "urn:uuid:00000000-0000-4000-8000-000000000001",
            "subject": "account-subject",
            "scopes": ["openid", "profile", "offline_access", "resource.invoke", "chatgpt.tokens.use.direct"],
            "access_expires_at": 1010,
            "refresh_earliest_at": 0,
            "refresh_expires_at": 2_593_000,
        }
        self.store.save(self.record)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_expired_refresh_token_is_cleared_without_network(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import AuthenticationRequired, SIWCAuthClient

        self.record["refresh_expires_at"] = 999
        self.store.save(self.record)
        session = Mock()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        with self.assertRaises(AuthenticationRequired):
            client.get_access_token()

        self.assertIsNone(self.store.load())
        session.get.assert_not_called()
        session.post.assert_not_called()

    def test_expired_access_token_refresh_is_serialized_and_rotates_token(self):
        import threading
        from unittest.mock import Mock

        from vih_ai.auth.siwc import OIDC_DISCOVERY_URL, RESOURCE, SIWCAuthClient

        class Response:
            status_code = 200

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

        discovery = {
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/api/accounts/.well-known/jwks.json",
        }
        session = Mock()
        session.get.return_value = Response(discovery)
        session.post.return_value = Response({
            "access_token": "fresh-access-token",
            "refresh_token": "rotated-refresh-token",
            "expires_in": 3600,
            "earliest_refresh_at": 1100,
            "token_type": "Bearer",
            "scope": "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct",
        })
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)
        results = []
        barrier = threading.Barrier(3)

        def worker():
            barrier.wait()
            results.append(client.get_access_token())

        workers = [threading.Thread(target=worker) for _ in range(2)]
        for worker_thread in workers:
            worker_thread.start()
        barrier.wait()
        for worker_thread in workers:
            worker_thread.join(timeout=3)

        self.assertEqual(results, ["fresh-access-token", "fresh-access-token"])
        session.get.assert_called_once_with(OIDC_DISCOVERY_URL, timeout=10, allow_redirects=False)
        session.post.assert_called_once()
        args, kwargs = session.post.call_args
        self.assertEqual(args[0], discovery["token_endpoint"])
        self.assertEqual(kwargs["data"]["refresh_token"], "old-refresh-token")
        self.assertEqual(kwargs["data"]["resource"], RESOURCE)
        self.assertNotIn("client_secret", kwargs["data"])
        self.assertEqual(self.store.load()["refresh_token"], "rotated-refresh-token")
        self.assertEqual(self.store.load()["access_token"], "fresh-access-token")

    def test_status_is_offline_and_never_returns_access_or_refresh_tokens(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import SIWCAuthClient

        session = Mock()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        status = client.status()

        self.assertTrue(status["connected"])
        self.assertTrue(status["plan_usage_consent"])
        self.assertNotIn("access_token", status)
        self.assertNotIn("refresh_token", status)
        self.assertNotIn("expired-access-token", repr(status))
        session.get.assert_not_called()
        session.post.assert_not_called()

    def test_local_logout_removes_identity_only_id_token_but_keeps_registration(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import SIWCAuthClient

        profile = {
            "schema_version": 1,
            "client_id": "issued-client-id",
            "host_id": "urn:uuid:00000000-0000-4000-8000-000000000001",
            "subject": "account-subject",
            "id_token": "verified-id-token",
            "plan_usage_enabled": False,
            "scopes": ["openid", "profile", "email"],
        }
        self.store.save_profile(profile)
        session = Mock()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        result = client.logout()

        self.assertEqual(result, {"local_cleared": True, "remote_revoked": False})
        saved_profile = self.store.load_profile()
        self.assertIsNotNone(saved_profile)
        assert saved_profile is not None
        self.assertNotIn("id_token", saved_profile)
        self.assertEqual(saved_profile["client_id"], "issued-client-id")
        session.get.assert_not_called()
        session.post.assert_not_called()

    def test_local_logout_clears_tokens_but_retains_account_registration(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import SIWCAuthClient

        profile = {
            "schema_version": 1,
            "client_id": self.record["client_id"],
            "host_id": self.record["host_id"],
            "subject": self.record["subject"],
        }
        self.store.save_profile(profile)
        session = Mock()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        result = client.logout()

        self.assertEqual(result, {"local_cleared": True, "remote_revoked": False})
        self.assertIsNone(self.store.load())
        self.assertEqual(self.store.load_profile(), profile)
        session.get.assert_not_called()
        session.post.assert_not_called()

    def test_remote_logout_uses_discovery_revocation_endpoint_then_clears_tokens(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import OIDC_DISCOVERY_URL, SIWCAuthClient

        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/.well-known/jwks.json",
            "revocation_endpoint": "https://auth.openai.com/api/accounts/oauth/revoke",
        }
        session.post.return_value.status_code = 200
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        result = client.logout(revoke_remote=True)

        self.assertEqual(result, {"local_cleared": True, "remote_revoked": True})
        session.get.assert_called_once_with(OIDC_DISCOVERY_URL, timeout=10, allow_redirects=False)
        args, kwargs = session.post.call_args
        self.assertEqual(args[0], "https://auth.openai.com/api/accounts/oauth/revoke")
        self.assertEqual(kwargs["data"]["token"], "old-refresh-token")
        self.assertEqual(kwargs["data"]["client_id"], "issued-client-id")
        self.assertEqual(kwargs["data"]["token_type_hint"], "refresh_token")
        self.assertNotIn("client_secret", kwargs["data"])
        self.assertIsNone(self.store.load())

    def test_direct_401_identifies_account_or_scope_rejection_without_clearing_session(self):
        from vih_ai.auth.siwc import AuthenticationRequired, SIWCAuthClient, SIWCError

        class Response:
            status_code = 401
            headers = {"x-request-id": "req-account-123"}

            def json(self):
                return {"error": {"code": "subscription_sharing_invalid_user", "message": "private detail"}}

        with self.assertRaises(SIWCError) as caught:
            SIWCAuthClient._raise_for_oauth_response(Response(), direct_admission=True)

        self.assertNotIsInstance(caught.exception, AuthenticationRequired)
        self.assertIn("account or granted scope", str(caught.exception).lower())
        self.assertEqual(caught.exception.error_code, "subscription_sharing_invalid_user")
        self.assertEqual(caught.exception.request_id, "req-account-123")
        self.assertNotIn("private detail", str(caught.exception))

    def test_usage_limit_error_is_not_confused_with_rate_limit_or_api_billing(self):
        from vih_ai.auth.siwc import QuotaExhausted, SIWCAuthClient

        class Response:
            status_code = 429
            headers = {"x-request-id": "req-safe-123"}

            def json(self):
                return {
                    "error": {
                        "code": "subscription_sharing_usage_limit_exceeded",
                        "message": "private detail",
                    }
                }

        with self.assertRaises(QuotaExhausted) as caught:
            SIWCAuthClient._raise_for_oauth_response(Response())

        self.assertEqual(caught.exception.error_code, "subscription_sharing_usage_limit_exceeded")
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(caught.exception.request_id, "req-safe-123")
        self.assertNotIn("private detail", str(caught.exception))

    def test_usage_unavailable_preserves_credentials_and_reports_temporary_failure(self):
        from vih_ai.auth.siwc import SIWCAuthClient, SIWCError

        class Response:
            status_code = 503
            headers = {"x-request-id": "req-temp-123"}

            def json(self):
                return {"error": {"code": "subscription_sharing_usage_unavailable"}}

        with self.assertRaises(SIWCError) as caught:
            SIWCAuthClient._raise_for_oauth_response(Response())

        self.assertIn("temporarily", str(caught.exception).lower())
        self.assertEqual(caught.exception.error_code, "subscription_sharing_usage_unavailable")
        self.assertEqual(caught.exception.request_id, "req-temp-123")

    def test_unsupported_capability_is_not_retried_or_presented_as_consent_failure(self):
        from vih_ai.auth.siwc import ConsentRequired, SIWCAuthClient, SIWCError

        class Response:
            status_code = 400
            headers = {}

            def json(self):
                return {
                    "error": {
                        "code": "subscription_sharing_unsupported_capability",
                        "param": "max_output_tokens",
                    }
                }

        with self.assertRaises(SIWCError) as caught:
            SIWCAuthClient._raise_for_oauth_response(Response())

        self.assertNotIsInstance(caught.exception, ConsentRequired)
        self.assertIn("unsupported capability", str(caught.exception).lower())
        self.assertEqual(caught.exception.error_code, "subscription_sharing_unsupported_capability")
        self.assertEqual(caught.exception.error_param, "max_output_tokens")

    def test_chatpass_forbidden_error_points_to_grant_configuration(self):
        from vih_ai.auth.siwc import AdmissionRejected, SIWCAuthClient

        class Response:
            status_code = 403
            headers = {"x-request-id": "req-grant-403"}

            def json(self):
                return {
                    "error": {
                        "code": "chatpass_v2_scope_not_authorized",
                        "message": "private provider diagnostic",
                    }
                }

        with self.assertRaises(AdmissionRejected) as caught:
            SIWCAuthClient._raise_for_oauth_response(Response(), direct_admission=True)

        self.assertIn("client and grant configuration", str(caught.exception).lower())
        self.assertEqual(caught.exception.error_code, "chatpass_v2_scope_not_authorized")
        self.assertEqual(caught.exception.request_id, "req-grant-403")
        self.assertNotIn("private provider diagnostic", str(caught.exception))

    def test_policy_or_region_403_is_not_mislabeled_as_missing_oauth_consent(self):
        from vih_ai.auth.siwc import ConsentRequired, SIWCAuthClient, SIWCError

        class Response:
            status_code = 403
            headers = {"x-request-id": "req-policy-123"}

            def json(self):
                return {"detail": "private policy detail"}

        with self.assertRaises(SIWCError) as caught:
            SIWCAuthClient._raise_for_oauth_response(Response())

        self.assertNotIsInstance(caught.exception, ConsentRequired)
        self.assertIn("policy", str(caught.exception).lower())
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(caught.exception.body_shape, "detail_object")
        self.assertNotIn("private policy detail", str(caught.exception))

    def test_rate_limit_error_is_reported_without_raw_provider_message(self):
        from vih_ai.auth.siwc import RateLimited, SIWCAuthClient

        class Response:
            status_code = 429

            def json(self):
                return {"error": {"code": "rate_limit_exceeded", "message": "private detail"}}

        with self.assertRaisesRegex(RateLimited, "rate limit") as caught:
            SIWCAuthClient._raise_for_oauth_response(Response())

        self.assertNotIn("private detail", str(caught.exception))

    def test_missing_plan_usage_consent_blocks_before_network(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import ConsentRequired, SIWCAuthClient

        self.record["scopes"] = ["openid", "profile", "email"]
        self.store.save(self.record)
        session = Mock()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        with self.assertRaises(ConsentRequired):
            client.get_access_token()

        session.get.assert_not_called()
        session.post.assert_not_called()

    def test_unlisted_refresh_401_code_does_not_clear_credentials(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import AuthenticationRequired, OIDC_DISCOVERY_URL, SIWCAuthClient, SIWCError

        class Response:
            status_code = 401

            def json(self):
                return {"error": {"code": "invalid_token", "message": "private detail"}}

        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/api/accounts/.well-known/jwks.json",
        }
        session.post.return_value = Response()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        with self.assertRaises(SIWCError) as caught:
            client.get_access_token()

        self.assertNotIsInstance(caught.exception, AuthenticationRequired)
        self.assertNotIn("private detail", str(caught.exception))
        saved_record = self.store.load()
        assert saved_record is not None
        self.assertEqual(saved_record["refresh_token"], "old-refresh-token")
        session.get.assert_called_once_with(OIDC_DISCOVERY_URL, timeout=10, allow_redirects=False)
        session.post.assert_called_once()

    def test_refresh_401_requires_interactive_reauthentication(self):
        from unittest.mock import Mock

        from vih_ai.auth.siwc import AuthenticationRequired, OIDC_DISCOVERY_URL, SIWCAuthClient

        class Response:
            status_code = 401

            def json(self):
                return {"error": "invalid_grant", "error_description": "do not surface"}

        discovery = {
            "issuer": "https://auth.openai.com",
            "token_endpoint": "https://auth.openai.com/api/accounts/oauth/token",
            "authorization_endpoint": "https://auth.openai.com/api/accounts/authorize",
            "jwks_uri": "https://auth.openai.com/api/accounts/.well-known/jwks.json",
        }
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = discovery
        session.post.return_value = Response()
        client = SIWCAuthClient(self.store, session=session, clock=lambda: 1000)

        with self.assertRaisesRegex(AuthenticationRequired, "sign in") as caught:
            client.get_access_token()

        self.assertNotIn("do not surface", str(caught.exception))
        self.assertIsNone(self.store.load())
        session.get.assert_called_once_with(OIDC_DISCOVERY_URL, timeout=10, allow_redirects=False)


class SIWCCallbackTests(unittest.TestCase):
    def test_pkce_pair_uses_s256_and_url_safe_encoding(self):
        verifier, challenge = create_pkce_pair()
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        expected = expected.rstrip(b"=").decode("ascii")

        self.assertGreaterEqual(len(verifier), 43)
        self.assertLessEqual(len(verifier), 128)
        self.assertNotIn("=", verifier)
        self.assertEqual(challenge, expected)
        self.assertNotIn("=", challenge)

    def test_callback_rejects_state_mismatch(self):
        params = parse_qs("code=one-time-code&state=attacker&client_id=issued-client")

        with self.assertRaisesRegex(ValueError, "state"):
            validate_callback_params(params, expected_state="expected-state")

    def test_callback_rejects_ambiguous_duplicate_parameters(self):
        params = parse_qs("code=first&code=second&state=s&client_id=issued-client")

        with self.assertRaisesRegex(ValueError, "callback"):
            validate_callback_params(params, expected_state="s")

    def test_callback_returns_code_and_issued_client_id(self):
        params = parse_qs("code=one-time-code&state=s&client_id=issued-client")

        callback = validate_callback_params(params, expected_state="s")

        self.assertEqual(callback, ("one-time-code", "issued-client"))

    def test_existing_client_id_is_retained_when_callback_omits_it(self):
        params = parse_qs("code=one-time-code&state=s")

        callback = validate_callback_params(
            params,
            expected_state="s",
            requested_client_id="existing-issued-client",
        )

        self.assertEqual(callback, ("one-time-code", "existing-issued-client"))

    def test_oauth_error_callback_still_requires_matching_state(self):
        params = parse_qs("error=access_denied")

        with self.assertRaisesRegex(ValueError, "state"):
            validate_callback_params(params, expected_state="expected-state")

    def test_reauthorization_uses_issued_client_and_id_token_hint_without_agent_registration_hint(self):
        from urllib.parse import urlsplit

        from vih_ai.auth.siwc import build_authorization_url

        authorization_url = build_authorization_url(
            "https://auth.openai.com/api/accounts/authorize",
            client_id="existing-issued-client",
            redirect_uri="http://127.0.0.1:49152/auth/callback",
            host_id="urn:uuid:00000000-0000-4000-8000-000000000001",
            state="random-state",
            nonce="random-nonce",
            code_challenge="s256-challenge",
            id_token_hint="signed-id-token-placeholder",
        )
        query = parse_qs(urlsplit(authorization_url).query)

        self.assertEqual(query["client_id"], ["existing-issued-client"])
        self.assertEqual(query["id_token_hint"], ["signed-id-token-placeholder"])
        self.assertNotIn("agent_name_hint", query)

    def test_returning_identity_only_login_can_request_consent_again(self):
        from urllib.parse import urlsplit

        from vih_ai.auth.siwc import build_authorization_url

        authorization_url = build_authorization_url(
            "https://auth.openai.com/api/accounts/authorize",
            client_id="existing-issued-client",
            redirect_uri="http://127.0.0.1:49152/auth/callback",
            host_id="urn:uuid:00000000-0000-4000-8000-000000000001",
            state="random-state",
            nonce="random-nonce",
            code_challenge="s256-challenge",
            prompt="consent",
        )

        self.assertEqual(parse_qs(urlsplit(authorization_url).query)["prompt"], ["consent"])

    def test_pkce_authorization_url_requests_documented_scopes_and_no_secret(self):
        from urllib.parse import urlsplit

        from vih_ai.auth.siwc import OAUTH_SCOPES, build_authorization_url

        authorization_url = build_authorization_url(
            "https://auth.openai.com/api/accounts/authorize",
            client_id="dynamic_agent_client",
            redirect_uri="http://127.0.0.1:49152/auth/callback",
            host_id="urn:uuid:00000000-0000-4000-8000-000000000001",
            state="random-state",
            nonce="random-nonce",
            code_challenge="s256-challenge",
        )
        query = parse_qs(urlsplit(authorization_url).query)

        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["scope"], [" ".join(OAUTH_SCOPES)])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["state"], ["random-state"])
        self.assertEqual(query["nonce"], ["random-nonce"])
        self.assertEqual(query["resource"], ["https://api.openai.com/v1"])
        self.assertEqual(query["ext_agent_host_id"], ["urn:uuid:00000000-0000-4000-8000-000000000001"])
        self.assertNotIn("client_secret", query)


if __name__ == "__main__":
    unittest.main()
