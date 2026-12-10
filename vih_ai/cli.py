"""Safe CLI for the isolated, explicitly authorized SIWC proof of concept."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from vih_ai.analyzer import analyze_article, validate_article_input
from vih_ai.auth.siwc import SIWCError, SIWCAuthClient
from vih_ai.auth.token_store import TokenStore, TokenStoreError
from vih_ai.providers.siwc_provider import SIWCProvider


SYNTHETIC_TEST_PROMPT = (
    'Return exactly one JSON object with keys "language" and "response". '
    'Set "language" to "fa" and "response" to a short Persian greeting. '
    "Do not include Markdown or any other text."
)
_SAFE_STATUS_FIELDS = (
    "connected",
    "identity_verified",
    "registration_saved",
    "plan_usage_consent",
    "scopes",
    "access_expires_at",
    "access_token_expired",
    "refresh_expires_at",
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Isolated VIH Sign in with ChatGPT proof of concept")
    subparsers = parser.add_subparsers(dest="command", required=True)

    login = subparsers.add_parser("login", help="Connect one ChatGPT account using the system browser")
    login.add_argument("--confirm-live", action="store_true", help="authorize a live OAuth sign-in attempt")

    subparsers.add_parser("status", help="Show local connection state without contacting OpenAI")

    models = subparsers.add_parser("models", help="List models visible to the connected account")
    models.add_argument("--confirm-live", action="store_true", help="authorize one live model-list request")

    test = subparsers.add_parser("test", help="Send one synthetic prompt and validate the JSON response")
    test.add_argument("--model", required=True, help="exact model id previously shown by `models`")
    test.add_argument("--confirm-live", action="store_true", help="authorize one live inference request")

    analyze = subparsers.add_parser("analyze", help="analyze one local article using SIWC")
    analyze.add_argument(
        "--input", required=True,
        help="UTF-8 JSON file with id, title, source, published_at, and excerpts",
    )
    analyze.add_argument("--model", required=True, help="exact model id previously shown by `models`")
    analyze.add_argument("--confirm-live", action="store_true", help="authorize one live analysis request")

    logout = subparsers.add_parser("logout", help="Remove locally stored SIWC credentials")
    logout.add_argument("--confirm-local", action="store_true", help="confirm local credential deletion")
    logout.add_argument("--revoke", action="store_true", help="also attempt provider revocation if advertised")
    logout.add_argument("--confirm-live", action="store_true", help="authorize the remote revocation request")
    return parser


def _confirm_live(args, phrase: str, prompt: str, *, is_tty: bool, input_fn, print_fn) -> bool:
    if not args.confirm_live:
        print_fn(f"Blocked: rerun with --confirm-live, then type {phrase} to authorize this request.")
        return False
    if not is_tty:
        print_fn("Blocked: live operations require an interactive terminal for typed confirmation.")
        return False
    try:
        answer = input_fn(f"{prompt} Type {phrase} to continue: ")
    except (EOFError, OSError):
        print_fn("Blocked: confirmation was not received; no request was made.")
        return False
    if answer != phrase:
        print_fn("Blocked: confirmation did not match; no request was made.")
        return False
    return True


def _format_error(exc: Exception) -> str:
    details = []
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        details.append(f"HTTP {status_code}")
    for key, label, allowed, limit in (
        ("body_shape", "body_shape", "_", 32),
        ("error_code", "code", "_.-", 100),
        ("error_param", "param", "_.[]-", 128),
        ("request_id", "request_id", "_.:-", 128),
    ):
        value = getattr(exc, key, None)
        if (
            isinstance(value, str)
            and 1 <= len(value) <= limit
            and all(char.isascii() and (char.isalnum() or char in allowed) for char in value)
        ):
            details.append(f"{label}={value}")
    suffix = f" ({'; '.join(details)})" if details else ""
    return f"Error: {exc}{suffix}"


def _load_article_file(path: str) -> dict:
    max_file_bytes = 64 * 1024
    try:
        article_path = Path(path)
        if not article_path.is_file():
            raise OSError
        with article_path.open("rb") as handle:
            raw = handle.read(max_file_bytes + 1)
    except (OSError, ValueError) as exc:
        raise ValueError("Could not read the selected article input file") from exc
    if len(raw) > max_file_bytes:
        raise ValueError("Article input file exceeds the 64 KiB local limit")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Article input file must contain valid UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Article input file must contain one JSON object")
    return payload


def main(
    argv: Sequence[str] | None = None,
    *,
    auth_client: SIWCAuthClient | None = None,
    provider: SIWCProvider | None = None,
    is_tty: bool | None = None,
    input_fn: Callable[[str], str] | None = None,
    print_fn: Callable[[str], object] | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    interactive: bool = bool(sys.stdin.isatty() if is_tty is None else is_tty)
    input_fn = input if input_fn is None else input_fn
    print_fn = print if print_fn is None else print_fn

    if auth_client is None:
        auth_client = SIWCAuthClient(TokenStore())
    if provider is None:
        provider = SIWCProvider(auth_client)

    try:
        if args.command == "status":
            status = auth_client.status()
            safe_status = {key: status[key] for key in _SAFE_STATUS_FIELDS if key in status}
            print_fn(json.dumps(safe_status, ensure_ascii=False, sort_keys=True))
            return 0

        if args.command == "login":
            if not _confirm_live(
                args,
                "CONNECT",
                "This will open OpenAI sign-in and request ChatGPT plan usage.",
                is_tty=interactive,
                input_fn=input_fn,
                print_fn=print_fn,
            ):
                return 2
            result = auth_client.login()
            granted = ", ".join(result.get("scopes", []))
            if result.get("plan_usage_enabled") is True:
                print_fn(f"Connected for ChatGPT plan usage. Granted scopes: {granted}")
            else:
                print_fn(f"Identity connected; plan usage is disabled. Granted scopes: {granted}")
            return 0

        if args.command == "models":
            if not _confirm_live(
                args,
                "FETCH",
                "This will make one authenticated GET /v1/models request.",
                is_tty=interactive,
                input_fn=input_fn,
                print_fn=print_fn,
            ):
                return 2
            models = provider.list_models()
            for model in models:
                print_fn(f"{model['id']}\t{model['name']}")
            if not models:
                print_fn("No list-visible models were returned for this account.")
            return 0

        if args.command == "test":
            if not _confirm_live(
                args,
                "SEND",
                f"This sends one short synthetic prompt to {args.model}; no article or private data is included.",
                is_tty=interactive,
                input_fn=input_fn,
                print_fn=print_fn,
            ):
                return 2
            result = provider.generate_test_json(args.model, SYNTHETIC_TEST_PROMPT)
            print_fn(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0

        if args.command == "analyze":
            article = validate_article_input(_load_article_file(args.input))
            if not _confirm_live(
                args,
                "ANALYZE",
                f"This sends the selected article title, source, publication date, user-provided excerpt IDs and excerpt text (schema-limited to 12000 characters), and prompt version to OpenAI using SIWC model {args.model}; the local article id is not sent, and no database or Telegram write occurs. The CLI does not verify excerpt provenance.",
                is_tty=interactive,
                input_fn=input_fn,
                print_fn=print_fn,
            ):
                return 2
            result = analyze_article(article, provider, args.model)
            print_fn(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0

        if args.command == "logout":
            if not args.confirm_local:
                print_fn("Blocked: add --confirm-local and type LOGOUT before local credentials are deleted.")
                return 2
            if not interactive:
                print_fn("Blocked: logout requires an interactive terminal for typed confirmation.")
                return 2
            try:
                answer = input_fn("This removes local access/refresh tokens and the retained ID token. Type LOGOUT: ")
            except (EOFError, OSError):
                print_fn("Blocked: confirmation was not received; local credentials were retained.")
                return 2
            if answer.strip() != "LOGOUT":
                print_fn("Blocked: confirmation did not match; local credentials were retained.")
                return 2

            revoke_remote = False
            if args.revoke:
                if not _confirm_live(
                    args,
                    "REVOKE",
                    "This may contact OpenAI's documented revocation endpoint.",
                    is_tty=interactive,
                    input_fn=input_fn,
                    print_fn=print_fn,
                ):
                    return 2
                revoke_remote = True
            result = auth_client.logout(revoke_remote=revoke_remote)
            if result["remote_revoked"]:
                print_fn("Local credentials removed and remote refresh token revocation confirmed.")
            elif revoke_remote:
                print_fn("Local credentials removed; remote revocation could not be confirmed. Revoke the session in account settings.")
            elif result["local_cleared"]:
                print_fn("Local credentials removed; the provider session was not contacted.")
            else:
                print_fn("No local credentials were present.")
            return 0

        parser.error("Unsupported command")
    except (SIWCError, TokenStoreError, ValueError) as exc:
        print_fn(_format_error(exc))
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
