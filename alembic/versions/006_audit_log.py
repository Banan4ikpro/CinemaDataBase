"""audit log table and triggers (Task 5)

Revision ID: 006_audit
Revises: 005_data_seed
Create Date: 2026-12-10 12:00:00
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "006_audit"
down_revision = "005_data_seed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("table_name", sa.String(100), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("operation", sa.String(10), nullable=False),
        sa.Column("changed_by", sa.String(100), nullable=False),
        sa.Column("changed_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("old_data", JSONB, nullable=True),
        sa.Column("new_data", JSONB, nullable=True),
        sa.CheckConstraint("operation IN ('INSERT', 'UPDATE', 'DELETE')", name="chk_audit_op"),
    )
    op.create_index("idx_audit_table_record", "audit_logs", ["table_name", "record_id"])

    # Запрет прикладным ролям изменять или удалять записи в журнале аудита
    op.execute("""
    REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM role_cinema_cashier, role_cinema_manager;
    GRANT SELECT, INSERT ON audit_logs TO role_cinema_cashier, role_cinema_manager;
    GRANT USAGE, SELECT ON SEQUENCE audit_logs_id_seq TO role_cinema_cashier, role_cinema_manager;
    """)

    # Универсальная триггерная функция аудита
    op.execute("""
    CREATE OR REPLACE FUNCTION trg_fn_audit_changes()
    RETURNS TRIGGER AS $$
    DECLARE
        v_user TEXT;
        v_record_id INT;
    BEGIN
        v_user := COALESCE(NULLIF(current_setting('app.current_user', true), ''), current_user);

        IF TG_OP = 'INSERT' THEN
            v_record_id := NEW.id;
            INSERT INTO audit_logs(table_name, record_id, operation, changed_by, old_data, new_data)
            VALUES (TG_TABLE_NAME, v_record_id, TG_OP, v_user, NULL, to_jsonb(NEW));
            RETURN NEW;
        ELSIF TG_OP = 'UPDATE' THEN
            v_record_id := NEW.id;
            INSERT INTO audit_logs(table_name, record_id, operation, changed_by, old_data, new_data)
            VALUES (TG_TABLE_NAME, v_record_id, TG_OP, v_user, to_jsonb(OLD), to_jsonb(NEW));
            RETURN NEW;
        ELSIF TG_OP = 'DELETE' THEN
            v_record_id := OLD.id;
            INSERT INTO audit_logs(table_name, record_id, operation, changed_by, old_data, new_data)
            VALUES (TG_TABLE_NAME, v_record_id, TG_OP, v_user, to_jsonb(OLD), NULL);
            RETURN OLD;
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;

    CREATE TRIGGER trg_audit_films
    AFTER INSERT OR UPDATE OR DELETE ON films
    FOR EACH ROW EXECUTE FUNCTION trg_fn_audit_changes();

    CREATE TRIGGER trg_audit_seances
    AFTER INSERT OR UPDATE OR DELETE ON seances
    FOR EACH ROW EXECUTE FUNCTION trg_fn_audit_changes();

    CREATE TRIGGER trg_audit_bar_products
    AFTER INSERT OR UPDATE OR DELETE ON bar_products
    FOR EACH ROW EXECUTE FUNCTION trg_fn_audit_changes();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_bar_products ON bar_products;")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_seances ON seances;")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_films ON films;")
    op.execute("DROP FUNCTION IF EXISTS trg_fn_audit_changes();")
    op.drop_index("idx_audit_table_record", table_name="audit_logs")
    op.drop_table("audit_logs")