import html
import re
from datetime import datetime, timezone
from uuid import uuid4

import folium
import psycopg
import streamlit as st
import streamlit.components.v1 as components
from psycopg.errors import UniqueViolation
from psycopg_pool import PoolTimeout
from streamlit.errors import StreamlitSecretNotFoundError
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

import database
from access_control import normalize_email, roles_for_user
from twilio_sms import TwilioSmsError, send_twilio_sms


ALERT_TRANSITIONS = {
    "ACTIVE": ("ACKNOWLEDGED", "DISPATCHED", "RESOLVED"),
    "ACKNOWLEDGED": ("DISPATCHED", "RESOLVED"),
    "DISPATCHED": ("RESOLVED",),
    "RESOLVED": (),
}
E164_PATTERN = re.compile(r"\+[1-9]\d{7,14}")


def load_settings():
    try:
        auth = st.secrets["auth"]
        database_settings = st.secrets["database"]
        access = st.secrets["access"]
    except (StreamlitSecretNotFoundError, KeyError):
        st.error(
            "App configuration is missing. Configure Google OIDC, PostgreSQL, "
            "and access settings in Streamlit secrets."
        )
        st.stop()

    required_auth = (
        "redirect_uri",
        "cookie_secret",
        "client_id",
        "client_secret",
        "server_metadata_url",
    )
    if not all(str(auth.get(key, "")).strip() for key in required_auth):
        st.error("Google OIDC settings are incomplete.")
        st.stop()

    database_url = str(database_settings.get("url", "")).strip()
    if not database_url:
        st.error("The PostgreSQL URL is missing from Streamlit secrets.")
        st.stop()

    admin_emails = access.get("admin_emails", [])
    student_domains = access.get("student_email_domains", [])
    if not isinstance(admin_emails, list) or not admin_emails:
        st.error("Configure at least one security administrator email.")
        st.stop()
    if not isinstance(student_domains, list) or not student_domains:
        st.error("Configure at least one student email domain.")
        st.stop()

    try:
        retention_days = int(access.get("resolved_alert_retention_days", 90))
    except (TypeError, ValueError):
        st.error("Resolved-alert retention must be a positive number of days.")
        st.stop()
    if retention_days < 1:
        st.error("Resolved-alert retention must be a positive number of days.")
        st.stop()

    return database_url, admin_emails, student_domains, retention_days


@st.cache_resource
def get_pool(database_url):
    pool = database.create_pool(database_url)
    database.initialize_schema(pool)
    return pool


def get_twilio_setting(name):
    value = st.secrets.get(name, "")
    return str(value).strip()


def sms_status_label(status):
    labels = {
        "accepted": "Accepted by Twilio; delivery is not confirmed",
        "failed": "Failed",
        "sending": "Attempt outcome unknown",
        "pending": "Not sent",
    }
    return labels.get(status, status)


def build_sms_text(alert):
    location = "Location unavailable."
    if alert["lat"] is not None and alert["lng"] is not None:
        location = (
            f"Location: https://maps.google.com/?q="
            f"{alert['lat']},{alert['lng']}"
        )
    return (
        f"CampusSafe emergency alert for {alert['student_name']} "
        f"(ID: {alert['student_id']}). {location}"
    )


def attempt_sms_delivery(pool, alert, recipient):
    database.update_recipient_sms(
        pool, alert["alert_id"], recipient["contact_email"], "sending"
    )
    try:
        message_sid = send_twilio_sms(
            get_twilio_setting("TWILIO_ACCOUNT_SID"),
            get_twilio_setting("TWILIO_AUTH_TOKEN"),
            get_twilio_setting("TWILIO_FROM_NUMBER"),
            recipient["phone"],
            build_sms_text(alert),
        )
    except TwilioSmsError as error:
        database.update_recipient_sms(
            pool,
            alert["alert_id"],
            recipient["contact_email"],
            "failed",
            error=str(error),
        )
        return False, str(error)

    database.update_recipient_sms(
        pool,
        alert["alert_id"],
        recipient["contact_email"],
        "accepted",
        sid=message_sid,
    )
    return True, None


def render_alert_map(alerts, key, zoom_start=14):
    located_alerts = [
        alert
        for alert in alerts
        if alert["lat"] is not None and alert["lng"] is not None
    ]
    if not located_alerts:
        st.info("No alert location is available.")
        return

    first = located_alerts[0]
    alert_map = folium.Map(
        location=[first["lat"], first["lng"]],
        zoom_start=zoom_start,
        tiles="OpenStreetMap",
    )
    for alert in located_alerts:
        student_name = html.escape(alert["student_name"])
        status = html.escape(alert["status"])
        popup = (
            f"<b>{student_name}</b><br>"
            f"Status: {status}<br>"
            f"Alert: {html.escape(alert['alert_id'])}"
        )
        folium.Marker(
            [alert["lat"], alert["lng"]],
            popup=folium.Popup(popup, max_width=300),
            tooltip=f"{student_name} — {status}",
            icon=folium.Icon(
                color="red" if alert["status"] != "RESOLVED" else "green",
                icon="exclamation-sign" if alert["status"] != "RESOLVED" else "ok",
            ),
        ).add_to(alert_map)
    st_folium(alert_map, width=None, height=430, key=key)


def render_siren(silent):
    if silent:
        st.info("Silent mode is on; no siren will play.")
        return
    components.html(
        """
        <button onclick="playSiren()" style="
          background:#dc2626;color:white;border:0;border-radius:8px;
          padding:10px 16px;font-weight:700;cursor:pointer">
          Play local siren
        </button>
        <script>
        function playSiren() {
          const context = new (window.AudioContext || window.webkitAudioContext)();
          const oscillator = context.createOscillator();
          const gain = context.createGain();
          oscillator.type = "sawtooth";
          oscillator.frequency.setValueAtTime(900, context.currentTime);
          oscillator.frequency.linearRampToValueAtTime(1250, context.currentTime + 0.4);
          gain.gain.setValueAtTime(0.18, context.currentTime);
          oscillator.connect(gain);
          gain.connect(context.destination);
          oscillator.start();
          oscillator.stop(context.currentTime + 1.2);
        }
        </script>
        """,
        height=65,
    )


def render_student_view(pool, email, display_name):
    st.header("Student SOS")
    profile = database.get_student_profile(pool, email)
    profile_name = profile["full_name"] if profile else display_name
    profile_id = profile["student_id"] if profile else ""

    with st.expander("Student profile", expanded=profile is None):
        with st.form("student_profile_form"):
            full_name = st.text_input("Full name", value=profile_name or "")
            student_id = st.text_input("Student ID", value=profile_id or "")
            profile_submitted = st.form_submit_button("Save profile")
        if profile_submitted:
            if not full_name.strip():
                st.error("Enter your name before saving.")
            else:
                database.save_student_profile(pool, email, full_name, student_id)
                st.success("Profile saved.")
                st.rerun()

    profile = database.get_student_profile(pool, email)
    if not profile or not profile["full_name"].strip():
        st.warning("Save your name in your profile before sending an SOS.")
        return

    st.subheader("Trusted contacts")
    with st.form("trusted_contact_form"):
        contact_email = st.text_input("Contact's Google account email")
        contact_name = st.text_input("Contact name")
        contact_phone = st.text_input("Contact mobile number (E.164 format)")
        contact_submitted = st.form_submit_button("Request trusted-contact link")
    if contact_submitted:
        normalized_contact = normalize_email(contact_email)
        if not normalized_contact or "@" not in normalized_contact:
            st.error("Enter a valid contact email address.")
        elif normalized_contact == email:
            st.error("You cannot add your own account as a trusted contact.")
        elif not contact_name.strip():
            st.error("Enter the contact's name.")
        elif not E164_PATTERN.fullmatch(contact_phone.strip()):
            st.error("Enter a phone number in E.164 format, such as +14155552671.")
        else:
            try:
                database.create_contact_request(
                    pool,
                    email,
                    normalized_contact,
                    contact_name,
                    contact_phone,
                )
            except ValueError as error:
                st.error(str(error))
            else:
                st.success(
                    "Request created. The contact must sign in with that Google "
                    "account and accept before receiving alerts."
                )
                st.rerun()

    contacts = database.list_student_contacts(pool, email)
    if contacts:
        st.dataframe(
            [
                {
                    "Contact": row["contact_name"],
                    "Email": row["contact_email"],
                    "Status": row["status"],
                }
                for row in contacts
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No trusted contacts are linked yet.")

    st.subheader("Emergency alert")
    location = get_geolocation(component_key=f"live_geo_{email}")
    if "lat" not in st.session_state:
        st.session_state.lat = None
        st.session_state.lng = None
        st.session_state.accuracy = None
    if location and isinstance(location, dict):
        coords = location.get("coords")
        if coords and coords.get("latitude") is not None and coords.get("longitude") is not None:
            st.session_state.lat = coords["latitude"]
            st.session_state.lng = coords["longitude"]
            st.session_state.accuracy = coords.get("accuracy")
        elif location.get("error"):
            st.warning(
                "Device location is unavailable. You can still send an SOS, "
                "but it will not include a map location."
            )
    if st.session_state.lat is not None:
        st.caption(
            f"Current device location: {st.session_state.lat:.5f}, "
            f"{st.session_state.lng:.5f} "
            f"(accuracy: {st.session_state.accuracy or 'unknown'} m)"
        )
    else:
        st.warning("Device location is not available; the SOS can still be sent.")

    active_exists = database.has_open_alert(pool, email)
    if active_exists:
        st.warning("An active alert already exists. Contact campus security to resolve it.")
    silent = st.checkbox("Silent mode (do not play a local siren)", value=False)
    if st.button(
        "DECLARE DANGER / SOS",
        type="primary",
        use_container_width=True,
        disabled=active_exists,
    ):
        alert = {
            "alert_id": f"SOS-{uuid4().hex}",
            "student_email": email,
            "student_name": profile["full_name"],
            "student_id": profile["student_id"],
            "lat": st.session_state.lat,
            "lng": st.session_state.lng,
            "accuracy": st.session_state.accuracy,
            "silent": silent,
            "triggered_at": datetime.now(timezone.utc),
        }
        try:
            recipients = database.create_alert(pool, alert)
        except UniqueViolation:
            st.warning("An active alert already exists for your account.")
            st.rerun()
        if recipients:
            for recipient in recipients:
                succeeded, error = attempt_sms_delivery(pool, alert, recipient)
                if not succeeded:
                    st.error(
                        f"SMS to {recipient['contact_email']} failed: {error}"
                    )
        else:
            st.warning(
                "The alert was recorded, but no accepted trusted contacts "
                "were available for SMS."
            )
        st.success("Your alert was recorded for campus security.")
        if not silent:
            render_siren(False)
        st.rerun()

    alerts = database.list_student_alerts(pool, email)
    st.subheader("Your alert history")
    if not alerts:
        st.info("You have no alerts.")
    else:
        render_alert_map(alerts, f"student_alert_map_{email}")
        for alert in alerts:
            with st.expander(
                f"{alert['alert_id']} — {alert['status']} — "
                f"{alert['triggered_at']:%Y-%m-%d %H:%M UTC}"
            ):
                st.write(
                    f"**Location accuracy:** "
                    f"{alert['accuracy'] if alert['accuracy'] is not None else 'unknown'} m"
                )
                st.write(f"**Silent mode:** {'Yes' if alert['silent'] else 'No'}")
                recipients = database.list_alert_recipients(pool, alert["alert_id"])
                if recipients:
                    st.write("**SMS delivery**")
                    for recipient in recipients:
                        st.write(
                            f"- {recipient['contact_name']} "
                            f"({recipient['contact_email']}): "
                            f"{sms_status_label(recipient['sms_status'])}"
                        )
                        if recipient["sms_error"]:
                            st.caption(recipient["sms_error"])
                        if recipient["sms_status"] in ("failed", "sending", "pending"):
                            if st.button(
                                f"Retry SMS to {recipient['contact_name']}",
                                key=f"retry_{alert['alert_id']}_{recipient['contact_email']}",
                            ):
                                succeeded, error = attempt_sms_delivery(
                                    pool, alert, recipient
                                )
                                if succeeded:
                                    st.success("Twilio accepted the SMS.")
                                else:
                                    st.error(f"SMS retry failed: {error}")
                                st.rerun()
                else:
                    st.write("No SMS recipients were saved for this alert.")


def render_contact_view(pool, email):
    st.header("Trusted-contact requests")
    requests = database.list_pending_contact_requests(pool, email)
    if not requests:
        st.info("You have no pending trusted-contact requests.")
    for index, request in enumerate(requests):
        with st.container(border=True):
            st.write(
                f"**{request['contact_name']}** ({request['student_email']}) "
                "wants to link you as a trusted contact."
            )
            st.write(f"Number supplied by student: {request['phone']}")
            with st.form(f"contact_response_{index}"):
                confirmed_phone = st.text_input(
                    "Confirm the mobile number that should receive SMS alerts",
                    value=request["phone"],
                )
                accept = st.form_submit_button("Accept and confirm number")
                decline = st.form_submit_button("Decline")
            if accept:
                if not E164_PATTERN.fullmatch(confirmed_phone.strip()):
                    st.error("Enter a valid phone number in E.164 format.")
                else:
                    database.respond_to_contact_request(
                        pool,
                        request["student_email"],
                        email,
                        True,
                        confirmed_phone.strip(),
                    )
                    st.success("Trusted-contact link accepted.")
                    st.rerun()
            elif decline:
                database.respond_to_contact_request(
                    pool, request["student_email"], email, False
                )
                st.info("Request declined.")
                st.rerun()

    st.header("Linked student alerts")
    alerts = database.list_contact_alerts(pool, email)
    if not alerts:
        st.info("No alerts are available from accepted links.")
        return
    render_alert_map(alerts, f"contact_alert_map_{email}")
    for alert in alerts:
        st.write(
            f"**{alert['student_name']}** — {alert['status']} — "
            f"{alert['triggered_at']:%Y-%m-%d %H:%M UTC}"
        )
        if alert["lat"] is None or alert["lng"] is None:
            st.caption("The student did not share a location with this alert.")


def render_security_view(pool):
    st.header("Campus security dashboard")
    alerts = database.list_security_alerts(pool)
    if not alerts:
        st.info("No alerts have been recorded.")
        return

    render_alert_map(alerts, "security_alert_map", zoom_start=12)
    for alert in alerts:
        with st.expander(
            f"{alert['student_name']} ({alert['student_id']}) — "
            f"{alert['status']} — {alert['triggered_at']:%Y-%m-%d %H:%M UTC}"
        ):
            st.write(f"**Student account:** {alert['student_email']}")
            st.write(f"**Alert ID:** {alert['alert_id']}")
            st.write(f"**Silent mode:** {'Yes' if alert['silent'] else 'No'}")
            if alert["lat"] is not None and alert["lng"] is not None:
                st.write(
                    f"**Coordinates:** {alert['lat']:.5f}, {alert['lng']:.5f}; "
                    f"accuracy {alert['accuracy'] or 'unknown'} m"
                )
            recipients = database.list_alert_recipients(pool, alert["alert_id"])
            if recipients:
                st.write("**SMS delivery status**")
                for recipient in recipients:
                    st.write(
                        f"- {recipient['contact_name']} "
                        f"({recipient['contact_email']}): "
                        f"{sms_status_label(recipient['sms_status'])}"
                    )
                    if recipient["sms_error"]:
                        st.caption(recipient["sms_error"])

            transitions = ALERT_TRANSITIONS[alert["status"]]
            if transitions:
                with st.form(f"alert_status_{alert['alert_id']}"):
                    next_status = st.selectbox(
                        "Update status",
                        transitions,
                        key=f"status_select_{alert['alert_id']}",
                    )
                    update = st.form_submit_button("Save status")
                if update:
                    database.update_alert_status(
                        pool, alert["alert_id"], next_status
                    )
                    st.success("Alert status updated.")
                    st.rerun()


def main():
    st.set_page_config(
        page_title="CampusSafe SOS",
        page_icon="🚨",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(
        """
        <style>
        .stButton > button[kind="primary"] {
            background-color: #dc2626 !important;
            border: 3px solid #fca5a5 !important;
            color: white !important;
            font-size: 22px !important;
            font-weight: 800 !important;
            padding: 18px 24px !important;
            border-radius: 16px !important;
        }
        .stButton > button[kind="primary"]:hover {
            background-color: #b91c1c !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    database_url, admin_emails, student_domains, retention_days = load_settings()
    if not st.user.is_logged_in:
        st.title("CampusSafe SOS")
        st.info("Sign in with your Google account to continue.")
        if st.button("Sign in with Google"):
            st.login()
        st.stop()

    email = normalize_email(st.user.get("email", ""))
    if not email or st.user.get("email_verified") is not True:
        st.error("A verified Google email address is required.")
        st.stop()

    try:
        pool = get_pool(database_url)
        today = datetime.now(timezone.utc).date().isoformat()
        if st.session_state.get("last_retention_cleanup") != today:
            database.cleanup_resolved_alerts(pool, retention_days)
            st.session_state.last_retention_cleanup = today
        has_contact_link = database.has_contact_link(pool, email)
    except ValueError as error:
        st.error(f"Database configuration is invalid: {error}")
        st.stop()
    except (psycopg.Error, PoolTimeout, OSError):
        st.error(
            "The secure database is unavailable. Check the PostgreSQL settings "
            "and connection from the hosting service."
        )
        st.stop()

    roles = roles_for_user(
        email,
        admin_emails,
        student_domains,
        has_contact_link,
    )
    if not roles:
        st.error("This Google account is not authorized to use CampusSafe.")
        st.stop()

    st.title("CampusSafe SOS")
    st.caption(f"Signed in as {email}")
    if st.sidebar.button("Sign out"):
        st.logout()

    tab_names = []
    tab_roles = []
    if "student" in roles:
        tab_names.append("Student SOS")
        tab_roles.append("student")
    if "security_admin" in roles:
        tab_names.append("Security")
        tab_roles.append("security_admin")
    if "trusted_contact" in roles:
        tab_names.append("Trusted contact")
        tab_roles.append("trusted_contact")

    tabs = st.tabs(tab_names)
    for tab, role in zip(tabs, tab_roles):
        with tab:
            if role == "student":
                render_student_view(
                    pool,
                    email,
                    st.user.get("name", ""),
                )
            elif role == "security_admin":
                render_security_view(pool)
            else:
                render_contact_view(pool, email)
