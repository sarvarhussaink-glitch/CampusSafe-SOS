import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request


class TwilioSmsError(RuntimeError):
    pass


def send_twilio_sms(account_sid, auth_token, from_number, to_number, body):
    if not all((account_sid, auth_token, from_number)):
        raise TwilioSmsError(
            "Twilio is not configured. Set TWILIO_ACCOUNT_SID, "
            "TWILIO_AUTH_TOKEN, and TWILIO_FROM_NUMBER."
        )
    if not re.fullmatch(r"\+[1-9]\d{7,14}", to_number or ""):
        raise TwilioSmsError(
            "The emergency contact number must be in E.164 format, such as +14155552671."
        )

    url = (
        "https://api.twilio.com/2010-04-01/Accounts/"
        f"{urllib.parse.quote(account_sid, safe='')}/Messages.json"
    )
    request_body = urllib.parse.urlencode(
        {"From": from_number, "To": to_number, "Body": body}
    ).encode("utf-8")
    auth_value = base64.b64encode(
        f"{account_sid}:{auth_token}".encode("utf-8")
    ).decode("ascii")
    request = urllib.request.Request(
        url,
        data=request_body,
        headers={
            "Authorization": f"Basic {auth_value}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            response_body = response.read()
    except urllib.error.HTTPError as error:
        response_body = error.read()
        try:
            details = json.loads(response_body).get("message", "Unknown Twilio error")
        except (json.JSONDecodeError, AttributeError):
            details = "Twilio returned an unreadable error response"
        raise TwilioSmsError(
            f"Twilio rejected the SMS (HTTP {error.code}): {details}"
        ) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise TwilioSmsError(f"Could not reach Twilio: {error}") from error

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise TwilioSmsError("Twilio returned an unreadable response.") from error

    message_sid = result.get("sid") if isinstance(result, dict) else None
    if not message_sid:
        raise TwilioSmsError("Twilio did not confirm that it accepted the SMS.")
    return message_sid
