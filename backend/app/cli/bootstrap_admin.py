"""One-time interactive CLI to bootstrap the first ProofLoop administrator."""

import argparse
import sys
from getpass import getpass

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.database.session import create_db_engine, create_session_factory
from app.services.auth_service import bootstrap_first_admin


def main(argv: list[str] | None = None) -> int:
    """Prompt interactively for admin details and create the first administrator."""
    parser = argparse.ArgumentParser(
        prog="bootstrap-admin",
        description="Create the first ProofLoop administrator account interactively.",
    )
    parser.parse_args(argv)

    settings = get_settings()
    engine = create_db_engine(settings)
    if engine is None:
        print("Error: DATABASE_URL is not configured.", file=sys.stderr)
        return 1

    session_factory = create_session_factory(engine)
    try:
        email = input("Administrator email: ").strip()
        full_name = input("Administrator full name: ").strip()
        password = getpass("Administrator password (min 10 chars): ")
        confirm = getpass("Confirm administrator password: ")
        if password != confirm:
            print("Error: Passwords do not match.", file=sys.stderr)
            return 1

        with session_factory() as db:
            admin = bootstrap_first_admin(
                db,
                email=email,
                full_name=full_name,
                password=password,
            )
            print(f"Created administrator '{admin.email}' (id={admin.id}).")
            return 0
    except AppError as exc:
        print(f"Error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
