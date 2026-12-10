"""Direct Responses API client for the explicit SIWC proof of concept."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

import requests

from vih_ai.auth.siwc import (
    AdmissionRejected,
    DirectAdmissionRejected,
    IncompleteResponse,
    QuotaExhausted,
    RateLimited,
    SIWCError,
    UnsupportedCapability,
    UsageUnavailable,
)

API_BASE = "https://api.openai.com/v1"
RESPONSES_URL = f"{API_BASE}/responses"
MODELS_URL = f"{API_BASE}/models"
MAX_OUTPUT_CHARACTERS = 8_192
MAX_PROMPT_CHARACTERS = 20_000
STREAM_CHUNK_BYTES = 4_096
MAX_STREAM_LINE_BYTES = 128 * 1024
MAX_STREAM_RESPONSE_BYTES = 1024 * 1024


class SIWCProvider:
    """Use SIWC bearer tokens with the public OpenAI Responses API only."""

    def __init__(self, auth, session=None):
        self.auth = auth
        self.session = session or requests.Session()

    def list_models(self) -> list[dict[str, str]]:
        """List account-visible models without exposing the bearer token."""
        token = self.auth.get_access_token()
        try:
            response = self.session.get(
                MODELS_URL,
                headers={"Authorization": f"Bearer {token}"},
                timeout=20,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise SIWCError("OpenAI model discovery failed; retry when online") from exc
        if response.status_code != 200:
            self.auth._raise_for_oauth_response(response, direct_admission=True)
        try:
            payload = response.json()
        except (ValueError, AttributeError) as exc:
            raise SIWCError("OpenAI returned an invalid model list") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
            raise SIWCError("OpenAI returned an unexpected model-list shape")

        models = []
        for model in payload["models"]:
            if not isinstance(model, dict) or model.get("visibility") != "list":
                continue
            model_id = model.get("slug")
            name = model.get("display_name")
            if isinstance(model_id, str) and model_id and isinstance(name, str) and name:
                models.append({"id": model_id, "name": name})
        return models

    def generate_json(
        self,
        model: str,
        prompt: str,
        max_output_characters: int = MAX_OUTPUT_CHARACTERS,
    ) -> dict[str, Any]:
        """Stream one authorized request and accept only a top-level JSON object."""
        text = self._generate_text(
            model,
            prompt,
            max_output_characters=max_output_characters,
            max_prompt_characters=MAX_PROMPT_CHARACTERS,
        )
        try:
            value = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise IncompleteResponse("Model output was not valid JSON") from exc
        if not isinstance(value, dict):
            raise IncompleteResponse("Model output was not a JSON object")
        return value

    def generate_test_json(
        self,
        model: str,
        prompt: str,
        max_output_characters: int = MAX_OUTPUT_CHARACTERS,
    ) -> dict[str, Any]:
        """Stream one synthetic prompt and validate the tiny POC response."""
        text = self._generate_text(
            model,
            prompt,
            max_output_characters=max_output_characters,
            max_prompt_characters=2_000,
        )
        return validate_test_json(text)

    def _generate_text(
        self,
        model: str,
        prompt: str,
        *,
        max_output_characters: int,
        max_prompt_characters: int,
    ) -> str:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("An explicit account-visible model id is required")
        if (
            not isinstance(prompt, str)
            or not prompt.strip()
            or len(prompt) > max_prompt_characters
        ):
            raise ValueError(f"Prompt must contain 1–{max_prompt_characters} characters")
        if not isinstance(max_output_characters, int) or not 1 <= max_output_characters <= 32_768:
            raise ValueError("Local output-character limit is outside the safe range")

        token = self.auth.get_access_token()
        request_body = {
            "model": model,
            "input": [{"role": "user", "content": prompt}],
            "store": False,
            "stream": True,
        }
        try:
            response = self.session.post(
                RESPONSES_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=request_body,
                stream=True,
                timeout=(10, 90),
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise SIWCError("OpenAI inference request failed; no billing fallback was attempted") from exc

        try:
            if response.status_code != 200:
                self.auth._raise_for_oauth_response(response, direct_admission=True)
            return self._consume_text_stream(response, max_output_characters)
        finally:
            response.close()

    @staticmethod
    def _decode_sse_line(line_bytes: bytes) -> str:
        try:
            return line_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise IncompleteResponse(
                "OpenAI returned a stream event with invalid UTF-8"
            ) from exc

    @staticmethod
    def _iter_sse_lines(response) -> Iterator[str]:
        pending = bytearray()
        total_bytes = 0
        pending_cr = False
        for chunk in response.iter_content(
            chunk_size=STREAM_CHUNK_BYTES,
            decode_unicode=False,
        ):
            if not chunk:
                continue
            if not isinstance(chunk, bytes):
                raise IncompleteResponse("OpenAI returned an invalid stream chunk")
            total_bytes += len(chunk)
            if total_bytes > MAX_STREAM_RESPONSE_BYTES:
                raise IncompleteResponse("OpenAI stream exceeded the local cumulative-byte limit")

            offset = 0
            if pending_cr:
                pending_cr = False
                line_bytes = bytes(pending)
                pending.clear()
                if chunk.startswith(b"\n"):
                    offset = 1
                yield SIWCProvider._decode_sse_line(line_bytes)

            while offset < len(chunk):
                lf_index = chunk.find(b"\n", offset)
                cr_index = chunk.find(b"\r", offset)
                if lf_index == -1:
                    delimiter_index = cr_index
                elif cr_index == -1:
                    delimiter_index = lf_index
                else:
                    delimiter_index = min(lf_index, cr_index)

                if delimiter_index == -1:
                    part_length = len(chunk) - offset
                    if len(pending) + part_length > MAX_STREAM_LINE_BYTES:
                        raise IncompleteResponse("OpenAI stream exceeded the local line-byte limit")
                    pending.extend(memoryview(chunk)[offset:])
                    break

                part_length = delimiter_index - offset
                if len(pending) + part_length > MAX_STREAM_LINE_BYTES:
                    raise IncompleteResponse("OpenAI stream exceeded the local line-byte limit")
                pending.extend(memoryview(chunk)[offset:delimiter_index])

                if chunk[delimiter_index] == 13:
                    if delimiter_index + 1 == len(chunk):
                        pending_cr = True
                        break
                    if chunk[delimiter_index + 1] == 10:
                        offset = delimiter_index + 2
                    else:
                        offset = delimiter_index + 1
                else:
                    offset = delimiter_index + 1

                line_bytes = bytes(pending)
                pending.clear()
                yield SIWCProvider._decode_sse_line(line_bytes)

        if pending_cr or pending:
            line_bytes = bytes(pending)
            yield SIWCProvider._decode_sse_line(line_bytes)

    @staticmethod
    def _consume_text_stream(response, max_output_characters: int) -> str:
        text_parts = []
        char_count = 0
        completed = False
        try:
            for line in SIWCProvider._iter_sse_lines(response):
                if not line:
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    event = json.loads(data)
                except json.JSONDecodeError as exc:
                    raise IncompleteResponse("OpenAI returned a malformed stream event") from exc
                if not isinstance(event, dict):
                    raise IncompleteResponse("OpenAI returned a malformed stream event")
                event_type = event.get("type")
                if event_type == "response.output_text.delta":
                    delta = event.get("delta")
                    if not isinstance(delta, str):
                        raise IncompleteResponse("OpenAI returned an invalid text delta")
                    char_count += len(delta)
                    if char_count > max_output_characters:
                        raise IncompleteResponse("Stream exceeded the local output-character limit")
                    text_parts.append(delta)
                elif event_type == "response.completed":
                    completed = True
                    break
                elif event_type in {"response.failed", "response.incomplete", "error"}:
                    response_error = event.get("response", {}).get("error", {}) if isinstance(event.get("response"), dict) else {}
                    error = event.get("error") if isinstance(event.get("error"), dict) else response_error
                    code = error.get("code") or error.get("type") if isinstance(error, dict) else None
                    diagnostics = _stream_error_diagnostics(response, code, error.get("param") if isinstance(error, dict) else None)
                    if code in {
                        "subscription_sharing_usage_limit_exceeded",
                        "usage_limit_reached",
                        "insufficient_quota",
                    }:
                        raise QuotaExhausted(
                            "ChatGPT plan usage limit reached; no paid fallback was attempted",
                            **diagnostics,
                        )
                    if code in {"rate_limit_exceeded", "requests_rate_limit_exceeded"}:
                        raise RateLimited("OpenAI rate limit reached; retry later", **diagnostics)
                    if code == "subscription_sharing_unsupported_capability":
                        raise UnsupportedCapability(
                            "Unsupported capability for this SIWC route; remove unsupported fields",
                            **diagnostics,
                        )
                    if code == "subscription_sharing_invalid_user":
                        raise DirectAdmissionRejected(
                            "OpenAI rejected the selected account or granted scope; review account eligibility and permissions",
                            **diagnostics,
                        )
                    if code in {
                        "subscription_sharing_user_not_eligible",
                        "subscription_sharing_route_not_supported",
                        "chatpass_v2_scope_not_authorized",
                        "chatpass_v2_invalid_authorization_context",
                    }:
                        message = (
                            "SIWC permission context was not authorized; review client and grant configuration"
                            if code in {"chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context"}
                            else "OpenAI rejected SIWC admission; check account eligibility and serving region"
                        )
                        raise AdmissionRejected(message, **diagnostics)
                    if code in {
                        "subscription_sharing_usage_unavailable",
                        "subscription_sharing_user_unavailable",
                    }:
                        raise UsageUnavailable(
                            "ChatGPT plan-usage service is temporarily unavailable; retry later",
                            **diagnostics,
                        )
                    raise IncompleteResponse("OpenAI did not complete the streamed response", **diagnostics)
        except requests.RequestException as exc:
            raise IncompleteResponse("OpenAI response stream was interrupted") from exc
        if not completed:
            raise IncompleteResponse("OpenAI stream ended without a response.completed event")
        return "".join(text_parts)


def _stream_error_diagnostics(response, error_code, error_param) -> dict:
    def safe_value(value, allowed_characters: str, max_length: int) -> str | None:
        if (
            isinstance(value, str)
            and 1 <= len(value) <= max_length
            and all(char.isascii() and (char.isalnum() or char in allowed_characters) for char in value)
        ):
            return value
        return None

    headers = getattr(response, "headers", None)
    request_id = None
    if isinstance(headers, Mapping):
        for key, value in headers.items():
            if isinstance(key, str) and key.lower() in {"x-request-id", "request-id"}:
                request_id = safe_value(value, "_.:-", 128)
                if request_id:
                    break
    status_code = getattr(response, "status_code", None)
    return {
        "status_code": status_code if isinstance(status_code, int) else None,
        "error_code": safe_value(error_code, "_.-", 100),
        "request_id": request_id,
        "body_shape": "stream_error_event",
        "error_param": safe_value(error_param, "_.[]-", 128),
    }


def validate_test_json(text: str) -> dict[str, str]:
    """Accept only the exact, short Persian-response JSON shape used by the POC."""
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise IncompleteResponse("Model output was not valid JSON") from exc
    if not isinstance(value, dict) or set(value) != {"language", "response"}:
        raise IncompleteResponse("Model output did not match the required JSON object shape")
    if value.get("language") != "fa":
        raise IncompleteResponse("Model output did not identify Persian as the response language")
    response_text = value.get("response")
    if not isinstance(response_text, str) or not response_text.strip() or len(response_text) > 500:
        raise IncompleteResponse("Model response was empty or exceeded the local response limit")
    return {"language": "fa", "response": response_text.strip()}
