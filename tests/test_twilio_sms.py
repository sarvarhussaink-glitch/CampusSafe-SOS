import base64
import io
import json
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

from twilio_sms import TwilioSmsError, send_twilio_sms


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


class SendTwilioSmsTests(unittest.TestCase):
    @patch("urllib.request.urlopen")
    def test_posts_encoded_message_and_returns_twilio_sid(self, urlopen):
        urlopen.return_value = FakeResponse(b'{"sid":"SM123"}')

        sid = send_twilio_sms(
            "AC123", "secret", "+15550000000", "+14155552671", "Help & location"
        )

        self.assertEqual(sid, "SM123")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(
            request.get_header("Authorization"),
            "Basic " + base64.b64encode(b"AC123:secret").decode("ascii"),
        )
        self.assertEqual(
            urllib.parse.parse_qs(request.data.decode("utf-8")),
            {
                "From": ["+15550000000"],
                "To": ["+14155552671"],
                "Body": ["Help & location"],
            },
        )

    @patch("urllib.request.urlopen")
    def test_rejects_missing_credentials_without_network_request(self, urlopen):
        with self.assertRaisesRegex(TwilioSmsError, "not configured"):
            send_twilio_sms("", "", "", "+14155552671", "Help")

        urlopen.assert_not_called()

    @patch("urllib.request.urlopen")
    def test_reports_twilio_rejection(self, urlopen):
        urlopen.side_effect = urllib.error.HTTPError(
            "https://api.twilio.com",
            400,
            "Bad Request",
            {},
            io.BytesIO(json.dumps({"message": "Invalid To number"}).encode("utf-8")),
        )

        with self.assertRaisesRegex(TwilioSmsError, "Invalid To number"):
            send_twilio_sms(
                "AC123", "secret", "+15550000000", "+14155552671", "Help"
            )

    @patch("urllib.request.urlopen")
    def test_rejects_non_e164_recipient_before_sending(self, urlopen):
        with self.assertRaisesRegex(TwilioSmsError, "E.164"):
            send_twilio_sms("AC123", "secret", "+15550000000", "4155552671", "Help")

        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
