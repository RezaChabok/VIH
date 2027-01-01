import unittest

from bot.assistant_policy import (
    AssistantAccessDenied,
    AssistantPolicy,
    AssistantRateLimited,
    AssistantRequest,
)


class AssistantPolicyTests(unittest.TestCase):
    def test_allowlist_is_fail_closed(self):
        policy = AssistantPolicy(user_ids={7}, chat_ids={9})
        with self.assertRaises(AssistantAccessDenied):
            policy.authorize(AssistantRequest(8, 9, "query"))
        with self.assertRaises(AssistantAccessDenied):
            policy.authorize(AssistantRequest(7, 10, "query"))

    def test_rate_limit_is_scoped_to_user_and_chat(self):
        now = [0.0]
        policy = AssistantPolicy(user_ids={7, 8}, chat_ids={9}, max_requests=2,
                                 window_seconds=10, clock=lambda: now[0])
        request = AssistantRequest(7, 9, "query")
        policy.authorize(request)
        policy.authorize(request)
        with self.assertRaises(AssistantRateLimited):
            policy.authorize(request)
        policy.authorize(AssistantRequest(8, 9, "query"))
        now[0] = 11
        policy.authorize(request)

    def test_empty_or_oversized_query_is_rejected(self):
        policy = AssistantPolicy(user_ids={7}, chat_ids={9})
        with self.assertRaises(AssistantAccessDenied):
            policy.authorize(AssistantRequest(7, 9, "  "))
        with self.assertRaises(AssistantAccessDenied):
            policy.authorize(AssistantRequest(7, 9, "x" * 513))
