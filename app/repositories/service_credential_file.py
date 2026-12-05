"""Mnemosyne's Gaia service credential in a file under MNEMOSYNE_DATA_DIR, the secret sealed with the credential keys.

The file is JSON: the client id and serviceclient id in clear, the secret sealed with AES-256-GCM (SecretBox, the
same keys as the repository credentials, D-004) bound to the client id. It is written to a new temp file (mode 600
from mkstemp; no effect on Windows), synced and renamed over the old one, so a crash never leaves half a file.
"""

import base64
import binascii
import json
import logging
import os
import tempfile
from pathlib import Path

from app.domain.service_credential import ServiceCredential
from app.security.secret_box import SealedSecret, SecretBox

FILE_NAME = "gaia-service-client.json"
FORMAT_VERSION = 1
# The SecretBox binds a sealed value to an id; this prefix keeps it apart from any repository id.
ASSOCIATED_PREFIX = "gaia-service-client:"

logger = logging.getLogger(__name__)


class CredentialFileError(Exception):
    """The stored credential cannot be read: not JSON, missing fields, or a secret that does not open.

    Messages name the file and the problem only, never the secret.
    """


class FileServiceCredentialStore:
    """Loads and saves the one service credential file."""

    def __init__(self, path: Path, box: SecretBox) -> None:
        self._path = path
        self._box = box

    @property
    def path(self) -> Path:
        return self._path

    def __repr__(self) -> str:
        return f"FileServiceCredentialStore(path={str(self._path)!r})"

    def load(self) -> ServiceCredential | None:
        """The stored credential, or None when there is no file yet.

        A secret sealed with an older key is sealed again with the current one and saved, so retiring the old key
        after `credentials rotate` keeps the file readable. A failed re-seal is logged and the credential still
        returned: it opened, so the service can use it, and the next start tries the re-seal again.
        """
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise CredentialFileError(f"{self._path} cannot be read: {type(e).__name__}") from None
        credential, key_id = self._parse(raw)
        if key_id != self._box.current_key_id:
            try:
                self.save(credential)
            except OSError as e:
                logger.error("Sealing the Gaia service credential with the current key failed (%s)", type(e).__name__)
        return credential

    def save(self, credential: ServiceCredential) -> None:
        sealed = self._box.seal(_associated(credential.client_id), credential.client_secret)
        document = {
            "version": FORMAT_VERSION,
            "clientId": credential.client_id,
            "serviceClientId": credential.service_client_id,
            "secret": {
                "keyId": sealed.key_id,
                "nonce": base64.b64encode(sealed.nonce).decode("ascii"),
                "ciphertext": base64.b64encode(sealed.ciphertext).decode("ascii"),
            },
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(dir=self._path.parent, prefix=f".{FILE_NAME}.", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(document, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self._path)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise

    def _parse(self, raw: str) -> tuple[ServiceCredential, str]:
        try:
            document = json.loads(raw)
            client_id = document["clientId"]
            service_client_id = document.get("serviceClientId")
            secret = document["secret"]
            sealed = SealedSecret(
                key_id=str(secret["keyId"]),
                nonce=base64.b64decode(secret["nonce"], validate=True),
                ciphertext=base64.b64decode(secret["ciphertext"], validate=True),
            )
        except (ValueError, KeyError, TypeError, AttributeError, binascii.Error):
            raise CredentialFileError(f"{self._path} is not a readable service credential file") from None
        if not isinstance(client_id, str) or not client_id:
            raise CredentialFileError(f"{self._path} holds no client id")
        if service_client_id is not None and not isinstance(service_client_id, str):
            raise CredentialFileError(f"{self._path} holds an invalid serviceClientId")
        secret_value = self._box.open(_associated(client_id), sealed)
        return ServiceCredential(client_id, secret_value, service_client_id or None), sealed.key_id


def _associated(client_id: str) -> str:
    return ASSOCIATED_PREFIX + client_id
