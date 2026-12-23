"""The ``metarelay`` command: try MetaRelay from a terminal.

::

    metarelay ls    file:///data/metadata "Fiber study"
    metarelay mkdir file:///data/metadata "Fiber study/Cohort A"
    metarelay write file:///data/metadata "Fiber study/Cohort A" implant-M1.json
    metarelay read  file:///data/metadata "Fiber study/Cohort A" implant-M1
    metarelay schema export schemas/

Paths are ``/``-separated container names; leave the path out for the root.
Records are validated against registered schemas, so pass ``--import`` with
the module that registers them (until MetaRelay ships its own schemas).

``schema export DIR`` writes the JSON Schema of every registered schema
version, MetaRelay's own and any ``--import`` registers, to ``DIR``.

``--receipts FILE`` keeps receipts in a JSON file between runs, so updating a
record you wrote earlier is not reported as a conflict. A local folder's
receipts still match after the folder is moved or renamed.

If someone edited the record's table in the notebook, ``write`` stops and
lists what changed. ``--accept-edits`` copies those edits into the record,
writes it, and updates the JSON file, so the destination and the file keep them.

A destination with a browser login (LabArchives) prints a login link. After
you log in, paste the address your browser was sent back to. It isn't shown
as you paste, and no login is saved: each command logs in again. The API key
pair comes from the environment (``METARELAY_LABARCHIVES_AKID`` and
``METARELAY_LABARCHIVES_AKPASS``).
"""

from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import sys
import uuid
import warnings
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from metarelay.core.auth import AuthFlow
from metarelay.core.backend import auth_flow, begin_login, complete_login, connect
from metarelay.core.conflict import WriteMode, accept_edits
from metarelay.core.errors import (
    AuthenticationError,
    ConfigurationError,
    ConflictError,
    DuplicateNameWarning,
    MetaRelayError,
    NotFoundError,
    ValidationError,
)
from metarelay.core.path import LogicalPath
from metarelay.core.preview import apply_edits
from metarelay.core.receipt import Receipt, SyncIndex
from metarelay.core.record import Record
from metarelay.core.session import Session
from metarelay.schemas import export_json_schemas

__all__ = ["main"]

_CALLBACK_URL = "http://localhost:8089/callback"
"""Where LabArchives sends the browser after login. Nothing has to listen there."""
_NO_TERMINAL = "Logging in needs a terminal to paste into. Run the command in a terminal."


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="metarelay",
        description="Write and read metadata records at a destination URI.",
    )
    parser.add_argument(
        "--import",
        dest="imports",
        action="append",
        default=[],
        metavar="MODULE",
        help="import a Python module first (one that registers schemas); repeatable",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    ls = commands.add_parser("ls", help="list the containers and records in a container")
    _add_location(ls, path_required=False)

    mkdir = commands.add_parser("mkdir", help="create a container (and its parents)")
    _add_location(mkdir, path_required=True)
    _add_holds_records(mkdir)

    write = commands.add_parser("write", help="write a record from a JSON file")
    _add_location(write, path_required=True)
    write.add_argument("file", help="the record as JSON, or - for standard input")
    write.add_argument(
        "--mode",
        choices=[mode.value for mode in WriteMode],
        default=WriteMode.UPSERT.value,
        help="create: fail if it exists; upsert (default): update unless it changed "
        "remotely; force: overwrite",
    )
    write.add_argument(
        "--create-path",
        action="store_true",
        help="create the container first if it doesn't exist (otherwise a missing "
        "container is an error, so a typo doesn't create a folder)",
    )
    _add_holds_records(write)
    _add_receipts(write)
    write.add_argument(
        "--accept-edits",
        action="store_true",
        help="if someone edited the record's preview (its notebook entry or .md file), "
        "copy their edits "
        "into the record, write it, and update FILE with them (upsert only)",
    )

    read = commands.add_parser("read", help="print a record as JSON")
    _add_location(read, path_required=True)
    read.add_argument("record_id", help="the record's ID")
    _add_receipts(read)

    schema = commands.add_parser("schema", help="work with registered schemas")
    schema_commands = schema.add_subparsers(dest="schema_command", required=True, metavar="COMMAND")
    export = schema_commands.add_parser(
        "export", help="write the JSON Schema of every registered schema version"
    )
    export.add_argument(
        "directory", type=Path, help="folder to write <schema_id>.v<N>.schema.json files to"
    )
    return parser


def _add_location(parser: argparse.ArgumentParser, *, path_required: bool) -> None:
    parser.add_argument("uri", help="destination URI, for example file:///data/metadata")
    parser.add_argument(
        "path",
        nargs=None if path_required else "?",
        default="",
        help="container path, for example 'Fiber study/Cohort A'"
        + ("" if path_required else " (default: the root)"),
    )


def _add_holds_records(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--holds-records",
        action="store_true",
        help="if the container is created, make it one that holds records and never "
        "other containers (a page, on backends that have pages; local folders are "
        "unaffected)",
    )


def _add_receipts(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--receipts", type=Path, metavar="FILE", help="read and save receipts in this JSON file"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line. Returns the exit status."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "write" and args.holds_records and not args.create_path:
        parser.error("--holds-records only applies with --create-path")
    if args.command == "write" and args.accept_edits and args.mode != WriteMode.UPSERT.value:
        parser.error("--accept-edits only applies with --mode upsert")
    try:
        _check_receipts_file(getattr(args, "receipts", None))
        for module in args.imports:
            _import(module)
        if args.command == "schema":
            return _export_schemas(args.directory)
        session = _open(args.uri)
        try:
            return _run(args, session)
        finally:
            session.close()
    except ConflictError as error:
        print(f"metarelay: conflict: {error}", file=sys.stderr)
        if args.command == "write" and args.mode != WriteMode.FORCE.value:
            diff = error.preview_diff
            if args.receipts is None and args.mode == WriteMode.UPSERT.value and diff is None:
                print("If you wrote it earlier, pass the same --receipts file.", file=sys.stderr)
            if getattr(args, "can_accept", False):
                print("To keep the edits, re-run with --accept-edits.", file=sys.stderr)
            print("To overwrite it anyway, re-run with --mode force.", file=sys.stderr)
        return 3
    except MetaRelayError as error:
        print(f"metarelay: {error}", file=sys.stderr)
        return 1


def _open(uri: str) -> Session:
    if auth_flow(uri) is AuthFlow.REDIRECT:
        return _browser_login(uri)
    return connect(uri)


def _browser_login(uri: str) -> Session:
    """Log in through the browser, then have the person paste where it went."""
    # Before the link is printed, so a cron or CI log doesn't get a signed link.
    if not _has_terminal():
        raise ConfigurationError(_NO_TERMINAL)
    challenge = begin_login(uri, _CALLBACK_URL)
    print("Open this link and log in:\n", file=sys.stderr)
    print(f"  {challenge.auth_url}\n", file=sys.stderr)
    print("Your browser then goes to an address that won't load. That's expected.", file=sys.stderr)
    try:
        with warnings.catch_warnings():
            # getpass warns, then reads with echo, when there is no terminal.
            warnings.simplefilter("error", getpass.GetPassWarning)
            address = getpass.getpass("Paste that address here (it won't be shown): ")
    except getpass.GetPassWarning:
        raise ConfigurationError(_NO_TERMINAL) from None
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        raise AuthenticationError("Login canceled.") from None
    # The address holds the auth code: never put it in a message.
    params = dict(parse_qsl(urlsplit(address.strip()).query))
    return complete_login(challenge, params)


def _has_terminal() -> bool:
    """Whether there is a terminal for getpass to read from, as getpass looks for one."""
    if os.name == "nt":
        return sys.stdin.isatty()
    try:
        os.close(os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY))
    except OSError:
        return False
    return True


def _run(args: argparse.Namespace, session: Session) -> int:
    path = LogicalPath.parse(args.path)

    if args.command == "ls":
        # Shown every time, as a short message, not as a Python warning with a file and line.
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DuplicateNameWarning)
            containers = session.list_containers(path)
        for warning in caught:
            if issubclass(warning.category, DuplicateNameWarning):
                print(f"metarelay: warning: {warning.message}", file=sys.stderr)
            else:
                warnings.warn_explicit(
                    warning.message, warning.category, warning.filename, warning.lineno
                )
        for container in containers:
            print(f"{container.name}/")
        for stored in session.list_records(path):
            record = stored.record
            print(f"{record.record_id}\t{record.schema_id} v{record.schema_version}")
        return 0

    if args.command == "mkdir":
        session.ensure_container(path, holds_records=args.holds_records)
        return 0

    receipts = _load_receipts(args.receipts)

    if args.command == "write":
        record = Record.model_validate_json(_read_input(args.file))
        if args.create_path:
            session.ensure_container(path, holds_records=args.holds_records)
        before = _state_at_destination(session, path, record.record_id)
        prior = receipts.get(session, path, record.record_id)
        try:
            receipt = session.write_record(
                path, record, mode=WriteMode(args.mode), prior_receipt=prior
            )
        except ConflictError as error:
            if not args.accept_edits:
                args.can_accept = _can_accept(error, record)
                raise
            receipt, *others = _accept(args, session, path, record, error)
            for other in others:
                receipts.put(other)
        receipts.put(receipt)
        _save_receipts(args.receipts, receipts)
        unchanged = before == (receipt.checksum, receipt.conflict_token, receipt.preview_checksum)
        done = "Already up to date:" if unchanged else "Wrote"
        print(f"{done} {record.record_id} ({receipt.checksum[:12]})", file=sys.stderr)
        return 0

    # read
    stored = session.read_record(path, args.record_id)
    receipts.put(stored.receipt)
    _save_receipts(args.receipts, receipts)
    print(stored.record.model_dump_json(indent=2))
    return 0


def _export_schemas(directory: Path) -> int:
    files = export_json_schemas()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (directory / name).write_text(text, encoding="utf-8")
    except OSError as error:
        raise ValidationError(f"Could not write to {directory}: {error.strerror}.") from None
    print(f"Wrote {len(files)} JSON Schema files to {directory}.", file=sys.stderr)
    return 0


def _accept(
    args: argparse.Namespace,
    session: Session,
    path: LogicalPath,
    record: Record,
    error: ConflictError,
) -> list[Receipt]:
    """Keep the preview edits ``error`` lists, and put them in the input file too.

    Returns the receipts of every record written, ``record``'s first.
    """
    diff = error.preview_diff
    if diff is None:
        raise error  # not an edit to the preview: nothing to accept
    written = accept_edits(session, path, record, diff)
    for edit in diff.edits:
        print(f"Accepted from the preview: {edit.record_id}: {edit.describe()}", file=sys.stderr)
    edited = written[record.record_id].record.model_dump_json(indent=2) + "\n"
    # The file must hold the edits too: written again unchanged, it would
    # undo them without a conflict, since the receipt matches.
    if args.file == "-":
        print(edited, end="")
    else:
        Path(args.file).write_text(edited)
        print(f"Updated {args.file} with the edits.", file=sys.stderr)
    for record_id in list(written)[1:]:  # other records in the same eLabFTW entry
        print(f"Also wrote {record_id} with its edits.", file=sys.stderr)
    return [stored.receipt for stored in written.values()]


def _can_accept(error: ConflictError, record: Record) -> bool:
    """Whether --accept-edits would work for ``record``'s own edits."""
    diff = error.preview_diff
    if diff is None or not diff.complete:
        return False
    try:
        apply_edits(record, [edit for edit in diff.edits if edit.record_id == record.record_id])
    except ValidationError:
        return False
    return True


def _state_at_destination(
    session: Session, path: LogicalPath, record_id: str
) -> tuple[str, str, str | None] | None:
    """What's there now (record, file and preview fingerprints), or ``None``."""
    try:
        receipt = session.read_record(path, record_id).receipt
    except (NotFoundError, ValidationError):
        return None
    return receipt.checksum, receipt.conflict_token, receipt.preview_checksum


def _check_receipts_file(file: Path | None) -> None:
    """Fail before writing anything if the receipts can't be saved afterwards."""
    if file is None:
        return
    folder = file.parent
    if not folder.is_dir():
        raise ValidationError(f"Can't save receipts to {file}: the folder {folder} doesn't exist.")
    if not os.access(folder, os.W_OK) or (file.exists() and not os.access(file, os.W_OK)):
        raise ValidationError(f"Can't save receipts to {file}: permission denied.")


def _import_path() -> None:
    """Let --import find modules in the current folder.

    ``python script.py`` puts the script's folder on the path, but an
    installed console script doesn't, so ``--import lab_schemas`` would
    miss ./lab_schemas.py.
    """
    cwd = os.getcwd()
    if cwd not in sys.path and "" not in sys.path:
        sys.path.insert(0, cwd)


def _import(module: str) -> None:
    _import_path()
    try:
        importlib.import_module(module)
    except MetaRelayError:
        raise
    except Exception as error:  # a module can fail to import in any way
        raise ConfigurationError(f"Could not import {module!r}: {error}") from error


def _read_input(name: str) -> bytes:
    if name == "-":
        return sys.stdin.buffer.read()
    try:
        return Path(name).read_bytes()
    except OSError as error:
        raise ValidationError(f"Could not read {name}: {error.strerror}.") from error


def _load_receipts(file: Path | None) -> SyncIndex:
    if file is None or not file.exists():
        return SyncIndex()
    try:
        return SyncIndex.model_validate_json(file.read_bytes())
    except OSError as error:
        raise ValidationError(f"Could not read {file}: {error.strerror}.") from error


def _save_receipts(file: Path | None, receipts: SyncIndex) -> None:
    if file is None:
        return
    # Write a temporary file, then rename it, so a crash can't leave a
    # half-written receipts file that blocks every later run.
    temp = file.with_name(f".{file.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(receipts.model_dump(mode="json"), indent=2) + "\n")
        os.replace(temp, file)
    except OSError as error:
        raise ValidationError(f"Could not save receipts to {file}: {error.strerror}.") from error
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
