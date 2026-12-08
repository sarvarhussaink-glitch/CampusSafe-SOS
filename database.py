from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import ConnectionPool


SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS student_profiles (
        email TEXT PRIMARY KEY,
        full_name TEXT NOT NULL DEFAULT '',
        student_id TEXT NOT NULL DEFAULT '',
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trusted_contacts (
        student_email TEXT NOT NULL REFERENCES student_profiles(email) ON DELETE CASCADE,
        contact_email TEXT NOT NULL,
        contact_name TEXT NOT NULL,
        phone TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'accepted', 'declined')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (student_email, contact_email)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS alerts (
        alert_id TEXT PRIMARY KEY,
        student_email TEXT NOT NULL REFERENCES student_profiles(email),
        student_name TEXT NOT NULL,
        student_id TEXT NOT NULL,
        lat DOUBLE PRECISION,
        lng DOUBLE PRECISION,
        accuracy DOUBLE PRECISION,
        silent BOOLEAN NOT NULL DEFAULT FALSE,
        status TEXT NOT NULL CHECK (
            status IN ('ACTIVE', 'ACKNOWLEDGED', 'DISPATCHED', 'RESOLVED')
        ),
        triggered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        resolved_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS alert_recipients (
        alert_id TEXT NOT NULL REFERENCES alerts(alert_id) ON DELETE CASCADE,
        contact_email TEXT NOT NULL,
        contact_name TEXT NOT NULL,
        phone TEXT NOT NULL,
        sms_status TEXT NOT NULL DEFAULT 'pending',
        sms_sid TEXT,
        sms_error TEXT,
        PRIMARY KEY (alert_id, contact_email)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS alerts_student_triggered_idx
    ON alerts (student_email, triggered_at DESC)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS one_open_alert_per_student_idx
    ON alerts (student_email)
    WHERE status IN ('ACTIVE', 'ACKNOWLEDGED', 'DISPATCHED')
    """,
    """
    CREATE INDEX IF NOT EXISTS trusted_contacts_contact_status_idx
    ON trusted_contacts (contact_email, status)
    """,
)


def create_pool(database_url):
    if not database_url:
        raise ValueError("A PostgreSQL connection URL is required.")
    sslmode = conninfo_to_dict(database_url).get("sslmode")
    if sslmode not in {"require", "verify-ca", "verify-full"}:
        raise ValueError(
            "The PostgreSQL connection must enable TLS with sslmode=require "
            "or a stricter mode."
        )
    return ConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=8,
        kwargs={"row_factory": dict_row},
        open=True,
    )


def initialize_schema(pool):
    with pool.connection() as connection:
        for statement in SCHEMA_STATEMENTS:
            connection.execute(statement)


def cleanup_resolved_alerts(pool, retention_days):
    with pool.connection() as connection:
        result = connection.execute(
            """
            DELETE FROM alerts
            WHERE status = 'RESOLVED'
              AND resolved_at < NOW() - (%s * INTERVAL '1 day')
            """,
            (retention_days,),
        )
        return result.rowcount


def save_student_profile(pool, email, full_name, student_id):
    with pool.connection() as connection:
        connection.execute(
            """
            INSERT INTO student_profiles (email, full_name, student_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (email) DO UPDATE
            SET full_name = EXCLUDED.full_name,
                student_id = EXCLUDED.student_id,
                updated_at = NOW()
            """,
            (email, full_name.strip(), student_id.strip()),
        )


def get_student_profile(pool, email):
    with pool.connection() as connection:
        return connection.execute(
            "SELECT email, full_name, student_id FROM student_profiles WHERE email = %s",
            (email,),
        ).fetchone()


def create_contact_request(pool, student_email, contact_email, contact_name, phone):
    with pool.connection() as connection:
        row = connection.execute(
            """
            INSERT INTO trusted_contacts (
                student_email, contact_email, contact_name, phone, status
            )
            VALUES (%s, %s, %s, %s, 'pending')
            ON CONFLICT (student_email, contact_email) DO NOTHING
            RETURNING student_email, contact_email, contact_name, phone, status
            """,
            (
                student_email,
                contact_email,
                contact_name.strip(),
                phone.strip(),
            ),
        ).fetchone()
    if row is None:
        raise ValueError("A trusted-contact request already exists for that email.")
    return row


def list_student_contacts(pool, student_email):
    with pool.connection() as connection:
        return connection.execute(
            """
            SELECT contact_email, contact_name, phone, status
            FROM trusted_contacts
            WHERE student_email = %s
            ORDER BY created_at DESC
            """,
            (student_email,),
        ).fetchall()


def list_pending_contact_requests(pool, contact_email):
    with pool.connection() as connection:
        return connection.execute(
            """
            SELECT student_email, contact_email, contact_name, phone, status, created_at
            FROM trusted_contacts
            WHERE contact_email = %s AND status = 'pending'
            ORDER BY created_at DESC
            """,
            (contact_email,),
        ).fetchall()


def has_contact_link(pool, contact_email):
    with pool.connection() as connection:
        row = connection.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM trusted_contacts
                WHERE contact_email = %s AND status IN ('pending', 'accepted')
            ) AS has_link
            """,
            (contact_email,),
        ).fetchone()
    return bool(row["has_link"])


def respond_to_contact_request(
    pool, student_email, contact_email, accept, confirmed_phone=None
):
    if accept and not confirmed_phone:
        raise ValueError("A confirmed phone number is required to accept the link.")
    status = "accepted" if accept else "declined"
    with pool.connection() as connection:
        return connection.execute(
            """
            UPDATE trusted_contacts
            SET status = %s,
                phone = CASE WHEN %s = 'accepted' THEN %s ELSE phone END,
                updated_at = NOW()
            WHERE student_email = %s
              AND contact_email = %s
              AND status = 'pending'
            RETURNING student_email, contact_email, status
            """,
            (
                status,
                status,
                confirmed_phone,
                student_email,
                contact_email,
            ),
        ).fetchone()


def create_alert(pool, alert):
    with pool.connection() as connection:
        connection.execute(
            """
            INSERT INTO alerts (
                alert_id, student_email, student_name, student_id, lat, lng,
                accuracy, silent, status, triggered_at
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, 'ACTIVE', %s
            )
            """,
            (
                alert["alert_id"],
                alert["student_email"],
                alert["student_name"],
                alert["student_id"],
                alert["lat"],
                alert["lng"],
                alert["accuracy"],
                alert["silent"],
                alert["triggered_at"],
            ),
        )
        contacts = connection.execute(
            """
            SELECT contact_email, contact_name, phone
            FROM trusted_contacts
            WHERE student_email = %s AND status = 'accepted'
            ORDER BY created_at
            """,
            (alert["student_email"],),
        ).fetchall()
        for contact in contacts:
            connection.execute(
                """
                INSERT INTO alert_recipients (
                    alert_id, contact_email, contact_name, phone
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    alert["alert_id"],
                    contact["contact_email"],
                    contact["contact_name"],
                    contact["phone"],
                ),
            )
    return contacts


def has_open_alert(pool, student_email):
    with pool.connection() as connection:
        row = connection.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM alerts
                WHERE student_email = %s
                  AND status IN ('ACTIVE', 'ACKNOWLEDGED', 'DISPATCHED')
            ) AS has_open_alert
            """,
            (student_email,),
        ).fetchone()
    return bool(row["has_open_alert"])


def list_alert_recipients(pool, alert_id):
    with pool.connection() as connection:
        return connection.execute(
            """
            SELECT contact_email, contact_name, phone, sms_status, sms_sid, sms_error
            FROM alert_recipients
            WHERE alert_id = %s
            ORDER BY contact_email
            """,
            (alert_id,),
        ).fetchall()


def update_recipient_sms(pool, alert_id, contact_email, status, sid=None, error=None):
    with pool.connection() as connection:
        connection.execute(
            """
            UPDATE alert_recipients
            SET sms_status = %s, sms_sid = %s, sms_error = %s
            WHERE alert_id = %s AND contact_email = %s
            """,
            (status, sid, error, alert_id, contact_email),
        )


def get_student_alert(pool, alert_id, student_email):
    with pool.connection() as connection:
        return connection.execute(
            """
            SELECT * FROM alerts
            WHERE alert_id = %s AND student_email = %s
            """,
            (alert_id, student_email),
        ).fetchone()


def list_student_alerts(pool, student_email):
    with pool.connection() as connection:
        return connection.execute(
            """
            SELECT * FROM alerts
            WHERE student_email = %s
            ORDER BY triggered_at DESC
            """,
            (student_email,),
        ).fetchall()


def list_security_alerts(pool):
    with pool.connection() as connection:
        return connection.execute(
            "SELECT * FROM alerts ORDER BY triggered_at DESC"
        ).fetchall()


def list_contact_alerts(pool, contact_email):
    with pool.connection() as connection:
        return connection.execute(
            """
            SELECT DISTINCT alerts.*
            FROM alerts
            JOIN trusted_contacts
              ON trusted_contacts.student_email = alerts.student_email
            WHERE trusted_contacts.contact_email = %s
              AND trusted_contacts.status = 'accepted'
            ORDER BY alerts.triggered_at DESC
            """,
            (contact_email,),
        ).fetchall()


def update_alert_status(pool, alert_id, status):
    if status not in {"ACTIVE", "ACKNOWLEDGED", "DISPATCHED", "RESOLVED"}:
        raise ValueError(f"Unsupported alert status: {status}")
    with pool.connection() as connection:
        return connection.execute(
            """
            UPDATE alerts
            SET status = %s,
                resolved_at = CASE WHEN %s = 'RESOLVED' THEN NOW() ELSE NULL END
            WHERE alert_id = %s
            RETURNING alert_id
            """,
            (status, status, alert_id),
        ).fetchone()
