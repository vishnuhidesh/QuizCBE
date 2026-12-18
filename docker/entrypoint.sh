#!/usr/bin/env sh
set -e

# Wait for PostgreSQL to accept connections
python - <<'EOF'
import os, time, psycopg
host = os.environ.get("POSTGRES_HOST", "db")
port = int(os.environ.get("POSTGRES_PORT", "5432"))
db = os.environ.get("POSTGRES_DB", "quiz_platform")
user = os.environ.get("POSTGRES_USER", "quiz_user")
password = os.environ.get("POSTGRES_PASSWORD", "")

for attempt in range(30):
    try:
        with psycopg.connect(host=host, port=port, dbname=db, user=user, password=password, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
        print("PostgreSQL is ready.")
        break
    except Exception as exc:
        print(f"Waiting for PostgreSQL ({attempt + 1}/30): {exc}")
        time.sleep(2)
else:
    raise SystemExit("PostgreSQL did not become ready in time.")
EOF

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
    echo "Running database migrations..."
    python manage.py migrate --noinput
fi

if [ "${RUN_COLLECTSTATIC:-0}" = "1" ]; then
    echo "Collecting static files..."
    python manage.py collectstatic --noinput
fi

if [ "${SEED_DEMO_DATA:-False}" = "True" ] && [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
    echo "Seeding demo data (idempotent)..."
    python manage.py seed_demo || true
fi

exec "$@"
