import glob
import logging
import os
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager

import psycopg2
from psycopg2.extensions import cursor as PGCursor

try:
    from scripts.isolation_guard import check_isolation_targets  # noqa: F401
except ModuleNotFoundError:
    from isolation_guard import check_isolation_targets  # type: ignore[import-not-found,no-redef]

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("init_db")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("src.server.services.auth_service").setLevel(logging.ERROR)




DB_URL = os.getenv("SUPABASE_DB_SESSION_URL") or os.getenv("SUPABASE_DB_URL")

if __name__ == "__main__":
    _isolation_issues = check_isolation_targets()
    if _isolation_issues:
        logger.error("🚨 致命錯誤：隔離檢查失敗，拒絕執行初始化或遷移操作：%s", ", ".join(_isolation_issues))
        sys.exit(1)


try:
    from src.server.services.auth_service import AuthService
    from src.server.utils import get_supabase_client
    HAS_SERVER_DEPS = True
except ImportError:
    HAS_SERVER_DEPS = False

@contextmanager
def db_transaction() -> Generator[PGCursor, None, None]:
    if not DB_URL:
        logger.error("❌ SUPABASE_DB_URL not set.")
        sys.exit(1)

    conn = None
    retries = 5
    while retries > 0:
        try:
            conn = psycopg2.connect(DB_URL)
            break
        except psycopg2.OperationalError as e:
            retries -= 1
            if retries == 0:
                logger.error(f"❌ DB Connection failed: {e}")
                sys.exit(1)
            logger.warning(f"Connection failed, retrying... ({retries} left)")
            time.sleep(2)

    if conn is None:
        logger.error("❌ Failed to establish database connection.")
        sys.exit(1)

    try:
        conn.autocommit = False
        with conn.cursor() as cursor:
            yield cursor
        conn.commit()
    except Exception as e:
        if conn:
            conn.rollback()
        logger.error(f"❌ Transaction failed & rolled back: {e}")
        raise e
    finally:
        if conn:
            conn.close()

def is_duplicate_user_error(e: Exception) -> bool:
    err_str = str(e).lower()
    if hasattr(e, 'response') and hasattr(e.response, 'text'):
        err_str += f" {e.response.text.lower()}"
    if hasattr(e, 'message'):
        err_str += f" {str(e.message).lower()}"
    if hasattr(e, 'args') and e.args:
        for arg in e.args:
            err_str += f" {str(arg).lower()}"
    return any(k in err_str for k in ["already registered", "already been registered", "already exists", "422", "unprocessable entity"])

def get_latest_migration_version(migration_dir: str = "migration") -> str:
    """Automatically detects the latest SemVer-like directory in the migration folder."""
    subdirs = [d for d in os.listdir(migration_dir) if os.path.isdir(os.path.join(migration_dir, d)) and d[0].isdigit()]
    if not subdirs:
        raise FileNotFoundError(f"🚨 致命錯誤：無法在 {migration_dir} 找到任何版本目錄。拒絕退回舊版，執行 Fail-Fast 崩潰！")
    # Sort by version components to handle 0.10.0 > 0.2.0 correctly
    latest = sorted(subdirs, key=lambda x: [int(c) for d in [x.split('.')] for c in d])[-1]
    logger.info(f"📂 Detected latest migration version: {latest}")
    return latest

def run_migrations(cursor: PGCursor, migration_dir: str = "migration", exclude: set[str] | None = None) -> None:
    logger.info("Running schema migrations...")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version VARCHAR(255) PRIMARY KEY, migrated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL
        );
    """)
    cursor.execute("SELECT version FROM schema_migrations")
    applied = {row[0] for row in cursor.fetchall()}
    
    version = get_latest_migration_version(migration_dir)
    files = sorted(glob.glob(os.path.join(migration_dir, version, "*.sql")))
    exclude = exclude or set()
    skipped_count = 0

    for f_path in files:
        fname = os.path.basename(f_path)
        version_id = f"{version}/{os.path.splitext(fname)[0]}"
        if fname in exclude or version_id in applied:
            skipped_count += 1
            continue
        logger.info(f"Applying: {fname}")
        with open(f_path) as f:
            cursor.execute(f.read())
            cursor.execute("INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING", (version_id,))
    logger.info(f"✅ Schema migrations checked. ({skipped_count} scripts skipped as already applied)")

def seed_data(cursor: PGCursor) -> None:
    version = get_latest_migration_version()
    seed_file = f"migration/{version}/seed_mock_data.sql"
    if os.path.exists(seed_file):
        logger.info(f"🌱 Seeding mock data: {seed_file}")
        with open(seed_file) as f:
            cursor.execute(f.read())

    blog_seed = f"migration/{version}/seed_blog_posts.sql"
    if os.path.exists(blog_seed):
        logger.info(f"🌱 Seeding blog posts: {blog_seed}")
        with open(blog_seed) as f:
            cursor.execute(f.read())

    rag_defaults = f"migration/{version}/seed_rag_defaults.sql"
    if os.path.exists(rag_defaults):
        logger.info(f"🌱 Seeding RAG defaults: {rag_defaults}")
        with open(rag_defaults) as f:
            cursor.execute(f.read())

    logger.info("🔑 Syncing API Keys from Env...")
    api_key_map = [
        ("OPENAI_API_KEY", "OPENAI_API_KEY", "api_keys", "OpenAI API Key"),
        ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "api_keys", "Anthropic API Key"),
        ("GOOGLE_API_KEY", "GOOGLE_API_KEY", "api_keys", "Google AI API Key"),
        ("GEMINI_API_KEY", "GEMINI_API_KEY", "api_keys", "Gemini API Key"),
        ("LOGFIRE_TOKEN", "LOGFIRE_TOKEN", "observability", "Logfire Token"),
        ("HF_TOKEN", "HF_TOKEN", "api_keys", "Hugging Face Access Token"),
    ]
    for env_var, db_key, category, desc in api_key_map:
        val = os.getenv(env_var)
        if val:
            # We want these to be encrypted in the DB
            # Try to use CryptoUtils to encrypt the value correctly
            try:
                from src.server.services.credentials.crypto_utils import CryptoUtils
                encrypted_val = CryptoUtils.encrypt_value(val)
            except Exception as e:
                logger.warning(f"Encryption failed, storing plaintext: {e}")
                encrypted_val = val
            cursor.execute("""
                INSERT INTO archon_settings (key, encrypted_value, is_encrypted, category, description, updated_at)
                VALUES (%s, %s, true, %s, %s, NOW())
                ON CONFLICT (key) DO UPDATE SET 
                    encrypted_value = EXCLUDED.encrypted_value, 
                    is_encrypted = true, 
                    updated_at = NOW();
            """, (db_key, encrypted_val, category, desc))

    # Feature Flags and System Settings
    feature_settings = [
        ("PROJECTS_ENABLED", "true", "features", "Enable or disable Projects and Tasks functionality"),
        ("STYLE_GUIDE_ENABLED", "false", "features", "Show UI style guide and components in navigation"),
        ("DISCONNECT_SCREEN_ENABLED", "true", "features", "Enable the server disconnection overlay"),
        ("LOGFIRE_ENABLED", "false", "features", "Enable Logfire telemetry"),
        ("OLLAMA_INSTANCES", '[{"id":"default","name":"Local Ollama","baseUrl":"http://host.docker.internal:11434","isEnabled":true,"isPrimary":true,"loadBalancingWeight":100,"instanceType":"both"}]', "ollama_instances", "Configured Ollama instances for the system")
    ]
    for key, val, category, desc in feature_settings:
        cursor.execute("""
            INSERT INTO archon_settings (key, value, is_encrypted, category, description, updated_at)
            VALUES (%s, %s, false, %s, %s, NOW())
            ON CONFLICT (key) DO NOTHING;
        """, (key, val, category, desc))

    # Bob Workflow Specific Settings - Physically Hardened (System Protected)
    bob_settings = [
        ("STORY_CANDIDATE_SCORE_THRESHOLD", "80", "marketing", "Minimum score for victory feed", False),
        ("NANA_BANANA_MODEL", "models/gemini-3.1-flash-lite", "marketing", "Image generation model for Nana Banana", False),
        ("MARKETING_MODEL", "models/gemini-3.1-flash-lite", "marketing", "Primary model for marketing content generation", False),
        ("MODEL_CHOICE", "models/gemini-3.1-flash-lite", "system", "Global primary model choice for agents and RAG", False),
        ("SCHEDULER_PROBE_INTERVAL_MINS", "60", "system", "Frequency of system heartbeat probes (minutes)", False),
        ("SCHEDULER_PATROL_INTERVAL_MINS", "60", "system", "Frequency of log auto-repair scans (minutes)", False),
        ("SCHEDULER_SENTINEL_INTERVAL_HOURS", "12", "business", "Frequency of business risk scans (hours)", False),
        ("CRAWLER_104_SEARCH_API", "https://www.104.com.tw/jobs/search/list", "crawling", "104 Search API Endpoint", True),
        ("CRAWLER_104_DETAIL_API", "https://www.104.com.tw/job/ajax/content", "crawling", "104 Job Detail AJAX Endpoint", True),
        ("forced_fallback_tier", "0", "rag_strategy", "Forced Fallback Tier (0=Auto, 1=Tier 1, 2=Tier 2, 3=Tier 3)", False)
    ]
    for key, val, category, desc, is_protected in bob_settings:
        cursor.execute("""
            INSERT INTO archon_settings (key, value, is_encrypted, category, description, is_system_protected, updated_at)
            VALUES (%s, %s, false, %s, %s, %s, NOW())
            ON CONFLICT (key) DO UPDATE SET 
                value = EXCLUDED.value, 
                is_system_protected = EXCLUDED.is_system_protected,
                updated_at = NOW();
        """, (key, val, category, desc, is_protected))

    # Seed LEAN_4_DEVELOPER_ASSISTANT prompt
    logger.info("🌱 Seeding LEAN_4_DEVELOPER_ASSISTANT prompt...")
    cursor.execute("""
        INSERT INTO public.archon_prompts (id, prompt_name, prompt, description, created_at, updated_at, is_system_protected)
        VALUES (
            '83a5dc1f-a20f-4846-81c9-fa19d53bd0d5',
            'LEAN_4_DEVELOPER_ASSISTANT',
            'You are a Lean 4 logic programming copilot. Your objective is to help write correct formal proofs, choose mathematical tactics (like intro, rfl, simp, induction), and repair compile failures. Ensure output is syntactically valid Lean 4 code.',
            'System Lean 4 Proof Assistant prompt',
            NOW(),
            NOW(),
            TRUE
        )
        ON CONFLICT (prompt_name) DO UPDATE SET
            prompt = EXCLUDED.prompt,
            description = EXCLUDED.description,
            updated_at = NOW();
    """)

    # Allow system_admin to assign Supervisor in isolated test DB without relaxing runtime RBAC.
    cursor.execute("""
        INSERT INTO public.archon_role_agents (user_role, agent_key)
        VALUES ('system_admin', 'supervisor')
        ON CONFLICT DO NOTHING;
    """)

def sync_auth_users(cursor: PGCursor) -> None:
    if not HAS_SERVER_DEPS:
        raise RuntimeError("Server dependencies missing for Auth sync")

    logger.info("🔄 Starting Robust Auth Sync...")
    supabase = get_supabase_client()
    auth_service = AuthService(supabase)
    cursor.execute("""
        SELECT id, email, name, role FROM profiles 
        WHERE status = 'active'
          AND id NOT IN (
              'f0f00000-0000-0000-0000-000000000000',
              'a11ce000-0000-0000-0000-000000000000',
              'b0b00000-0000-0000-0000-000000000000',
              'e1682371-0000-0000-0000-000000000000',
              'c0a00000-0000-0000-0000-000000000000',
              'e1bf7a99-44bf-44ce-a460-cb4e31e798f4'
          )
    """)
    profiles = cursor.fetchall()

    default_pw = os.getenv("TWIN_SCOUT_PASSWORD", "").strip()
    if not default_pw:
        raise RuntimeError("TWIN_SCOUT_PASSWORD must be set in environment for Auth sync (hardcoded passwords removed)")

    failures: list[str] = []
    for p_id, email, name, role in profiles:
        auth_uid: str | None = None
        try:
            created_new = False
            try:
                created = auth_service.create_user_by_admin(email=email, password=default_pw, name=name, role=role)
                created_new = True
                logger.info(f"✅ Created Auth User: {email}")
                if not isinstance(created, dict) or not str(created.get("id") or "").strip():
                    raise RuntimeError(f"create_user_by_admin returned invalid profile dict for {email}")
                auth_uid = str(created["id"]).strip()
            except Exception as e:
                if created_new:
                    raise
                if any(k in str(e).lower() for k in ("already registered", "already been registered", "already exists")):
                    logger.info(f"🔄 User {email} already exists, syncing ID and password...")
                else:
                    raise

            if not created_new:
                auth_uid = _find_auth_id(supabase, email)
            if not auth_uid:
                raise RuntimeError(f"Auth ID not found after sync for {email}")

            supabase.auth.admin.update_user_by_id(auth_uid, {"password": default_pw})
            logger.info(f"🔑 Synced password for user: {email}")

            if str(p_id) != str(auth_uid):
                logger.info(f"🛠 Fixing ID mismatch for {email} (DB: {p_id} -> Auth: {auth_uid})")
                _fix_id_mismatch(cursor, str(p_id), str(auth_uid), email, name)
        except Exception as err:
            logger.error(f"❌ Failed to sync auth for {email}: {type(err).__name__}: {err}", exc_info=True)
            failures.append(f"{email}: {type(err).__name__}")

    if failures:
        raise RuntimeError(f"Auth sync failed for {len(failures)} user(s): {', '.join(failures)}")
    logger.info("✅ Auth Sync Complete.")

def _find_auth_id(supabase, email: str) -> str | None:
    target = email.strip().casefold()
    matches: list[str] = []
    page = 1
    while True:
        res = supabase.auth.admin.list_users(page=page, per_page=50)
        users = res if isinstance(res, list) else getattr(res, "users", None)
        if users is None:
            raise RuntimeError(f"Unexpected GoTrue list_users response type: {type(res).__name__}")
        if not users:
            break
        for u in users:
            u_email = str(getattr(u, "email", "") or "").strip().casefold()
            if u_email == target:
                matches.append(str(u.id))
        if len(users) < 50:
            break
        page += 1
    if len(matches) > 1:
        raise RuntimeError(f"Duplicate Auth users found for {email}: count={len(matches)}")
    return matches[0] if matches else None

def _fix_id_mismatch(cursor: PGCursor, old_id: str, new_id: str, email: str, name: str) -> None:
    """Safely re-key profiles.id while preserving archon_tasks.assignee_id FK integrity (no FK disable)."""
    cursor.execute("SELECT id FROM profiles WHERE id = %s FOR UPDATE", (new_id,))
    if cursor.fetchone() is not None:
        raise RuntimeError(f"Profile ID conflict for {email}: target id {new_id} already exists")

    cursor.execute("SELECT id FROM archon_tasks WHERE assignee_id = %s FOR UPDATE", (old_id,))
    task_ids = [row[0] for row in cursor.fetchall()]

    if task_ids:
        cursor.execute("UPDATE archon_tasks SET assignee_id = NULL WHERE id = ANY(%s)", (task_ids,))

    cursor.execute("UPDATE profiles SET id = %s WHERE id = %s AND email = %s", (new_id, old_id, email))
    if cursor.rowcount != 1:
        raise RuntimeError(f"Expected to update 1 profile for {email} (old_id={old_id}), got {cursor.rowcount}")

    if task_ids:
        cursor.execute("UPDATE archon_tasks SET assignee_id = %s WHERE id = ANY(%s)", (new_id, task_ids))
        if cursor.rowcount != len(task_ids):
            raise RuntimeError(f"Expected to restore {len(task_ids)} tasks for {email}, got {cursor.rowcount}")

    logger.info(f"✅ Aligned physical ID for {email} ({len(task_ids)} task(s) preserved)")

def print_dev_token() -> None:
    """Access token stdout output removed to avoid leaking secrets in logs."""
    return

def main():
    if "--clean" in sys.argv:
        logger.warning("⚠️  CLEAN MODE: Resetting database...")
        version = get_latest_migration_version()
        reset_file = f"migration/{version}/RESET_DB.sql"
        if not os.path.exists(reset_file):
             # Fallback to foundation if RESET_DB is merged into 01_foundation.sql
             reset_file = f"migration/{version}/01_foundation.sql"
        
        with db_transaction() as cursor:
            with open(reset_file) as f:
                cursor.execute(f.read())
        logger.info("✅ Database reset.")

    migrate_only = "--migrate-only" in sys.argv

    # 1. Run Migrations & Seeds in one transaction
    with db_transaction() as cursor:
        run_migrations(cursor, exclude={'RESET_DB.sql', 'backup_database.sql', 'complete_setup.sql'})
        
        if not migrate_only:
            seed_data(cursor)
    
    # 2. Sync Auth Users (External API calls) in a separate step/transaction
    # Note: sync_auth_users manages its own API calls, but we need a cursor for fixing IDs.
    # We start a NEW transaction here to ensure previous locks are released.
    if not migrate_only:
        with db_transaction() as cursor:
            sync_auth_users(cursor)

    print_dev_token()
    logger.info("✅ Database initialized successfully.")

if __name__ == "__main__":
    main()