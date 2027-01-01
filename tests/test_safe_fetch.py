import socket
import unittest
from unittest.mock import MagicMock, patch

from safe_fetch import UnsafeFetchError, fetch_bounded_text, validate_fetch_url


class SafeFetchTests(unittest.TestCase):
    def test_allowlist_rejects_internal_and_credential_urls(self):
        for url in (
            "http://127.0.0.1/article",
            "https://medium.com@127.0.0.1/article",
            "https://evil.example/article",
            "https://medium.com:8443/article",
        ):
            with self.subTest(url=url), self.assertRaises(UnsafeFetchError):
                validate_fetch_url(url)

    def test_public_dns_all_addresses_are_checked(self):
        with patch("safe_fetch.socket.getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.4", 0)),
        ]), self.assertRaises(UnsafeFetchError):
            fetch_bounded_text("https://medium.com/article")

    def test_redirect_and_oversized_response_are_rejected(self):
        response = MagicMock(status_code=302)
        with patch("safe_fetch._resolve_public_addresses"), patch("safe_fetch.requests.get", return_value=response), self.assertRaises(UnsafeFetchError):
            fetch_bounded_text("https://medium.com/article")

        response = MagicMock(status_code=200)
        response.iter_content.return_value = [b"x" * 11]
        with patch("safe_fetch._resolve_public_addresses"), patch("safe_fetch.requests.get", return_value=response), self.assertRaises(UnsafeFetchError):
            fetch_bounded_text("https://medium.com/article", max_bytes=10)
