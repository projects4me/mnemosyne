"""Operator CLI: `python -m app.cli credentials set|delete <repositoryId>` and `credentials rotate`.

`set` reads the secret from stdin only (never from arguments, which show in shell history and process lists).
Exit codes: 0 done, 1 nothing to delete, 2 an error (configuration, keys, database); messages never contain secrets.
"""

import argparse
import sys
from collections.abc import Sequence
from typing import TextIO

from sqlalchemy.exc import SQLAlchemyError

from app.adapters.database import create_db_engine
from app.config import Settings
from app.factories.credentials import build_secret_box
from app.log_setup import configure_logging
from app.repositories.credential_store import CredentialStore, require_repository_id
from app.security.redaction import SecretRedactor
from app.security.secret import Secret
from app.security.secret_box import CredentialDecryptionError, CredentialKeyError, SecretBox

EXIT_OK = 0
EXIT_NOT_FOUND = 1
EXIT_ERROR = 2


class CliError(Exception):
    """A usage or configuration problem reported to the operator as is."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Mnemosyne operator commands.")
    groups = parser.add_subparsers(dest="group", required=True)
    credentials = groups.add_parser("credentials", help="Repository credentials, encrypted at rest.")
    actions = credentials.add_subparsers(dest="action", required=True)
    set_action = actions.add_parser("set", help="Store the secret read from stdin for a repository.")
    set_action.add_argument("repository_id", help="The Gaia Repository id.")
    delete_action = actions.add_parser("delete", help="Remove a repository's secret.")
    delete_action.add_argument("repository_id", help="The Gaia Repository id.")
    actions.add_parser("rotate", help="Re-encrypt every secret sealed with an older key under the current key.")
    return parser


def read_secret(stdin: TextIO) -> Secret:
    """The secret on stdin, without the trailing line break."""
    try:
        value = stdin.read().rstrip("\r\n")
    except UnicodeDecodeError:
        raise CliError("The secret on stdin is not valid UTF-8") from None
    if not value:
        raise CliError("No secret on stdin: pipe it in, e.g. `... credentials set <repositoryId> < secret.txt`")
    return Secret(value)


def check_repository_id(repository_id: str) -> None:
    """Rejects an id the store would refuse, before anything is read or opened."""
    try:
        require_repository_id(repository_id)
    except ValueError as error:
        raise CliError(str(error)) from None


def main(argv: Sequence[str] | None = None, stdin: TextIO | None = None, settings: Settings | None = None) -> int:
    """Runs one command; returns the exit code."""
    args = build_parser().parse_args(argv)
    settings = settings or Settings()
    redactor = SecretRedactor()
    configure_logging(settings.log_level, redactor)
    try:
        if args.action in ("set", "delete"):
            check_repository_id(args.repository_id)
        box = build_secret_box(settings)
        secret = read_secret(stdin or sys.stdin) if args.action == "set" else None
        if secret is not None:
            redactor.remember(secret)
        if not settings.database_url:
            raise CliError("Set DATABASE_URL (or MNEMOSYNE_DATABASE_URL)")
        code, message = _run(args, secret, box, redactor, settings.database_url)
    except (CliError, CredentialKeyError, CredentialDecryptionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    except SQLAlchemyError as error:
        # The driver's message may quote statement parameters or the URL; the class name is enough to act on.
        print(f"error: database error ({type(error).__name__})", file=sys.stderr)
        return EXIT_ERROR
    # Reported only after the transaction committed, so a failed commit never prints a success first.
    print(message, file=sys.stdout if code == EXIT_OK else sys.stderr)
    return code


def _run(
    args: argparse.Namespace, secret: Secret | None, box: SecretBox, redactor: SecretRedactor, database_url: str
) -> tuple[int, str]:
    """Runs the command in one transaction; returns the exit code and the message to print once it committed."""
    engine = create_db_engine(database_url)
    try:
        with engine.begin() as connection:
            store = CredentialStore(connection, box, redactor)
            if secret is not None:
                store.set(args.repository_id, secret)
                return EXIT_OK, f"Stored the credential for repository {args.repository_id}"
            if args.action == "delete":
                if store.delete(args.repository_id):
                    return EXIT_OK, f"Deleted the credential for repository {args.repository_id}"
                return EXIT_NOT_FOUND, f"No credential stored for repository {args.repository_id}"
            count = store.rotate()
            return EXIT_OK, f"Re-encrypted {count} credential(s) with key id {box.current_key_id}"
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
