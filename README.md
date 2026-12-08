# CampusSafe SOS

CampusSafe is a Streamlit emergency-alert app. It requires Google sign-in and
PostgreSQL before showing any student, trusted-contact, or security data.

## Configure

1. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` for local
   use, or enter the same sections in the Streamlit Community Cloud secrets
   settings. Never commit real secrets.
2. Configure a Google OAuth client. Set the redirect URI to
   `https://campussafe-sos.streamlit.app/oauth2callback` and fill in the
   `[auth]` values.
3. Set `[database].url` to a PostgreSQL connection URL with
   `sslmode=require` or a stricter TLS mode. The database user needs permission
   to create the app's tables and indexes on first startup.
4. Add exact administrator email addresses and student email domains to
   `[access]`. A student invites a trusted contact by email; that contact must
   sign in with that Google account, accept the request, and confirm the mobile
   number before SMS alerts are sent.
5. To send SMS, configure the three root-level `TWILIO_*` values shown in the
   example. An alert is still recorded if SMS delivery fails, and its status is
   shown in the app. "Accepted by Twilio" does not guarantee delivery to a
   handset.
6. Deploy `app.py` to Streamlit Community Cloud only after the code is pushed
   to GitHub and all required secrets and database network access are ready.

Resolved alerts are deleted after the configured retention period (90 days by
default). Active alerts are not automatically deleted. This app does not place
emergency calls; users should contact local emergency services when needed.

## Run locally

Install dependencies from `requirements.txt`, configure local Streamlit
secrets as above, then run:

```powershell
python -m streamlit run app.py
```
