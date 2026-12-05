"""Encrypted local archive interface.

TODO:
- Define local archive format and key handling.
- Encrypt and authenticate archived data.
"""

from pathlib import Path


class Vault:
    """Represent an encrypted local archive.

    TODO:
    - Implement safe local archive storage and retrieval.
    """

    def __init__(self, path: str | Path) -> None:
        """Create an archive interface for a local path.

        TODO:
        - Validate and initialize the archive location.
        """
        raise NotImplementedError

    def store(self, name: str, data: bytes) -> None:
        """Store data in the encrypted archive.

        TODO:
        - Encrypt and persist the supplied data.
        """
        raise NotImplementedError
