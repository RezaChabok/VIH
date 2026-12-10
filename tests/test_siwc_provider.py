import unittest
from unittest.mock import Mock

from vih_ai.providers.siwc_provider import (
    MAX_STREAM_LINE_BYTES,
    MAX_STREAM_RESPONSE_BYTES,
    SIWCProvider,
)


def _chunks(payload: bytes, chunk_size: int = 4096) -> list[bytes]:
    return [payload[index:index + chunk_size] for index in range(0, len(payload), chunk_size)]


def _comment_bytes_with_total_length(total_bytes: int) -> bytes:
    full_comment_line = b":" + b"x" * (MAX_STREAM_LINE_BYTES - 1) + b"\n"
    line_count, remainder = divmod(total_bytes, len(full_comment_line))
    parts = [full_comment_line] * line_count
    if remainder == 1:
        parts.append(b"\n")
    elif remainder > 1:
        parts.append(b":" + b"x" * (remainder - 2) + b"\n")
    payload = b"".join(parts)
    assert len(payload) == total_bytes
    return payload


def _prepare_stream_content(response, chunk_size: int = 7) -> None:
    lines = response.iter_lines.return_value
    if not lines:
        return
    encoded_lines = [line.encode("utf-8") if isinstance(line, str) else line for line in lines]
    payload = b"\n".join(encoded_lines) + b"\n"
    response.iter_content.return_value = _chunks(payload, chunk_size)


class SIWCProviderTests(unittest.TestCase):
    def test_generate_json_accepts_object_with_shared_streaming_contract(self):
        import json

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        expected = {"summary": "synthetic summary", "key_points": [], "cve_ids": []}
        response.iter_lines.return_value = [
            "data: " + json.dumps({
                "type": "response.output_text.delta",
                "delta": json.dumps(expected),
            }),
            "data: " + json.dumps({"type": "response.completed"}),
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        result = provider.generate_json("gpt-test-public", "Return one JSON object.")

        self.assertEqual(result, expected)
        _, kwargs = session.post.call_args
        self.assertEqual(set(kwargs["json"]), {"model", "input", "store", "stream"})
        self.assertIs(kwargs["json"]["store"], False)
        self.assertIs(kwargs["json"]["stream"], True)
        self.assertFalse(kwargs["allow_redirects"])
        response.iter_content.assert_called_once_with(chunk_size=4096, decode_unicode=False)
        response.close.assert_called_once_with()

    def test_model_discovery_returns_only_list_visible_models(self):
        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "models": [
                {"slug": "gpt-test-public-z", "display_name": "Test Public Z", "visibility": "list"},
                {"slug": "gpt-test-hidden", "display_name": "Test Hidden", "visibility": "hidden"},
                {"slug": "gpt-test-public-a", "display_name": "Test Public A", "visibility": "list"},
                {"slug": "gpt-test-internal", "display_name": "Test Internal", "visibility": "internal"},
            ]
        }
        session.get.return_value = response
        provider = SIWCProvider(auth, session=session)

        models = provider.list_models()

        self.assertEqual(models, [
            {"id": "gpt-test-public-z", "name": "Test Public Z"},
            {"id": "gpt-test-public-a", "name": "Test Public A"},
        ])
        auth.get_access_token.assert_called_once_with()
        args, kwargs = session.get.call_args
        self.assertEqual(args[0], "https://api.openai.com/v1/models")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer synthetic-access-token")
        self.assertFalse(kwargs["allow_redirects"])
        self.assertNotIn("synthetic-access-token", repr(models))

    def test_inference_uses_streaming_store_false_and_no_preview_unsupported_fields(self):
        import json

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        text_output = json.dumps({"language": "fa", "response": "سلام"}, ensure_ascii=False)
        response.iter_lines.return_value = [
            "data: " + json.dumps({"type": "response.output_text.delta", "delta": text_output}, ensure_ascii=False),
            "data: " + json.dumps({"type": "response.completed"}),
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        result = provider.generate_test_json(
            "gpt-test-public",
            'Return JSON only: {"language":"fa","response":"سلام"}',
        )

        self.assertEqual(result, {"language": "fa", "response": "سلام"})
        _, kwargs = session.post.call_args
        self.assertEqual(kwargs["json"]["model"], "gpt-test-public")
        self.assertIs(kwargs["json"]["store"], False)
        self.assertIs(kwargs["json"]["stream"], True)
        self.assertTrue(kwargs["stream"])
        self.assertFalse(kwargs["allow_redirects"])
        for unsupported in ("max_output_tokens", "background", "conversation", "temperature"):
            self.assertNotIn(unsupported, kwargs["json"])
        response.close.assert_called_once_with()

    def test_direct_401_detail_body_is_classified_without_clearing_saved_tokens(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock

        from vih_ai.auth.siwc import DirectAdmissionRejected, SIWCAuthClient
        from vih_ai.auth.token_store import TokenStore

        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        store = TokenStore(Path(temp_dir.name) / "credentials")
        record = {
            "schema_version": 1,
            "access_token": "synthetic-access-token",
            "refresh_token": "synthetic-refresh-token",
            "id_token": "synthetic-id-token",
            "client_id": "issued-client-id",
            "host_id": "urn:uuid:00000000-0000-4000-8000-000000000001",
            "subject": "synthetic-subject",
            "scopes": ["offline_access", "resource.invoke", "chatgpt.tokens.use.direct"],
            "access_expires_at": 5000,
            "refresh_earliest_at": 0,
            "refresh_expires_at": 2_593_000,
        }
        store.save(record)
        auth_session = Mock()
        auth = SIWCAuthClient(store=store, session=auth_session, clock=lambda: 1000)
        session = Mock()
        response = Mock()
        response.status_code = 401
        response.json.return_value = {"detail": "private provider diagnostic"}
        session.get.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(DirectAdmissionRejected) as caught:
            provider.list_models()

        self.assertEqual(caught.exception.status_code, 401)
        self.assertEqual(caught.exception.body_shape, "detail_object")
        self.assertNotIn("private provider diagnostic", str(caught.exception))
        saved_record = store.load()
        assert saved_record is not None
        self.assertEqual(saved_record["access_token"], "synthetic-access-token")
        self.assertEqual(saved_record["refresh_token"], "synthetic-refresh-token")
        auth_session.get.assert_not_called()
        auth_session.post.assert_not_called()

    def test_invalid_utf8_stream_fails_closed_and_closes_response(self):
        from vih_ai.auth.siwc import IncompleteResponse

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.iter_lines.return_value = [b"data: \xff"]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(IncompleteResponse):
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        response.close.assert_called_once_with()

    def test_stream_without_completed_event_fails_closed(self):
        import json

        from vih_ai.auth.siwc import IncompleteResponse

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        text_output = json.dumps({"language": "fa", "response": "سلام"}, ensure_ascii=False)
        response.iter_lines.return_value = [
            "data: " + json.dumps({"type": "response.output_text.delta", "delta": text_output}, ensure_ascii=False)
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(IncompleteResponse):
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        response.close.assert_called_once_with()

    def test_cr_only_sse_line_endings_work_when_cr_is_split_at_chunk_boundary(self):
        import json

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        expected = {"status": "complete"}
        output_text = json.dumps(expected)
        output_line = (
            "data: "
            + json.dumps({"type": "response.output_text.delta", "delta": output_text})
        ).encode("utf-8")
        completed_line = (
            "data: " + json.dumps({"type": "response.completed"})
        ).encode("utf-8")
        response.iter_content.return_value = [output_line + b"\r", completed_line + b"\r"]
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        result = provider.generate_json("gpt-test-public", "Return one JSON object.")

        self.assertEqual(result, expected)
        response.close.assert_called_once_with()

    def test_crlf_delimiters_split_across_chunks_are_supported(self):
        import json

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        expected = {"status": "complete"}
        output_text = json.dumps(expected)
        output_line = (
            "data: "
            + json.dumps({"type": "response.output_text.delta", "delta": output_text})
        ).encode("utf-8")
        completed_line = (
            "data: " + json.dumps({"type": "response.completed"})
        ).encode("utf-8")
        response.iter_content.return_value = [
            output_line + b"\r",
            b"\n" + completed_line + b"\r",
            b"\n",
        ]
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        result = provider.generate_json("gpt-test-public", "Return one JSON object.")

        self.assertEqual(result, expected)
        response.close.assert_called_once_with()

    def test_final_sse_line_without_delimiter_is_processed_at_eof(self):
        import json

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        expected = {"status": "complete"}
        output_text = json.dumps(expected)
        output_line = (
            "data: "
            + json.dumps({"type": "response.output_text.delta", "delta": output_text})
        ).encode("utf-8")
        completed_line = (
            "data: " + json.dumps({"type": "response.completed"})
        ).encode("utf-8")
        response.iter_content.return_value = [output_line + b"\n", completed_line]
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        result = provider.generate_json("gpt-test-public", "Return one JSON object.")

        self.assertEqual(result, expected)
        response.close.assert_called_once_with()

    def test_sse_line_at_byte_limit_is_accepted(self):
        import json

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        expected = {"status": "complete"}
        output_text = json.dumps(expected)
        output_line = (
            b"data: "
            + json.dumps({"type": "response.output_text.delta", "delta": output_text}).encode("utf-8")
        )
        completed_line = b"data: " + json.dumps({"type": "response.completed"}).encode("utf-8")
        exact_limit_comment = b":" + b"x" * (MAX_STREAM_LINE_BYTES - 1)
        payload = exact_limit_comment + b"\n" + output_line + b"\n" + completed_line + b"\n"
        response.iter_content.return_value = _chunks(payload)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        result = provider.generate_json("gpt-test-public", "Return one JSON object.")

        self.assertEqual(result, expected)
        response.close.assert_called_once_with()

    def test_total_stream_at_byte_limit_is_accepted(self):
        import json

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        expected = {"status": "complete"}
        output_text = json.dumps(expected)
        output_line = (
            b"data: "
            + json.dumps({"type": "response.output_text.delta", "delta": output_text}).encode("utf-8")
        )
        completed_line = b"data: " + json.dumps({"type": "response.completed"}).encode("utf-8")
        events = output_line + b"\n" + completed_line + b"\n"
        comment_bytes = _comment_bytes_with_total_length(MAX_STREAM_RESPONSE_BYTES - len(events))
        payload = comment_bytes + events
        self.assertEqual(len(payload), MAX_STREAM_RESPONSE_BYTES)
        response.iter_content.return_value = _chunks(payload)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        result = provider.generate_json("gpt-test-public", "Return one JSON object.")

        self.assertEqual(result, expected)
        response.close.assert_called_once_with()

    def test_oversized_sse_line_is_rejected_before_json_parsing(self):
        from vih_ai.auth.siwc import IncompleteResponse

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.iter_lines.return_value = []
        response.iter_content.return_value = _chunks(b"data: " + b"x" * (256 * 1024))
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaisesRegex(IncompleteResponse, "line-byte limit"):
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        response.close.assert_called_once_with()

    def test_cumulative_sse_byte_limit_rejects_many_small_lines(self):
        from vih_ai.auth.siwc import IncompleteResponse

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.iter_lines.return_value = []
        keepalive_body = b":keep-alive\n" * ((1024 * 1024 // 12) + 100)
        response.iter_content.return_value = _chunks(keepalive_body)
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaisesRegex(IncompleteResponse, "cumulative-byte limit"):
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        response.close.assert_called_once_with()

    def test_local_output_cap_aborts_stream_and_never_accepts_partial_json(self):
        from vih_ai.auth.siwc import IncompleteResponse

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.iter_lines.return_value = [
            'data: {"type":"response.output_text.delta","delta":"12345"}',
            'data: {"type":"response.completed"}',
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(IncompleteResponse):
            provider.generate_test_json("gpt-test-public", "synthetic prompt", max_output_characters=4)

        response.close.assert_called_once_with()

    def test_streamed_usage_limit_maps_to_quota_error_without_fallback(self):
        import json

        from vih_ai.auth.siwc import QuotaExhausted

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.headers = {"x-request-id": "req-stream-safe-123"}
        response.iter_lines.return_value = [
            "data: " + json.dumps({
                "type": "response.failed",
                "response": {"error": {"code": "subscription_sharing_usage_limit_exceeded"}},
            })
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(QuotaExhausted) as caught:
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        self.assertEqual(caught.exception.error_code, "subscription_sharing_usage_limit_exceeded")
        self.assertEqual(caught.exception.status_code, 200)
        self.assertEqual(caught.exception.request_id, "req-stream-safe-123")
        self.assertEqual(caught.exception.body_shape, "stream_error_event")
        session.post.assert_called_once()
        session.get.assert_not_called()
        response.close.assert_called_once_with()

    def test_streamed_rate_limit_is_distinct_from_plan_usage_exhaustion(self):
        import json

        from vih_ai.auth.siwc import RateLimited

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.iter_lines.return_value = [
            "data: " + json.dumps({"type": "error", "error": {"code": "rate_limit_exceeded"}})
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(RateLimited) as caught:
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        self.assertEqual(caught.exception.error_code, "rate_limit_exceeded")
        self.assertEqual(caught.exception.status_code, 200)
        session.post.assert_called_once()
        session.get.assert_not_called()
        response.close.assert_called_once_with()

    def test_streamed_user_unavailable_error_is_temporary_service_failure(self):
        import json

        from vih_ai.auth.siwc import UsageUnavailable

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.headers = {"x-request-id": "req-unavailable-123"}
        response.iter_lines.return_value = [
            "data: " + json.dumps({
                "type": "response.failed",
                "response": {"error": {"code": "subscription_sharing_user_unavailable"}},
            })
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(UsageUnavailable) as caught:
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        self.assertEqual(caught.exception.error_code, "subscription_sharing_user_unavailable")
        self.assertEqual(caught.exception.request_id, "req-unavailable-123")
        session.post.assert_called_once()
        response.close.assert_called_once_with()

    def test_streamed_invalid_user_error_is_distinct_from_refresh_expiry(self):
        import json

        from vih_ai.auth.siwc import AuthenticationRequired, DirectAdmissionRejected

        auth = Mock()
        auth.get_access_token.return_value = "synthetic-access-token"
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.iter_lines.return_value = [
            "data: " + json.dumps({
                "type": "response.failed",
                "response": {"error": {"code": "subscription_sharing_invalid_user"}},
            })
        ]
        _prepare_stream_content(response)
        session.post.return_value = response
        provider = SIWCProvider(auth, session=session)

        with self.assertRaises(DirectAdmissionRejected) as caught:
            provider.generate_test_json("gpt-test-public", "synthetic prompt")

        self.assertNotIsInstance(caught.exception, AuthenticationRequired)
        self.assertEqual(caught.exception.error_code, "subscription_sharing_invalid_user")
        self.assertEqual(caught.exception.body_shape, "stream_error_event")
        session.post.assert_called_once()
        response.close.assert_called_once_with()

    def test_invalid_json_shape_is_rejected(self):
        from vih_ai.auth.siwc import IncompleteResponse
        from vih_ai.providers.siwc_provider import validate_test_json

        for text in (
            '{"language":"en","response":"hi"}',
            '{"language":"fa","response":"سلام","extra":true}',
            '{"language":"fa","response":""}',
            "not json",
        ):
            with self.subTest(text=text), self.assertRaises(IncompleteResponse):
                validate_test_json(text)


if __name__ == "__main__":
    unittest.main()
