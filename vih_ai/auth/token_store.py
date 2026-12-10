"""Private, atomic storage for the single-user SIWC proof of concept."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class TokenStoreError(RuntimeError):
    """Credential storage could not be used safely."""


_REQUIRED_FIELDS = {
    "schema_version",
    "access_token",
    "refresh_token",
    "id_token",
    "client_id",
    "host_id",
    "subject",
    "scopes",
    "access_expires_at",
    "refresh_earliest_at",
    "refresh_expires_at",
}
_PROFILE_REQUIRED_FIELDS = {"schema_version", "client_id", "host_id", "subject"}
_PROFILE_ALLOWED_FIELDS = _PROFILE_REQUIRED_FIELDS | {"id_token", "plan_usage_enabled", "scopes"}
_MAX_RECORD_BYTES = 64 * 1024


class TokenStore:
    """Store SIWC credentials under a mode-0700 directory and mode-0600 files."""

    def __init__(self, directory: str | os.PathLike[str] | None = None):
        self.directory = Path(directory or Path.home() / ".config" / "vih")
        self.credentials_path = self.directory / "siwc-credentials.json"
        self.profile_path = self.directory / "siwc-profile.json"
        self.host_id_path = self.directory / "siwc-host-id"
        self.lock_path = self.directory / "siwc.lock"

    def ensure_directory(self) -> None:
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self.directory.lstat()
        except OSError as exc:
            raise TokenStoreError("Could not prepare private credential storage") from exc
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise TokenStoreError("Credential storage path is not a real directory")
        if info.st_uid != os.geteuid():
            raise TokenStoreError("Credential storage is not owned by the current user")
        try:
            os.chmod(self.directory, 0o700)
        except OSError as exc:
            raise TokenStoreError("Could not restrict credential directory permissions") from exc

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Serialize credential read/refresh/write across processes on Linux."""
        self.ensure_directory()
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.lock_path, flags, 0o600)
        except OSError as exc:
            raise TokenStoreError("Could not open credential lock safely") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise TokenStoreError("Credential lock is not a safe regular file")
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def get_or_create_host_id(self) -> str:
        with self.locked():
            existing = self._read_private_file(self.host_id_path)
            if existing is not None:
                value = existing.decode("ascii", errors="strict").strip()
                if not value.startswith("urn:uuid:"):
                    raise TokenStoreError("Stored host identifier has an invalid format")
                try:
                    uuid.UUID(value.removeprefix("urn:uuid:"))
                except ValueError as exc:
                    raise TokenStoreError("Stored host identifier has an invalid format") from exc
                return value

            value = f"urn:uuid:{uuid.uuid4()}"
            self._atomic_write(self.host_id_path, (value + "\n").encode("ascii"))
            return value

    def load(self) -> dict[str, Any] | None:
        raw = self._read_private_file(self.credentials_path)
        if raw is None:
            return None
        try:
            record = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TokenStoreError("Stored credentials are malformed") from exc
        self._validate_record(record)
        return record

    def load_profile(self) -> dict[str, Any] | None:
        raw = self._read_private_file(self.profile_path)
        if raw is None:
            return None
        try:
            profile = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TokenStoreError("Stored account profile is malformed") from exc
        self._validate_profile(profile)
        return profile

    def save_profile(self, profile: dict[str, Any]) -> None:
        self._validate_profile(profile)
        payload = (json.dumps(profile, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if len(payload) > _MAX_RECORD_BYTES:
            raise TokenStoreError("Account profile exceeds the size limit")
        self.ensure_directory()
        self._atomic_write(self.profile_path, payload)

    def save(self, record: dict[str, Any]) -> None:
        self._validate_record(record)
        payload = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if len(payload) > _MAX_RECORD_BYTES:
            raise TokenStoreError("Credential record exceeds the size limit")
        self.ensure_directory()
        self._atomic_write(self.credentials_path, payload)

    def clear(self) -> None:
        self.ensure_directory()
        try:
            info = self.credentials_path.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise TokenStoreError("Could not inspect stored credentials") from exc
        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise TokenStoreError("Refusing to remove a non-regular credential path")
        if info.st_uid != os.geteuid():
            raise TokenStoreError("Stored credentials are not owned by the current user")
        try:
            self.credentials_path.unlink()
            self._fsync_directory()
        except OSError as exc:
            raise TokenStoreError("Could not remove local credentials") from exc

    def _read_private_file(self, path: Path) -> bytes | None:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise TokenStoreError("Could not open credential file safely") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise TokenStoreError("Credential file is not a safe regular file")
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise TokenStoreError("Credential file permissions are too broad")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                raw = handle.read(_MAX_RECORD_BYTES + 1)
            if len(raw) > _MAX_RECORD_BYTES:
                raise TokenStoreError("Credential file exceeds the size limit")
            return raw
        finally:
            os.close(fd)

    @staticmethod
    def _validate_profile(profile: Any) -> None:
        if (
            not isinstance(profile, dict)
            or not _PROFILE_REQUIRED_FIELDS.issubset(profile)
            or not set(profile).issubset(_PROFILE_ALLOWED_FIELDS)
            or profile.get("schema_version") != 1
            or not all(isinstance(profile.get(field), str) and profile[field] for field in ("client_id", "host_id", "subject"))
        ):
            raise TokenStoreError("Account profile is invalid or contains unsupported fields")
        if "id_token" in profile and (
            not isinstance(profile["id_token"], str)
            or not profile["id_token"]
            or len(profile["id_token"]) > _MAX_RECORD_BYTES
        ):
            raise TokenStoreError("Account profile ID token is invalid")
        if "plan_usage_enabled" in profile and not isinstance(profile["plan_usage_enabled"], bool):
            raise TokenStoreError("Account profile plan-usage state is invalid")
        if "scopes" in profile and (
            not isinstance(profile["scopes"], list)
            or not all(isinstance(scope, str) for scope in profile["scopes"])
        ):
            raise TokenStoreError("Account profile scopes are invalid")
        if not profile["host_id"].startswith("urn:uuid:"):
            raise TokenStoreError("Account profile host identifier is invalid")
        try:
            uuid.UUID(profile["host_id"].removeprefix("urn:uuid:"))
        except ValueError as exc:
            raise TokenStoreError("Account profile host identifier is invalid") from exc

    @staticmethod
    def _validate_record(record: Any) -> None:
        if not isinstance(record, dict) or not _REQUIRED_FIELDS.issubset(record):
            raise TokenStoreError("Credential record is missing required fields")
        if record.get("schema_version") != 1:
            raise TokenStoreError("Credential record version is unsupported")
        for field in ("access_token", "refresh_token", "id_token", "client_id", "subject", "host_id"):
            if not isinstance(record.get(field), str) or not record[field]:
                raise TokenStoreError("Credential record contains an invalid field")
        if not record["host_id"].startswith("urn:uuid:"):
            raise TokenStoreError("Credential record host identifier is invalid")
        try:
            uuid.UUID(record["host_id"].removeprefix("urn:uuid:"))
        except ValueError as exc:
            raise TokenStoreError("Credential record host identifier is invalid") from exc
        if not isinstance(record.get("scopes"), list) or not all(
            isinstance(scope, str) for scope in record["scopes"]
        ):
            raise TokenStoreError("Credential record scopes are invalid")
        for field in ("access_expires_at", "refresh_earliest_at", "refresh_expires_at"):
            if not isinstance(record.get(field), int) or isinstance(record[field], bool):
                raise TokenStoreError("Credential record timestamps are invalid")

    def _atomic_write(self, destination: Path, payload: bytes) -> None:
        self.ensure_directory()
        fd, temp_name = tempfile.mkstemp(prefix=".siwc-", suffix=".tmp", dir=self.directory)
        temp_path = Path(temp_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, destination)
            self._fsync_directory()
        except OSError as exc:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise TokenStoreError("Could not atomically save credential data") from exc

    def _fsync_directory(self) -> None:
        fd = os.open(self.directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
