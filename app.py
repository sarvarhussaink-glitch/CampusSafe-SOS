import html
import json
import os
import urllib.parse
from datetime import datetime

import folium
import streamlit as st
import streamlit.components.v1 as components
from streamlit.errors import StreamlitSecretNotFoundError
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

from twilio_sms import TwilioSmsError, send_twilio_sms

# ---------------- PAGE CONFIG ----------------
st.set_page_config(
    page_title="CampusSafe SOS - Student Safety",
    page_icon="🚨",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ---------------- LOCAL STORAGE ----------------
DATA_DIR = "data"
ALERTS_FILE = os.path.join(DATA_DIR, "alerts.json")
PROFILE_FILE = os.path.join(DATA_DIR, "profile.json")
QUEUE_FILE = os.path.join(DATA_DIR, "offline_queue.json")
LAST_LOC_FILE = os.path.join(DATA_DIR, "last_location.json")

os.makedirs(DATA_DIR, exist_ok=True)


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def get_twilio_setting(name):
    value = os.environ.get(name)
    if value:
        return value.strip()
    try:
        return str(st.secrets.get(name, "")).strip()
    except StreamlitSecretNotFoundError:
        return ""


def build_sms_text(alert):
    maps_url = f"https://maps.google.com/?q={alert['lat']},{alert['lng']}"
    return (
        f"DANGER! {alert['student_name']} (ID: {alert['student_id']}) "
        f"is in an emergency and needs immediate help! Live Location: {maps_url}"
    )


def attempt_sms_delivery(alert):
    alert["sms_delivery_status"] = "sending"
    alert.pop("sms_delivery_error", None)
    try:
        message_sid = send_twilio_sms(
            get_twilio_setting("TWILIO_ACCOUNT_SID"),
            get_twilio_setting("TWILIO_AUTH_TOKEN"),
            get_twilio_setting("TWILIO_FROM_NUMBER"),
            alert["contact_phone"].strip(),
            build_sms_text(alert),
        )
    except TwilioSmsError as error:
        alert["sms_delivery_status"] = "failed"
        alert["sms_delivery_error"] = str(error)
    else:
        alert["sms_delivery_status"] = "accepted"
        alert["sms_sid"] = message_sid


def sms_delivery_message(alert):
    status = alert.get("sms_delivery_status")
    if status == "accepted":
        return "Twilio accepted the message; delivery to the phone is not yet confirmed."
    if status == "queued":
        return "SMS queued locally; it will be attempted when the connection is restored."
    if status == "pending":
        return "SMS has not been attempted yet."
    if status == "sending":
        return "SMS attempt outcome is unknown. Check the recipient's phone before retrying."
    if status == "failed":
        return f"SMS was not accepted by Twilio: {alert.get('sms_delivery_error', 'Unknown error')}"
    if status == "not_sent_legacy":
        return "This alert was queued before automatic SMS was configured and was not sent."
    return "No SMS delivery was recorded for this alert."


# ---------------- SESSION STATE INIT ----------------
if "danger_active" not in st.session_state:
    st.session_state.danger_active = False
if "active_alert_id" not in st.session_state:
    st.session_state.active_alert_id = None

last_loc = load_json(LAST_LOC_FILE, {"lat": 28.6139, "lng": 77.2090, "accuracy": 50, "source": "Default Fallback"})
if "lat" not in st.session_state:
    st.session_state.lat = last_loc["lat"]
    st.session_state.lng = last_loc["lng"]
    st.session_state.accuracy = last_loc["accuracy"]
    st.session_state.loc_source = last_loc.get("source", "Cached")

# ---------------- CUSTOM STYLING ----------------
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

# ---------------- GET REAL LIVE DEVICE LOCATION ----------------
st.title("🚨 CampusSafe: Student Safety & Emergency Alert System")

loc = get_geolocation(component_key="live_geo")
if loc and isinstance(loc, dict):
    if "coords" in loc and loc["coords"]:
        st.session_state.lat = loc["coords"]["latitude"]
        st.session_state.lng = loc["coords"]["longitude"]
        st.session_state.accuracy = loc["coords"].get("accuracy", 25)
        st.session_state.loc_source = "Live Device GPS / Wi-Fi"
        save_json(
            LAST_LOC_FILE,
            {
                "lat": st.session_state.lat,
                "lng": st.session_state.lng,
                "accuracy": st.session_state.accuracy,
                "source": "Cached Last Known Location",
            },
        )
    elif "error" in loc:
        st.warning(
            f"⚠️ Location permission issue: {loc['error'].get('message', 'Denied')}. "
            "Using last cached location. Please allow Location access in your browser!"
        )

# ---------------- TABS ----------------
tab_student, tab_security, tab_contact = st.tabs(
    ["📱 Student SOS App", "🛡️ Campus Security Dashboard", "👨‍👩‍👧 Trusted Contact Live View"]
)


# ==============================================================================
# TAB 1: STUDENT SOS APP
# ==============================================================================
with tab_student:
    profile = load_json(
        PROFILE_FILE,
        {
            "student_name": "Aarav Sharma",
            "student_id": "STU-2026-104",
            "contact_name": "Mom (Priya)",
            "contact_phone": "+919876543210",
        },
    )

    col_left, col_right = st.columns([1, 1.3], gap="large")

    with col_left:
        st.subheader("🆘 Instant Emergency Trigger")

        silent_mode = st.checkbox("🔇 Silent Mode (Do NOT ring siren if hiding)", value=False)
        weak_net_sim = st.checkbox("📶 Simulate Weak / Offline Network (Queue Mode)", value=False)

        # Big Red Danger Button
        if not st.session_state.danger_active:
            if st.button("🚨 DECLARE DANGER / SOS", type="primary", use_container_width=True):
                alert_id = f"SOS-{int(datetime.now().timestamp())}"
                st.session_state.danger_active = True
                st.session_state.active_alert_id = alert_id

                alert_obj = {
                    "alert_id": alert_id,
                    "student_name": profile["student_name"],
                    "student_id": profile["student_id"],
                    "contact_name": profile["contact_name"],
                    "contact_phone": profile["contact_phone"],
                    "lat": st.session_state.lat,
                    "lng": st.session_state.lng,
                    "accuracy": st.session_state.accuracy,
                    "silent": silent_mode,
                    "status": "ACTIVE",
                    "triggered_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "trail": [[st.session_state.lat, st.session_state.lng]],
                    "sms_delivery_status": "queued" if weak_net_sim else "pending",
                }

                if weak_net_sim:
                    queue = load_json(QUEUE_FILE, [])
                    queue.append(alert_obj)
                    save_json(QUEUE_FILE, queue)
                else:
                    alerts = load_json(ALERTS_FILE, [])
                    # Idempotency check (prevent duplicates)
                    if not any(a["alert_id"] == alert_id for a in alerts):
                        alerts.insert(0, alert_obj)
                        save_json(ALERTS_FILE, alerts)
                        attempt_sms_delivery(alert_obj)
                        save_json(ALERTS_FILE, alerts)
                st.rerun()
        else:
            # Show current security response status
            alerts = load_json(ALERTS_FILE, [])
            my_alert = next((a for a in alerts if a["alert_id"] == st.session_state.active_alert_id), None)
            queued = load_json(QUEUE_FILE, [])
            queued_alert = next(
                (q for q in queued if q["alert_id"] == st.session_state.active_alert_id),
                None,
            )

            if queued_alert:
                st.warning(
                    "⚠️ **Alert queued locally.** "
                    "Automatic SMS will be attempted when the connection is restored."
                )
                if queued_alert:
                    st.caption(sms_delivery_message(queued_alert))
                if not weak_net_sim and queued:
                    # Auto-sync queued alerts when network recovers
                    for q in queued:
                        existing = next(
                            (a for a in alerts if a["alert_id"] == q["alert_id"]),
                            None,
                        )
                        if existing:
                            continue
                        if "sms_delivery_status" not in q:
                            q["sms_delivery_status"] = "not_sent_legacy"
                        alerts.insert(0, q)
                        save_json(ALERTS_FILE, alerts)
                        if q["sms_delivery_status"] == "queued":
                            attempt_sms_delivery(q)
                            save_json(ALERTS_FILE, alerts)
                    save_json(ALERTS_FILE, alerts)
                    save_json(QUEUE_FILE, [])
                    st.rerun()
            elif my_alert:
                status_msgs = {
                    "ACTIVE": "🚨 **DANGER DECLARED!** Emergency SMS status is shown below.",
                    "ACKNOWLEDGED": "👀 **Security ACKNOWLEDGED** your alert!",
                    "DISPATCHED": "🚓 **Security Team DISPATCHED** to your live location!",
                    "RESOLVED": "✅ Alert marked **RESOLVED** by Security.",
                }
                st.error(status_msgs.get(my_alert["status"], my_alert["status"]))
                delivery_status = my_alert.get("sms_delivery_status")
                if delivery_status == "accepted":
                    st.success(sms_delivery_message(my_alert))
                elif delivery_status == "queued":
                    st.warning(sms_delivery_message(my_alert))
                else:
                    st.error(sms_delivery_message(my_alert))
                    if st.button(
                        "Retry emergency SMS via Twilio",
                        key=f"retry_sms_{my_alert['alert_id']}",
                    ):
                        attempt_sms_delivery(my_alert)
                        for alert in alerts:
                            if alert["alert_id"] == my_alert["alert_id"]:
                                alert.update(my_alert)
                                break
                        save_json(ALERTS_FILE, alerts)
                        st.rerun()

            if st.button("✅ I Am Safe / Stop Siren & Reset", use_container_width=True):
                st.session_state.danger_active = False
                st.session_state.active_alert_id = None
                st.rerun()

        # Siren + Native SMS Trigger Component when Danger is Active
        if st.session_state.danger_active:
            sms_text = build_sms_text(
                {
                    "student_name": profile["student_name"],
                    "student_id": profile["student_id"],
                    "lat": st.session_state.lat,
                    "lng": st.session_state.lng,
                }
            )
            encoded_sms = urllib.parse.quote(sms_text)
            clean_phone = html.escape(profile["contact_phone"].strip())
            safe_contact = html.escape(profile["contact_name"])
            safe_js_text = json.dumps(sms_text)
            play_siren_js = "false" if silent_mode else "true"

            components.html(
                f"""
                <div style="background:#450a0a; border:2px solid #ef4444; border-radius:14px; padding:14px; color:white; font-family:system-ui,sans-serif;">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                        <b style="font-size:16px;">{"🔇 SILENT DANGER MODE" if silent_mode else "🔊 SIREN RINGING!"}</b>
                        <button onclick="toggleSiren()" id="sirenBtn"
                            style="background:#ef4444; color:white; border:none; padding:6px 12px; border-radius:8px; cursor:pointer; font-weight:700;">
                            {"Siren Muted" if silent_mode else "🔊 Tap if Muted by Browser"}
                        </button>
                    </div>

                    <a href="sms:{clean_phone}?body={encoded_sms}" target="_top"
                       style="display:block; text-align:center; background:#eab308; color:#0f172a; text-decoration:none;
                              font-weight:800; padding:14px; border-radius:10px; font-size:15px; margin-bottom:8px;">
                        📩 Open SMS app to message {safe_contact} ({clean_phone})
                    </a>

                    <button onclick="copyMsg()" id="copyBtn"
                        style="width:100%; background:#334155; color:white; border:none; padding:10px; border-radius:8px; cursor:pointer; font-weight:600;">
                        📋 Copy Danger Message & GPS Link (For PC)
                    </button>
                </div>

                <script>
                let audioCtx = null;
                let osc = null;
                let lfoTimer = null;
                let isPlaying = false;
                const shouldAutoPlay = {play_siren_js};

                function startSiren() {{
                    if (isPlaying) return;
                    try {{
                        const AudioCtx = window.AudioContext || window.webkitAudioContext;
                        audioCtx = new AudioCtx();
                        if (audioCtx.state === 'suspended') audioCtx.resume();

                        osc = audioCtx.createOscillator();
                        const gain = audioCtx.createGain();
                        osc.type = 'sawtooth';
                        osc.frequency.setValueAtTime(750, audioCtx.currentTime);
                        gain.gain.setValueAtTime(0.35, audioCtx.currentTime);
                        osc.connect(gain);
                        gain.connect(audioCtx.destination);
                        osc.start();

                        let high = true;
                        lfoTimer = setInterval(() => {{
                            if (!audioCtx || !osc) return;
                            osc.frequency.setValueAtTime(high ? 1150 : 650, audioCtx.currentTime);
                            high = !high;
                        }}, 350);

                        isPlaying = true;
                        document.getElementById('sirenBtn').textContent = '🔊 Siren Active (Click to Mute)';
                    }} catch (e) {{}}
                }}

                function stopSiren() {{
                    if (lfoTimer) clearInterval(lfoTimer);
                    if (osc) try {{ osc.stop(); }} catch {{}}
                    if (audioCtx) try {{ audioCtx.close(); }} catch {{}}
                    isPlaying = false;
                    document.getElementById('sirenBtn').textContent = '🔇 Muted (Click to Ring)';
                }}

                function toggleSiren() {{
                    if (isPlaying) stopSiren();
                    else startSiren();
                }}

                function copyMsg() {{
                    navigator.clipboard.writeText({safe_js_text}).then(() => {{
                        document.getElementById('copyBtn').textContent = '✅ Copied Danger Message!';
                    }});
                }}

                if (shouldAutoPlay) {{
                    startSiren();
                }}
                </script>
                """,
                height=195,
            )

        # Profile Form (Saved Offline)
        with st.expander("⚙️ Student & Emergency Contact Setup (Saved Offline)", expanded=False):
            with st.form("profile_form"):
                s_name = st.text_input("Your Name", value=profile["student_name"])
                s_id = st.text_input("Student ID", value=profile["student_id"])
                c_name = st.text_input("Trusted Contact Name", value=profile["contact_name"])
                c_phone = st.text_input("Trusted Contact Phone (with country code)", value=profile["contact_phone"])
                if st.form_submit_button("💾 Save Contact Offline"):
                    save_json(
                        PROFILE_FILE,
                        {
                            "student_name": s_name,
                            "student_id": s_id,
                            "contact_name": c_name,
                            "contact_phone": c_phone,
                        },
                    )
                    st.success("Profile & Emergency Contact saved offline!")
                    st.rerun()

        with st.expander("📨 Automatic SMS Setup (Twilio)"):
            st.write(
                "Automatic SMS requires an active Twilio account and a sender number "
                "authorized for your destination. Add these values to Streamlit secrets "
                "or the app's environment before triggering SOS:"
            )
            st.code(
                'TWILIO_ACCOUNT_SID = "AC..."\n'
                'TWILIO_AUTH_TOKEN = "..."\n'
                'TWILIO_FROM_NUMBER = "+15551234567"',
                language="toml",
            )

    with col_right:
        st.subheader("📍 My Live Location Map (No API Key)")
        st.caption(
            f"**Coordinates:** `{st.session_state.lat:.5f}, {st.session_state.lng:.5f}` "
            f"| **Accuracy:** `±{round(st.session_state.accuracy)}m` "
            f"| **Source:** `{st.session_state.loc_source}`"
        )

        # Folium OpenStreetMap (100% Free, No API Key)
        m = folium.Map(location=[st.session_state.lat, st.session_state.lng], zoom_start=16)
        marker_color = "red" if st.session_state.danger_active else "blue"
        marker_text = (
            f"🚨 DANGER: {profile['student_name']}"
            if st.session_state.danger_active
            else f"📍 You Are Here ({profile['student_name']})"
        )

        folium.Circle(
            location=[st.session_state.lat, st.session_state.lng],
            radius=max(st.session_state.accuracy, 20),
            color=marker_color,
            fill=True,
            fill_opacity=0.2,
        ).add_to(m)

        folium.Marker(
            location=[st.session_state.lat, st.session_state.lng],
            popup=marker_text,
            tooltip=marker_text,
            icon=folium.Icon(color=marker_color, icon="exclamation-sign" if st.session_state.danger_active else "user"),
        ).add_to(m)

        st_folium(m, use_container_width=True, height=400, key="student_map", returned_objects=[])

        if st.button("🔄 Refresh My Current Location"):
            st.rerun()


# ==============================================================================
# TAB 2: CAMPUS SECURITY COMMAND DASHBOARD
# ==============================================================================
with tab_security:
    sec_top1, sec_top2 = st.columns([3, 1])
    with sec_top1:
        st.subheader("🛡️ Campus Security Live Command Center")
    with sec_top2:
        if st.button("🔄 Refresh Alerts", key="sec_refresh", use_container_width=True):
            st.rerun()

    alerts = load_json(ALERTS_FILE, [])

    if not alerts:
        st.info("No emergency SOS alerts received yet. Trigger an alert in the **Student SOS App** tab to test!")
    else:
        s_col1, s_col2 = st.columns([1, 1.4], gap="large")

        with s_col1:
            for idx, alert in enumerate(alerts):
                badge = {"ACTIVE": "🔴 ACTIVE", "ACKNOWLEDGED": "🟡 ACKNOWLEDGED", "DISPATCHED": "🔵 DISPATCHED", "RESOLVED": "🟢 RESOLVED"}.get(
                    alert["status"], alert["status"]
                )
                with st.container(border=True):
                    st.markdown(f"### {alert['student_name']} ({badge})")
                    sms_state = sms_delivery_message(alert)
                    st.write(
                        f"**ID:** `{alert['student_id']}` | **Time:** `{alert['triggered_at']}`  \n"
                        f"**GPS:** `{alert['lat']:.5f}, {alert['lng']:.5f}` (±{round(alert.get('accuracy', 0))}m)  \n"
                        f"**Emergency Contact:** {alert['contact_name']} (`{alert['contact_phone']}`)  \n"
                        f"**SMS:** {sms_state}"
                    )
                    b1, b2, b3 = st.columns(3)
                    if b1.button("Acknowledge", key=f"ack_{idx}", use_container_width=True):
                        alerts[idx]["status"] = "ACKNOWLEDGED"
                        save_json(ALERTS_FILE, alerts)
                        st.rerun()
                    if b2.button("Dispatch Team", key=f"disp_{idx}", use_container_width=True):
                        alerts[idx]["status"] = "DISPATCHED"
                        save_json(ALERTS_FILE, alerts)
                        st.rerun()
                    if b3.button("Resolve", key=f"res_{idx}", use_container_width=True):
                        alerts[idx]["status"] = "RESOLVED"
                        save_json(ALERTS_FILE, alerts)
                        st.rerun()

        with s_col2:
            center_lat, center_lng = alerts[0]["lat"], alerts[0]["lng"]
            sec_map = folium.Map(location=[center_lat, center_lng], zoom_start=15)
            for alert in alerts:
                color = "green" if alert["status"] == "RESOLVED" else "red"
                folium.Marker(
                    location=[alert["lat"], alert["lng"]],
                    popup=f"<b>{alert['student_name']}</b><br>Status: {alert['status']}<br>Time: {alert['triggered_at']}",
                    tooltip=f"{alert['student_name']} ({alert['status']})",
                    icon=folium.Icon(color=color, icon="warning-sign"),
                ).add_to(sec_map)
            st_folium(sec_map, use_container_width=True, height=480, key="security_map", returned_objects=[])


# ==============================================================================
# TAB 3: TRUSTED CONTACT LIVE VIEW
# ==============================================================================
with tab_contact:
    st.subheader("👨‍👩‍👧 Trusted Contact Live Emergency Tracker")
    alerts = load_json(ALERTS_FILE, [])

    if not alerts:
        st.info("No active emergency alerts to track.")
    else:
        selected_id = st.selectbox(
            "Select Alert to Track:",
            options=[a["alert_id"] for a in alerts],
            format_func=lambda aid: next(
                (f"{a['student_name']} — {a['status']} ({a['triggered_at']})" for a in alerts if a["alert_id"] == aid),
                aid,
            ),
        )
        tracked = next(a for a in alerts if a["alert_id"] == selected_id)

        st.error(
            f"🚨 **Tracking:** {tracked['student_name']} | **Status:** {tracked['status']} | "
            f"**Triggered:** {tracked['triggered_at']}"
        )
        t_map = folium.Map(location=[tracked["lat"], tracked["lng"]], zoom_start=16)
        folium.Marker(
            [tracked["lat"], tracked["lng"]],
            popup=f"{tracked['student_name']} ({tracked['status']})",
            icon=folium.Icon(color="red", icon="user"),
        ).add_to(t_map)
        st_folium(t_map, use_container_width=True, height=430, key="track_map", returned_objects=[])