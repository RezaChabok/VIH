"""Official Sign in with ChatGPT OAuth helpers for the local VIH POC."""

from __future__ import annotations

import base64
import hashlib
import secrets
import hmac
from collections.abc import Mapping, Sequence

DYNAMIC_CLIENT_ID = "dynamic_agent_client"
ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
OAUTH_SCOPES = ("openid", "profile", "email", "offline_access", "resource.invoke", "chatgpt.tokens.use.direct")
PLAN_SCOPES = frozenset(("offline_access", "resource.invoke", "chatgpt.tokens.use.direct"))
OIDC_DISCOVERY_URL = f"{ISSUER}/.well-known/openid-configuration"


class SIWCError(RuntimeError):
    """Base class for safe, user-facing SIWC failures and sanitized diagnostics."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        request_id: str | None = None,
        body_shape: str | None = None,
        error_param: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.request_id = request_id
        self.body_shape = body_shape
        self.error_param = error_param


class AuthenticationRequired(SIWCError):
    """No usable local SIWC session is available."""


class ConsentRequired(SIWCError):
    """The account did not grant the required ChatGPT plan scopes."""


class QuotaExhausted(SIWCError):
    """The account or app usage allowance is exhausted."""


class RateLimited(SIWCError):
    """The service rate-limited the request."""


class UsageUnavailable(SIWCError):
    """ChatGPT plan-usage service is temporarily unavailable."""


class UnsupportedCapability(SIWCError):
    """The selected request contains a capability unsupported by this SIWC route."""


class AdmissionRejected(SIWCError):
    """The account, policy, or serving region rejected SIWC admission."""


class DirectAdmissionRejected(SIWCError):
    """The direct usage route rejected the selected account or granted scopes."""


class IncompleteResponse(SIWCError):
    """The streamed response did not complete and validate."""


def create_pkce_pair() -> tuple[str, str]:
    """Return a high-entropy S256 PKCE verifier and unpadded challenge."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _single_callback_value(params: Mapping[str, str | Sequence[str]], name: str) -> str | None:
    value = params.get(name)
    if value is None:
        return None
    if isinstance(value, str):
        values = [value]
    else:
        values = list(value)
    if len(values) != 1 or not values[0]:
        raise ValueError("Invalid OAuth callback parameters")
    return values[0]


def validate_callback_params(
    params: Mapping[str, str | Sequence[str]],
    expected_state: str,
    requested_client_id: str | None = None,
) -> tuple[str, str]:
    """Validate state and registration identity before exchanging an auth code."""
    state = _single_callback_value(params, "state")
    if state is None or not hmac.compare_digest(state, expected_state):
        raise ValueError("OAuth state validation failed")

    error = _single_callback_value(params, "error")
    if error:
        raise SIWCError(f"OpenAI sign-in was not completed ({error[:80]})")

    code = _single_callback_value(params, "code")
    returned_client_id = _single_callback_value(params, "client_id")
    if code is None or len(code) > 4096:
        raise ValueError("Invalid OAuth callback parameters")

    if requested_client_id == DYNAMIC_CLIENT_ID:
        if returned_client_id is None or returned_client_id == DYNAMIC_CLIENT_ID:
            raise ValueError("New SIWC client registration did not return an issued client_id")
        client_id = returned_client_id
    elif requested_client_id:
        if returned_client_id and returned_client_id != requested_client_id:
            raise ValueError("OAuth callback client_id did not match the pending registration")
        client_id = requested_client_id
    elif returned_client_id:
        if returned_client_id == DYNAMIC_CLIENT_ID:
            raise ValueError("OAuth callback did not return an issued client_id")
        client_id = returned_client_id
    else:
        raise ValueError("OAuth callback did not include a client_id")

    return code, client_id


def build_authorization_url(
    authorization_endpoint: str,
    *,
    client_id: str,
    redirect_uri: str,
    host_id: str,
    state: str,
    nonce: str,
    code_challenge: str,
    id_token_hint: str | None = None,
    prompt: str | None = None,
    agent_name_hint: str = "VIH",
) -> str:
    """Build the browser authorization request from documented SIWC parameters."""
    from urllib.parse import urlencode, urlsplit

    endpoint = urlsplit(authorization_endpoint)
    if (
        endpoint.scheme != "https"
        or endpoint.hostname != "auth.openai.com"
        or endpoint.path != "/api/accounts/authorize"
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.port not in (None, 443)
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("Untrusted SIWC authorization endpoint")
    callback = urlsplit(redirect_uri)
    if (
        callback.scheme != "http"
        or callback.hostname != "127.0.0.1"
        or callback.port is None
        or not 1 <= callback.port <= 65535
        or callback.path != "/auth/callback"
        or callback.username is not None
        or callback.password is not None
        or callback.query
        or callback.fragment
    ):
        raise ValueError("SIWC callback must use the loopback callback URI")
    if not host_id.startswith("urn:uuid:"):
        raise ValueError("SIWC host identifier must use urn:uuid format")
    if prompt not in (None, "consent"):
        raise ValueError("Only the documented consent prompt is supported")
    try:
        import uuid
        uuid.UUID(host_id.removeprefix("urn:uuid:"))
    except ValueError as exc:
        raise ValueError("SIWC host identifier must use urn:uuid format") from exc

    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(OAUTH_SCOPES),
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "resource": RESOURCE,
        "ext_agent_host_id": host_id,
    }
    if client_id == DYNAMIC_CLIENT_ID:
        query["agent_name_hint"] = agent_name_hint
    if id_token_hint:
        query["id_token_hint"] = id_token_hint
    if prompt is not None:
        query["prompt"] = prompt
    return f"{authorization_endpoint}?{urlencode(query)}"


def validate_id_token(
    id_token: str,
    *,
    expected_nonce: str,
    client_id: str,
    jwks_uri: str,
    issuer: str = ISSUER,
    jwks_client_factory=None,
) -> dict:
    """Verify the OIDC ID-token signature and required claims using PyJWT."""
    if not isinstance(id_token, str) or not id_token or len(id_token) > 64 * 1024:
        raise SIWCError("OpenAI returned an invalid ID token")
    if issuer != ISSUER or not _is_trusted_auth_url(jwks_uri):
        raise SIWCError("OpenAI ID-token verification endpoint was not trusted")
    try:
        import jwt

        factory = jwks_client_factory or jwt.PyJWKClient
        jwks_client = factory(jwks_uri, timeout=10)
        signing_key = jwks_client.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=issuer,
            leeway=60,
            options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
        )
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, expected_nonce):
            raise SIWCError("OpenAI ID-token nonce validation failed")
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise SIWCError("OpenAI ID token did not identify an account")
        return claims
    except SIWCError:
        raise
    except Exception as exc:
        raise SIWCError("OpenAI ID-token validation failed; sign in again") from exc


def parse_granted_scopes(params: Mapping[str, str | Sequence[str]]) -> frozenset[str]:
    """Parse the callback's optional space-separated OAuth scope value."""
    raw_scope = _single_callback_value(params, "scope")
    if raw_scope is None:
        return frozenset()
    return frozenset(raw_scope.split())


def has_plan_usage_consent(scopes: Sequence[str] | set[str] | frozenset[str]) -> bool:
    """Return true only when all documented SIWC plan-usage scopes are present."""
    return PLAN_SCOPES.issubset(set(scopes))


class SIWCAuthClient:
    """OpenAI SIWC token exchange and refresh; all network calls are explicit."""

    def __init__(self, store, session=None, clock=None, id_token_validator=None):
        import time

        import requests

        self.store = store
        self.session = session or requests.Session()
        self.clock = clock or time.time
        self.id_token_validator = id_token_validator
        self._discovery = None

    def get_discovery(self) -> dict:
        """Fetch and validate OpenID metadata without following redirects."""
        import requests

        if self._discovery is not None:
            return self._discovery
        try:
            response = self.session.get(OIDC_DISCOVERY_URL, timeout=10, allow_redirects=False)
        except requests.RequestException as exc:
            raise SIWCError("Could not reach OpenAI sign-in metadata; retry when online") from exc
        if response.status_code != 200:
            raise SIWCError("OpenAI sign-in metadata request failed safely")
        try:
            metadata = response.json()
        except (ValueError, AttributeError) as exc:
            raise SIWCError("OpenAI sign-in metadata was invalid") from exc
        if not isinstance(metadata, dict) or metadata.get("issuer") != ISSUER:
            raise SIWCError("OpenAI sign-in metadata issuer did not match")
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            endpoint = metadata.get(field)
            if not isinstance(endpoint, str) or not _is_trusted_auth_url(endpoint):
                raise SIWCError("OpenAI sign-in metadata contained an untrusted endpoint")
        self._discovery = metadata
        return metadata

    def login(self, timeout_seconds: int = 300, browser_open=None) -> dict:
        """Run interactive system-browser OAuth on a loopback-only callback."""
        import secrets
        import webbrowser

        if not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 900:
            raise ValueError("Sign-in timeout must be between 1 and 900 seconds")
        metadata = self.get_discovery()
        host_id = self.store.get_or_create_host_id()
        profile = self.store.load_profile()
        credentials = self.store.load()
        if profile and profile["host_id"] != host_id:
            raise AuthenticationRequired("Saved account profile belongs to a different local host")
        if profile and credentials and profile["client_id"] != credentials["client_id"]:
            raise AuthenticationRequired("Saved SIWC account data is inconsistent; refusing to sign in")
        requested_client_id = profile["client_id"] if profile else DYNAMIC_CLIENT_ID
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier, challenge = create_pkce_pair()

        server = _create_loopback_callback_server(timeout_seconds)
        redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/auth/callback"
        authorization_url = build_authorization_url(
            metadata["authorization_endpoint"],
            client_id=requested_client_id,
            redirect_uri=redirect_uri,
            host_id=host_id,
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            id_token_hint=(credentials or {}).get("id_token") or (profile or {}).get("id_token"),
            prompt="consent" if profile and profile.get("plan_usage_enabled") is False else None,
        )
        opener = browser_open or webbrowser.open_new_tab
        try:
            try:
                opened = opener(authorization_url)
            except Exception as exc:
                raise SIWCError("Could not open the system browser; no sign-in request was completed") from exc
            if not opened:
                raise SIWCError("Could not open a system browser; run login from a desktop session")
            server.handle_request()
            callback_params = getattr(server, "callback_params", None)
        finally:
            server.server_close()

        if not callback_params:
            raise AuthenticationRequired("Sign-in callback timed out or was not received; retry login")
        code, client_id = validate_callback_params(
            callback_params,
            expected_state=state,
            requested_client_id=requested_client_id,
        )
        granted_scopes = parse_granted_scopes(callback_params)
        return self.exchange_authorization_code(
            code=code,
            code_verifier=verifier,
            redirect_uri=redirect_uri,
            nonce=nonce,
            client_id=client_id,
            host_id=host_id,
            callback_scopes=sorted(granted_scopes),
        )

    def exchange_authorization_code(
        self,
        *,
        code: str,
        code_verifier: str,
        redirect_uri: str,
        nonce: str,
        client_id: str,
        host_id: str,
        callback_scopes: Sequence[str] = (),
    ) -> dict:
        """Exchange one callback code and save only a fully validated session."""
        if not isinstance(code, str) or not code or len(code) > 4096:
            raise ValueError("Invalid authorization code")
        if not isinstance(code_verifier, str) or not 43 <= len(code_verifier) <= 128:
            raise ValueError("Invalid PKCE verifier")
        if not _is_valid_callback_url(redirect_uri):
            raise ValueError("SIWC callback must use the loopback callback URI")
        if not isinstance(client_id, str) or not client_id or client_id == DYNAMIC_CLIENT_ID:
            raise ValueError("An issued SIWC client_id is required")
        if self.store.get_or_create_host_id() != host_id:
            raise SIWCError("SIWC host identifier did not match local registration")

        metadata = self.get_discovery()
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": code_verifier,
            "resource": RESOURCE,
        }
        response = self._post_form(metadata["token_endpoint"], payload)
        self._raise_for_oauth_response(response)
        token_data = self._parse_token_response(response, callback_scopes)
        if not token_data["id_token"]:
            raise AuthenticationRequired("OpenAI did not return an ID token; sign in again")
        plan_usage_enabled = has_plan_usage_consent(token_data["scopes"])
        if plan_usage_enabled and (
            not token_data["refresh_token"] or token_data["earliest_refresh_at"] is None
        ):
            raise SIWCError("OpenAI did not return the rotating refresh token required for plan usage")

        validator = self.id_token_validator or validate_id_token
        claims = validator(
            token_data["id_token"],
            expected_nonce=nonce,
            client_id=client_id,
            jwks_uri=metadata["jwks_uri"],
            issuer=metadata["issuer"],
        )
        subject = claims.get("sub") if isinstance(claims, dict) else None
        if not isinstance(subject, str) or not subject:
            raise AuthenticationRequired("OpenAI ID token did not identify an account; sign in again")

        existing_profile = self.store.load_profile()
        existing_credentials = self.store.load()
        for existing in (existing_profile, existing_credentials):
            if existing is None:
                continue
            if existing.get("client_id") != client_id or existing.get("host_id") != host_id:
                raise AuthenticationRequired("This VIH installation is already registered to another account")
            if existing.get("subject") != subject:
                raise AuthenticationRequired("The selected ChatGPT account differs from the saved account; refusing to replace it")

        now = int(self.clock())
        record = None
        if plan_usage_enabled:
            record = {
                "schema_version": 1,
                "access_token": token_data["access_token"],
                "refresh_token": token_data["refresh_token"],
                "id_token": token_data["id_token"],
                "client_id": client_id,
                "host_id": host_id,
                "subject": subject,
                "scopes": sorted(token_data["scopes"]),
                "access_expires_at": now + token_data["expires_in"],
                "refresh_earliest_at": token_data["earliest_refresh_at"],
                "refresh_expires_at": now + 30 * 24 * 60 * 60,
            }
        profile = {
            "schema_version": 1,
            "client_id": client_id,
            "host_id": host_id,
            "subject": subject,
            "plan_usage_enabled": plan_usage_enabled,
            "scopes": sorted(token_data["scopes"]),
        }
        if record is None:
            profile["id_token"] = token_data["id_token"]
        with self.store.locked():
            current_profile = self.store.load_profile()
            if current_profile and current_profile != existing_profile:
                raise AuthenticationRequired("Saved account profile changed during sign-in; retry")
            current_credentials = self.store.load()
            if current_credentials and current_credentials.get("subject") != subject:
                raise AuthenticationRequired("Saved account changed during sign-in; refusing to replace it")
            self.store.save_profile(profile)
            if record is not None:
                self.store.save(record)
        return {
            "subject": subject,
            "scopes": sorted(token_data["scopes"]),
            "access_expires_at": now + token_data["expires_in"],
            "plan_usage_enabled": plan_usage_enabled,
        }

    def get_access_token(self, refresh_margin_seconds: int = 60) -> str:
        """Return a usable access token, refreshing under a cross-process lock."""
        with self.store.locked():
            profile = self.store.load_profile()
            if profile and profile.get("plan_usage_enabled") is False:
                raise ConsentRequired("ChatGPT plan usage is disabled because its required consent was not granted")
            record = self.store.load()
            if record is None:
                raise AuthenticationRequired("Connect a ChatGPT account with `vih_ai.cli login` first")
            if not has_plan_usage_consent(record["scopes"]):
                raise ConsentRequired("ChatGPT plan-usage consent is missing; sign in again and grant it")

            now = int(self.clock())
            expires_at = record["access_expires_at"]
            if expires_at > now + refresh_margin_seconds:
                return record["access_token"]
            if now >= record["refresh_expires_at"]:
                self.store.clear()
                raise AuthenticationRequired("Refresh token has expired; connect the account again")
            if now < record["refresh_earliest_at"]:
                if expires_at > now:
                    return record["access_token"]
                raise AuthenticationRequired("Access token expired before it could be refreshed; sign in again")

            metadata = self.get_discovery()
            payload = {
                "grant_type": "refresh_token",
                "refresh_token": record["refresh_token"],
                "client_id": record["client_id"],
                "resource": RESOURCE,
            }
            response = self._post_form(metadata["token_endpoint"], payload)
            try:
                self._raise_for_oauth_response(response, refresh=True)
            except AuthenticationRequired:
                self.store.clear()
                raise
            refreshed = self._parse_token_response(response, record["scopes"])
            if not has_plan_usage_consent(refreshed["scopes"]):
                self.store.save_profile({
                    "schema_version": 1,
                    "client_id": record["client_id"],
                    "host_id": record["host_id"],
                    "subject": record["subject"],
                    "plan_usage_enabled": False,
                    "scopes": sorted(refreshed["scopes"]),
                })
                raise ConsentRequired("Refreshed session no longer has ChatGPT plan-usage consent")
            if refreshed.get("refresh_token") == record["refresh_token"]:
                raise AuthenticationRequired("OpenAI did not rotate the refresh token; sign in again")

            record.update(
                access_token=refreshed["access_token"],
                refresh_token=refreshed["refresh_token"],
                access_expires_at=now + refreshed["expires_in"],
                refresh_earliest_at=refreshed["earliest_refresh_at"],
                refresh_expires_at=now + 30 * 24 * 60 * 60,
                scopes=sorted(refreshed["scopes"]),
            )
            self.store.save(record)
            return record["access_token"]

    def status(self) -> dict:
        """Return non-secret local connection metadata without network requests."""
        record = self.store.load()
        profile = self.store.load_profile()
        identity_verified = profile is not None or record is not None
        plan_usage_consent = bool(
            record
            and has_plan_usage_consent(record["scopes"])
            and (profile is None or profile.get("plan_usage_enabled", True))
        )
        scopes = (
            list(record["scopes"])
            if record is not None
            else list(profile.get("scopes", [])) if profile is not None else []
        )
        status = {
            "connected": identity_verified,
            "identity_verified": identity_verified,
            "registration_saved": profile is not None,
            "plan_usage_consent": plan_usage_consent,
            "scopes": scopes,
            "access_expires_at": record["access_expires_at"] if record else None,
            "access_token_expired": record["access_expires_at"] <= int(self.clock()) if record else None,
            "refresh_expires_at": record["refresh_expires_at"] if record else None,
        }
        return status

    def logout(self, revoke_remote: bool = False) -> dict:
        """Clear local tokens; contact the provider only when explicitly requested."""
        record = self.store.load()
        profile = self.store.load_profile()
        profile_has_id_token = bool(profile and profile.get("id_token"))
        if record is None and not profile_has_id_token:
            return {"local_cleared": False, "remote_revoked": False}
        remote_revoked = self._revoke_refresh_token(record) if revoke_remote and record else False
        if profile is not None and profile_has_id_token:
            retained_profile = dict(profile)
            retained_profile.pop("id_token", None)
            self.store.save_profile(retained_profile)
        self.store.clear()
        return {"local_cleared": True, "remote_revoked": remote_revoked}

    def _revoke_refresh_token(self, record: dict) -> bool:
        import requests

        try:
            metadata = self.get_discovery()
        except SIWCError:
            return False
        endpoint = metadata.get("revocation_endpoint")
        if not isinstance(endpoint, str) or not _is_trusted_auth_url(endpoint):
            return False
        try:
            response = self.session.post(
                endpoint,
                data={
                    "token": record["refresh_token"],
                    "token_type_hint": "refresh_token",
                    "client_id": record["client_id"],
                },
                timeout=20,
                allow_redirects=False,
            )
        except requests.RequestException:
            return False
        return response.status_code == 200

    def _post_form(self, endpoint: str, data: dict):
        import requests

        try:
            return self.session.post(endpoint, data=data, timeout=20, allow_redirects=False)
        except requests.RequestException as exc:
            raise SIWCError("OpenAI sign-in request failed; no fallback was attempted") from exc

    @staticmethod
    def _response_diagnostics(response) -> dict:
        status_code = getattr(response, "status_code", None)
        body_shape = "unavailable"
        error_code = None
        error_param = None
        try:
            body = response.json()
        except (ValueError, AttributeError):
            body = None
            body_shape = "invalid_json"

        if isinstance(body, dict):
            error = body.get("error")
            detail = body.get("detail")
            if isinstance(error, dict):
                body_shape = "error_object"
                candidate = error.get("code") or error.get("type")
                param_candidate = error.get("param")
            elif isinstance(error, str):
                body_shape = "error_string"
                candidate = error
                param_candidate = None
            elif detail is not None:
                body_shape = "detail_object"
                candidate = detail.get("code") if isinstance(detail, dict) else None
                param_candidate = detail.get("param") if isinstance(detail, dict) else None
            else:
                body_shape = "other_object"
                candidate = None
                param_candidate = None
            if (
                isinstance(candidate, str)
                and 1 <= len(candidate) <= 100
                and all(char.isascii() and (char.isalnum() or char in "_.-") for char in candidate)
            ):
                error_code = candidate
            if (
                isinstance(param_candidate, str)
                and 1 <= len(param_candidate) <= 128
                and all(char.isascii() and (char.isalnum() or char in "_.[]-") for char in param_candidate)
            ):
                error_param = param_candidate
        elif isinstance(body, list):
            body_shape = "array"
        elif body is not None:
            body_shape = "scalar"

        request_id = None
        headers = getattr(response, "headers", None)
        if isinstance(headers, Mapping):
            for key, value in headers.items():
                if isinstance(key, str) and key.lower() in {"x-request-id", "request-id"}:
                    if (
                        isinstance(value, str)
                        and 1 <= len(value) <= 128
                        and all(char.isascii() and (char.isalnum() or char in "_.:-") for char in value)
                    ):
                        request_id = value
                        break
        return {
            "status_code": status_code if isinstance(status_code, int) else None,
            "error_code": error_code,
            "request_id": request_id,
            "body_shape": body_shape,
            "error_param": error_param,
        }

    @staticmethod
    def _raise_for_oauth_response(response, refresh: bool = False, direct_admission: bool = False) -> None:
        if response.status_code == 200:
            return
        diagnostics = SIWCAuthClient._response_diagnostics(response)
        status_code = diagnostics["status_code"]
        error_code = diagnostics["error_code"]

        if error_code == "subscription_sharing_unsupported_capability":
            raise UnsupportedCapability(
                "Unsupported capability for this SIWC route; remove unsupported fields",
                **diagnostics,
            )
        if error_code == "subscription_sharing_usage_unavailable" or status_code == 503:
            raise UsageUnavailable(
                "ChatGPT plan-usage service is temporarily unavailable; retry later",
                **diagnostics,
            )
        if status_code in (400, 401) and error_code == "invalid_client":
            raise SIWCError("SIWC client registration was rejected; review the local integration", **diagnostics)
        terminal_refresh_errors = {
            "invalid_grant",
            "invalid_refresh_token",
            "token_expired",
            "refresh_token_expired",
            "refresh_token_invalidated",
            "refresh_token_reused",
        }
        if status_code in (400, 401) and error_code in terminal_refresh_errors:
            raise AuthenticationRequired(
                "Saved sign-in expired or was revoked; sign in again",
                **diagnostics,
            )
        if direct_admission and status_code == 401:
            raise DirectAdmissionRejected(
                "OpenAI rejected direct ChatGPT plan usage for this account or granted scope; review eligibility and permissions",
                **diagnostics,
            )
        if status_code == 403:
            if error_code in {"chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context"}:
                message = "SIWC permission context was not authorized; review client and grant configuration"
            elif error_code == "subscription_sharing_route_not_supported":
                message = "The SIWC route is not supported for this account; check the documented endpoint and method"
            elif error_code == "subscription_sharing_user_not_eligible":
                message = "The selected account or workspace is not eligible for ChatGPT plan usage"
            else:
                message = "OpenAI rejected SIWC admission; check account eligibility, policy, and serving region"
            raise AdmissionRejected(message, **diagnostics)
        if status_code == 429:
            if error_code in {
                "subscription_sharing_usage_limit_exceeded",
                "usage_limit_reached",
                "insufficient_quota",
            }:
                raise QuotaExhausted(
                    "ChatGPT plan usage limit reached; no paid fallback was attempted",
                    **diagnostics,
                )
            raise RateLimited("OpenAI rate limit reached; retry later", **diagnostics)
        raise SIWCError(f"OpenAI request failed with HTTP {status_code}", **diagnostics)

    @staticmethod
    def _parse_token_response(response, fallback_scopes: Sequence[str]) -> dict:
        try:
            payload = response.json()
        except (ValueError, AttributeError) as exc:
            raise SIWCError("OpenAI returned an invalid token response") from exc
        if not isinstance(payload, dict):
            raise SIWCError("OpenAI returned an invalid token response")
        access_token = payload.get("access_token")
        refresh_token = payload.get("refresh_token")
        token_type = payload.get("token_type")
        expires_in = payload.get("expires_in")
        earliest_refresh_at = payload.get("earliest_refresh_at")
        raw_scope = payload.get("scope")
        id_token = payload.get("id_token")
        if raw_scope is None:
            scopes = frozenset(fallback_scopes)
        elif isinstance(raw_scope, str):
            scopes = frozenset(raw_scope.split())
        else:
            raise SIWCError("OpenAI returned an invalid scope value")
        if not isinstance(access_token, str) or not access_token:
            raise SIWCError("OpenAI token response did not contain an access token")
        if refresh_token is not None and (not isinstance(refresh_token, str) or not refresh_token):
            raise SIWCError("OpenAI returned an invalid refresh token")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise SIWCError("OpenAI returned an unsupported token type")
        if not isinstance(expires_in, int) or isinstance(expires_in, bool) or expires_in <= 0:
            raise SIWCError("OpenAI returned an invalid access-token lifetime")
        if has_plan_usage_consent(scopes):
            if not isinstance(refresh_token, str) or not refresh_token:
                raise SIWCError("OpenAI did not return the rotating refresh token required for plan usage")
            if not isinstance(earliest_refresh_at, int) or isinstance(earliest_refresh_at, bool):
                raise SIWCError("OpenAI returned an invalid refresh timing value")
        elif earliest_refresh_at is not None and (
            not isinstance(earliest_refresh_at, int) or isinstance(earliest_refresh_at, bool)
        ):
            raise SIWCError("OpenAI returned an invalid refresh timing value")
        if id_token is not None and (not isinstance(id_token, str) or not id_token):
            raise SIWCError("OpenAI returned an invalid ID token")
        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_in": expires_in,
            "earliest_refresh_at": earliest_refresh_at,
            "id_token": id_token,
            "scopes": scopes,
        }


def _create_loopback_callback_server(timeout_seconds: int):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlsplit

    class CallbackHTTPServer(HTTPServer):
        callback_params = None

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                request = urlsplit(self.path)
                if request.path != "/auth/callback":
                    self.send_error(404)
                    return
                params = parse_qs(request.query, keep_blank_values=True, max_num_fields=16)
            except ValueError:
                self.send_error(400)
                return
            setattr(self.server, "callback_params", params)
            body = b"Sign-in callback received. Return to the VIH terminal."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = CallbackHTTPServer(("127.0.0.1", 0), CallbackHandler)
    server.timeout = timeout_seconds
    return server


def _is_trusted_auth_url(value: str) -> bool:
    from urllib.parse import urlsplit

    parsed = urlsplit(value)
    return (
        parsed.scheme == "https"
        and parsed.hostname == "auth.openai.com"
        and parsed.username is None
        and parsed.password is None
        and parsed.port in (None, 443)
        and not parsed.fragment
    )


def _is_valid_callback_url(value: str) -> bool:
    from urllib.parse import urlsplit

    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "http"
        and parsed.hostname == "127.0.0.1"
        and port is not None
        and 1 <= port <= 65535
        and parsed.path == "/auth/callback"
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
    )
