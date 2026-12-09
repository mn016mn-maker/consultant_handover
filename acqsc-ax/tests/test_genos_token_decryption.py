"""실제 복호화 서버나 인증정보를 사용하지 않는 설정 테스트."""

import os
import unittest
from unittest.mock import Mock, patch

import requests

from app.config import Settings, decrypt_key


class GenosTokenDecryptionTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"MCP_BACKEND": "mock"}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def response(self, post, body, status=200):
        response = Mock(status_code=status)
        response.json.return_value = body
        post.return_value.__enter__.return_value = response
        return response

    @patch("app.config.requests.post")
    def test_cipher_is_decrypted_and_used_by_settings(self, post):
        os.environ.update(GENOS_BEARER_TOKEN_CIPHER="fake-cipher",
                          DAMO_DECRYPT_URL="https://decrypt.invalid/decrypt")
        self.response(post, {"values": ["fake-plain-token"]})
        settings = Settings.from_env()
        self.assertEqual(settings.genos_bearer_token, "fake-plain-token")
        post.assert_called_once_with(
            "https://decrypt.invalid/decrypt", json={"values": ["fake-cipher"]},
            timeout=(3, 10), allow_redirects=False,
        )

    @patch("app.config.requests.post")
    def test_plain_token_skips_decryption(self, post):
        os.environ["GENOS_BEARER_TOKEN"] = "fake-plain-token"
        self.assertEqual(Settings.from_env().genos_bearer_token, "fake-plain-token")
        post.assert_not_called()

    @patch("app.config.requests.post")
    def test_no_token_has_no_hardcoded_fallback(self, post):
        self.assertIsNone(Settings.from_env().genos_bearer_token)
        post.assert_not_called()

    @patch("app.config.requests.post")
    def test_conflicting_values_fail_without_network(self, post):
        os.environ.update(GENOS_BEARER_TOKEN="fake-plain", GENOS_BEARER_TOKEN_CIPHER="fake-cipher")
        with self.assertRaises(ValueError):
            Settings.from_env()
        post.assert_not_called()

    @patch("app.config.requests.post")
    def test_missing_url_uses_original_token(self, post):
        os.environ["GENOS_BEARER_TOKEN_CIPHER"] = "fake-cipher"
        self.assertEqual(Settings.from_env().genos_bearer_token, "fake-cipher")
        post.assert_not_called()

    @patch("app.config.requests.post")
    def test_invalid_responses_use_original_token(self, post):
        for body in ({"values": []}, {"values": [""]}, {"values": [42]},
                     {"values": ["one", "two"]}, {"data": {"values": ["token"]}}, []):
            with self.subTest(body=body):
                self.response(post, body)
                self.assertEqual(decrypt_key("https://decrypt.invalid/decrypt", "fake-cipher"), "fake-cipher")

    @patch("app.config.requests.post")
    def test_timeout_does_not_expose_secret(self, post):
        post.side_effect = requests.Timeout("secret-in-transport-exception")
        with patch("app.config.logger.warning") as warning:
            self.assertEqual(decrypt_key("https://decrypt.invalid/decrypt", "fake-cipher"), "fake-cipher")
        self.assertNotIn("secret-in-transport", str(warning.call_args))
        self.assertNotIn("fake-cipher", str(warning.call_args))

    @patch("app.config.requests.post")
    def test_http_error_and_redirect_use_original_token(self, post):
        response = self.response(post, {"values": ["fake-token"]}, status=500)
        response.raise_for_status.side_effect = requests.HTTPError("secret-body")
        self.assertEqual(decrypt_key("https://decrypt.invalid/decrypt", "fake-cipher"), "fake-cipher")
        self.response(post, {"values": ["fake-token"]}, status=302)
        self.assertEqual(decrypt_key("https://decrypt.invalid/decrypt", "fake-cipher"), "fake-cipher")


if __name__ == "__main__":
    unittest.main()
