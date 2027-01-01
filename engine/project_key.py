"""--project-key: the private key of one project, from which new UIDs and numbers of days are derived.

With the same key and patient folder, a later run gives the same UIDs, so later files fit earlier output. The key is never
printed, reported or stored by the engine beyond the file that --create-project-key makes, and no message names that file.
"""
import hashlib
import hmac
import os
import re
import secrets
import stat

HEADER = b'DICOM-Anonymizer-Project-Key-1 '
_FORM = re.compile(HEADER + rb'([0-9a-f]{64})[ \t]*(?:\r?\n)?')
SIZE_LIMIT = 1024


class ProjectKey:
    __slots__ = ('_secret',)

    def __init__(self, secret):
        self._secret = secret

    def __repr__(self):
        return 'ProjectKey(secret)'

    def _digest(self, *parts):
        return hmac.new(self._secret, b'\0'.join(parts), hashlib.sha256).digest()

    def uid(self, patient_folder, source_uid):
        """The new UID of a source UID in one patient folder. This must never change: later batches depend on it."""
        value = bytearray(self._digest(b'uid', patient_folder.encode('ascii'), source_uid.encode('utf-8', 'surrogatepass'))[:16])
        value[6] = value[6] & 0x0F | 0x80           # version 8 and the variant of RFC 9562
        value[8] = value[8] & 0x3F | 0x80
        return f'2.25.{int.from_bytes(value, "big")}'

    def days(self, patient_folder):
        """The number of days by which --keep-intervals moves the folder, 365 to 3650. This must never change either."""
        return 365 + int.from_bytes(self._digest(b'days', patient_folder.encode('ascii'))[:8], 'big') % 3286


def create(path):
    """Write a new key to a file that does not exist yet, readable by its owner only."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600)       # whatever the umask is
            stream.write(HEADER + secrets.token_bytes(32).hex().encode('ascii') + b'\n')
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        os.unlink(path)                             # only the file made here; it holds no whole key
        raise


def read(path):
    """The key of a file of exactly the form create() writes; OSError or ValueError otherwise."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError('not a regular file')
        data = os.read(descriptor, SIZE_LIMIT + 1)
    finally:
        os.close(descriptor)
    match = _FORM.fullmatch(data) if len(data) <= SIZE_LIMIT else None
    if match is None:
        raise ValueError('not a project key')
    return ProjectKey(bytes.fromhex(match[1].decode('ascii')))
