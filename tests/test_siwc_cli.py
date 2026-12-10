import unittest
from unittest.mock import Mock

from vih_ai.cli import main


class SIWCCommandLineTests(unittest.TestCase):
    def test_analysis_without_explicit_live_flag_makes_no_provider_call(self):
        import json
        import tempfile
        from pathlib import Path

        auth = Mock()
        provider = Mock()
        output = []
        with tempfile.TemporaryDirectory() as temp_dir:
            article_path = Path(temp_dir) / "article.json"
            article_path.write_text(json.dumps({
                "id": "fixture-1",
                "title": "Synthetic advisory",
                "source": "Synthetic feed",
                "published_at": "2025-01-01",
                "excerpts": [{"id": "e1", "text": "Synthetic article text for offline gate verification."}],
            }), encoding="utf-8")

            result = main(
                ["analyze", "--input", str(article_path), "--model", "gpt-test-public"],
                auth_client=auth,
                provider=provider,
                is_tty=True,
                input_fn=lambda prompt: "ANALYZE",
                print_fn=output.append,
            )

        self.assertEqual(result, 2)
        self.assertTrue(any("Blocked" in line for line in output))
        provider.generate_json.assert_not_called()
        auth.login.assert_not_called()

    def test_invalid_article_schema_is_rejected_before_typed_confirmation(self):
        import json
        import tempfile
        from pathlib import Path

        provider = Mock()
        confirmations = []
        output = []
        with tempfile.TemporaryDirectory() as temp_dir:
            article_path = Path(temp_dir) / "article.json"
            article_path.write_text(json.dumps({
                "id": "fixture-1",
                "title": "Synthetic advisory",
                "source": "Synthetic feed",
                "published_at": "2025-01-01",
            }), encoding="utf-8")

            result = main(
                [
                    "analyze", "--input", str(article_path), "--model", "gpt-test-public",
                    "--confirm-live",
                ],
                auth_client=Mock(),
                provider=provider,
                is_tty=True,
                input_fn=lambda prompt: confirmations.append(prompt) or "ANALYZE",
                print_fn=output.append,
            )

        self.assertEqual(result, 2)
        self.assertEqual(confirmations, [])
        self.assertTrue(any("Article input" in line for line in output))
        provider.generate_json.assert_not_called()

    def test_analysis_runs_once_after_exact_interactive_confirmation(self):
        import json
        import tempfile
        from pathlib import Path

        auth = Mock()
        provider = Mock()
        provider.generate_json.return_value = {
            "language": "en",
            "summary_fa": "گزارش مصنوعی امنیتی.",
            "topic_tags": ["security"],
            "cve_ids": [],
            "products": [],
            "evidence": ["e1"],
            "confidence": "low",
            "limitations": [],
        }
        confirmations = []
        output = []
        with tempfile.TemporaryDirectory() as temp_dir:
            article_path = Path(temp_dir) / "article.json"
            article_path.write_text(json.dumps({
                "id": "fixture-1",
                "title": "Synthetic advisory",
                "source": "Synthetic feed",
                "published_at": "2025-01-01",
                "excerpts": [{"id": "e1", "text": "Synthetic article text for offline gate verification."}],
            }), encoding="utf-8")

            result = main(
                [
                    "analyze", "--input", str(article_path), "--model", "gpt-test-public",
                    "--confirm-live",
                ],
                auth_client=auth,
                provider=provider,
                is_tty=True,
                input_fn=lambda prompt: confirmations.append(prompt) or "ANALYZE",
                print_fn=output.append,
            )

        self.assertEqual(result, 0)
        self.assertEqual(len(confirmations), 1)
        confirmation = confirmations[0].lower()
        self.assertIn("analyze", confirmation)
        for disclosed_field in (
            "article title",
            "source",
            "publication date",
            "excerpt ids",
            "excerpt text",
            "prompt version",
            "gpt-test-public",
        ):
            with self.subTest(disclosed_field=disclosed_field):
                self.assertIn(disclosed_field, confirmation)
        provider.generate_json.assert_called_once()
        self.assertEqual(provider.generate_json.call_args.args[0], "gpt-test-public")
        self.assertIn("Synthetic article text", provider.generate_json.call_args.args[1])
        rendered = "\n".join(output)
        self.assertIn('"article_id": "fixture-1"', rendered)
        auth.login.assert_not_called()

    def test_analysis_wrong_phrase_or_noninteractive_terminal_makes_no_provider_call(self):
        import json
        import tempfile
        from pathlib import Path

        provider = Mock()
        with tempfile.TemporaryDirectory() as temp_dir:
            article_path = Path(temp_dir) / "article.json"
            article_path.write_text(json.dumps({
                "id": "fixture-1",
                "title": "Synthetic advisory",
                "source": "Synthetic feed",
                "published_at": "2025-01-01",
                "excerpts": [{"id": "e1", "text": "Synthetic article text."}],
            }), encoding="utf-8")
            common_args = [
                "analyze", "--input", str(article_path), "--model", "gpt-test-public",
                "--confirm-live",
            ]

            for is_tty, answer in (
                (True, "SEND"),
                (True, "ANALYZE "),
                (False, "ANALYZE"),
            ):
                with self.subTest(is_tty=is_tty, answer=answer):
                    provider.reset_mock()
                    result = main(
                        common_args,
                        auth_client=Mock(),
                        provider=provider,
                        is_tty=is_tty,
                        input_fn=lambda prompt, answer=answer: answer,
                        print_fn=lambda value: None,
                    )
                    self.assertEqual(result, 2)
                    provider.generate_json.assert_not_called()

    def test_status_is_offline_and_does_not_emit_token_values(self):
        auth = Mock()
        auth.status.return_value = {
            "connected": True,
            "identity_verified": True,
            "registration_saved": True,
            "plan_usage_consent": True,
            "scopes": ["offline_access", "resource.invoke", "chatgpt.tokens.use.direct"],
            "access_expires_at": 4_000_000_000,
            "access_token": "must-not-be-printed",
            "refresh_token": "must-not-be-printed-either",
        }
        provider = Mock()
        output = []

        result = main(
            ["status"],
            auth_client=auth,
            provider=provider,
            is_tty=False,
            print_fn=output.append,
        )

        self.assertEqual(result, 0)
        rendered = "\n".join(output)
        self.assertNotIn("must-not-be-printed", rendered)
        auth.status.assert_called_once_with()
        provider.list_models.assert_not_called()

    def test_live_models_command_needs_typed_gate_before_network(self):
        auth = Mock()
        provider = Mock()

        result = main(
            ["models"],
            auth_client=auth,
            provider=provider,
            is_tty=True,
            input_fn=lambda prompt: "FETCH",
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 2)
        provider.list_models.assert_not_called()
        auth.login.assert_not_called()

    def test_models_runs_only_after_explicit_flag_and_typed_confirmation(self):
        auth = Mock()
        provider = Mock()
        provider.list_models.return_value = [{"id": "gpt-test-public", "name": "Test"}]
        confirmations = []

        def confirm(prompt):
            confirmations.append(prompt)
            return "FETCH"

        result = main(
            ["models", "--confirm-live"],
            auth_client=auth,
            provider=provider,
            is_tty=True,
            input_fn=confirm,
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 0)
        self.assertTrue(confirmations)
        provider.list_models.assert_called_once_with()

    def test_provider_error_shows_only_sanitized_diagnostics_and_request_id(self):
        from vih_ai.auth.siwc import QuotaExhausted

        auth = Mock()
        provider = Mock()
        provider.list_models.side_effect = QuotaExhausted(
            "ChatGPT plan usage limit reached",
            status_code=429,
            error_code="subscription_sharing_usage_limit_exceeded",
            request_id="req-safe-123",
            body_shape="error_object",
        )
        output = []

        result = main(
            ["models", "--confirm-live"],
            auth_client=auth,
            provider=provider,
            is_tty=True,
            input_fn=lambda prompt: "FETCH",
            print_fn=output.append,
        )

        self.assertEqual(result, 2)
        rendered = "\n".join(output)
        self.assertIn("429", rendered)
        self.assertIn("subscription_sharing_usage_limit_exceeded", rendered)
        self.assertIn("req-safe-123", rendered)
        self.assertNotIn("Bearer ", rendered)

    def test_live_command_refuses_noninteractive_tty_even_with_flag(self):
        auth = Mock()
        provider = Mock()

        result = main(
            ["login", "--confirm-live"],
            auth_client=auth,
            provider=provider,
            is_tty=False,
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 2)
        auth.login.assert_not_called()

    def test_login_without_plan_usage_scope_reports_identity_only_mode(self):
        auth = Mock()
        auth.login.return_value = {
            "subject": "synthetic-account-subject",
            "scopes": ["openid", "profile"],
            "plan_usage_enabled": False,
        }
        output = []

        result = main(
            ["login", "--confirm-live"],
            auth_client=auth,
            provider=Mock(),
            is_tty=True,
            input_fn=lambda prompt: "CONNECT",
            print_fn=output.append,
        )

        self.assertEqual(result, 0)
        self.assertTrue(any("plan usage is disabled" in line.lower() for line in output))
        auth.login.assert_called_once_with()

    def test_inference_requires_typed_gate_and_uses_only_synthetic_prompt(self):
        auth = Mock()
        provider = Mock()
        provider.generate_test_json.return_value = {"language": "fa", "response": "سلام"}
        prompts = []

        def confirm(prompt):
            prompts.append(prompt)
            return "SEND"

        result = main(
            ["test", "--model", "gpt-test-public", "--confirm-live"],
            auth_client=auth,
            provider=provider,
            is_tty=True,
            input_fn=confirm,
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 0)
        self.assertTrue(prompts)
        args, kwargs = provider.generate_test_json.call_args
        self.assertEqual(args[0], "gpt-test-public")
        self.assertIn("short Persian greeting", args[1])
        self.assertEqual(kwargs, {})

    def test_local_logout_prompt_mentions_all_tokens_removed(self):
        auth = Mock()
        auth.logout.return_value = {"local_cleared": True, "remote_revoked": False}
        prompts = []

        result = main(
            ["logout", "--confirm-local"],
            auth_client=auth,
            provider=Mock(),
            is_tty=True,
            input_fn=lambda prompt: prompts.append(prompt) or "LOGOUT",
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 0)
        self.assertTrue(any("ID token" in prompt for prompt in prompts))
        auth.logout.assert_called_once_with(revoke_remote=False)

    def test_local_logout_requires_separate_confirmation(self):
        auth = Mock()
        provider = Mock()

        result = main(
            ["logout"],
            auth_client=auth,
            provider=provider,
            is_tty=True,
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 2)
        auth.logout.assert_not_called()

    def test_remote_revocation_requires_live_confirmation_before_logout(self):
        auth = Mock()
        provider = Mock()

        result = main(
            ["logout", "--confirm-local", "--revoke"],
            auth_client=auth,
            provider=provider,
            is_tty=True,
            input_fn=lambda prompt: "LOGOUT",
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 2)
        auth.logout.assert_not_called()

    def test_remote_revocation_refuses_when_local_confirmation_is_wrong(self):
        auth = Mock()
        provider = Mock()

        result = main(
            ["logout", "--confirm-local", "--revoke", "--confirm-live"],
            auth_client=auth,
            provider=provider,
            is_tty=True,
            input_fn=lambda prompt: "not LOGOUT",
            print_fn=lambda value: None,
        )

        self.assertEqual(result, 2)
        auth.logout.assert_not_called()


if __name__ == "__main__":
    unittest.main()
