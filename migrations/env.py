import os
from logging.config import fileConfig
from alembic import context
from sqlalchemy import engine_from_config, pool
from app.models import Base

config=context.config
if config.config_file_name: fileConfig(config.config_file_name)
_database_url=os.getenv("DATABASE_URL","").strip()
if not _database_url:
    # Fail closed: migrations never target an implicit or repo-tracked database.
    raise RuntimeError("DATABASE_URL is not set; refusing to run migrations against an implicit database.")
config.set_main_option("sqlalchemy.url",_database_url.replace("%","%%"))
target_metadata=Base.metadata


def _requested_target():
    """The revision given on the command line (`alembic upgrade <target>`); head when not given."""
    cmd_opts=getattr(config,"cmd_opts",None)
    return (getattr(cmd_opts,"revision",None) or "head").strip()

def _command_name():
    """The alembic command being run (`upgrade`, `current`, ...), or "" when not run from the command line."""
    cmd=getattr(getattr(config,"cmd_opts",None),"cmd",None)
    return getattr(cmd[0],"__name__","") if cmd else ""

def _head_revision():
    from alembic.script import ScriptDirectory
    return ScriptDirectory.from_config(config).get_current_head()

def _seed_reference_data(connection):
    """Runs the reference-data seed of 0021 (the same function its upgrade() calls)."""
    import importlib.util
    from pathlib import Path
    path=Path(__file__).resolve().parent/"versions"/"0021_asset_facility_type.py"
    spec=importlib.util.spec_from_file_location("rasd_0021_asset_facility_type",path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.seed_reference_data(connection)

def run_migrations_offline():
    context.configure(url=config.get_main_option("sqlalchemy.url"),target_metadata=target_metadata,literal_binds=True,dialect_opts={"paramstyle":"named"},compare_type=True)
    with context.begin_transaction(): context.run_migrations()

def run_migrations_online():
    connectable=engine_from_config(config.get_section(config.config_ini_section),prefix="sqlalchemy.",poolclass=pool.NullPool)
    with connectable.connect() as connection:
        # 0001_initial intentionally snapshots the then-current ORM metadata. The
        # repository later evolved that snapshot, so its historical chain cannot
        # be replayed against an empty database. Preserve existing databases and
        # use the latest pre-Phase-1 schema as the clean-install baseline.
        from sqlalchemy import inspect, text
        inspector=inspect(connection)
        # Only an explicit `alembic upgrade head` may build a database. Every other command (current, heads,
        # history, show, check, upgrade to a partial target) reads an empty database and writes nothing.
        if not inspector.get_table_names() and _command_name()=="upgrade" and _requested_target()=="head":
            # Clean install to head: build the head schema from the models, add the reference rows and
            # stamp head. Replaying the migrations on an empty database cannot work here: the models
            # already contain what 0014 onward creates, so each of those migrations would fail with
            # DuplicateTable. Upgrades of existing databases never take this branch.
            if connection.dialect.name=="postgresql":
                connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")
            Base.metadata.create_all(bind=connection)
            _seed_reference_data(connection)
            connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
            connection.execute(text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),{"revision":_head_revision()})
            connection.commit()
        # On an empty database, anything other than `upgrade head` stops here: running the migration context would
        # create alembic_version (a write), and no revision exists to report or apply.
        if not inspector.get_table_names() and not (_command_name()=="upgrade" and _requested_target()=="head"):
            return
        context.configure(connection=connection,target_metadata=target_metadata,compare_type=True)
        with context.begin_transaction(): context.run_migrations()
        connection.commit()

run_migrations_offline() if context.is_offline_mode() else run_migrations_online()
