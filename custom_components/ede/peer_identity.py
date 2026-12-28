"""Private EDE pairing certificate and identity storage."""

import os
import ssl
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import IPv4Address
from pathlib import Path
from uuid import UUID, uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .core.errors import ContractError
from .peer_store import PeerStore


def _write(path: Path, data: bytes) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)


def open_store(directory: Path) -> PeerStore:
    """Explicit owner provisioning; partial or corrupt state never silently recreated."""
    if not directory.exists():
        directory.mkdir(parents=True, mode=0o700)
        identity = uuid4()
        _write(directory / "identity", str(identity).encode("ascii"))
        return PeerStore.create(directory / "peers.sqlite3", identity=identity)
    if directory.is_symlink() or (os.name != "nt" and directory.stat().st_mode & 0o077):
        raise ContractError("Peer storage must be private")
    identity = UUID((directory / "identity").read_text(encoding="ascii"))
    return PeerStore(directory / "peers.sqlite3", identity=identity)


def certificate_info(pem: str, address: str) -> str:
    """Validate the pinned leaf's lifespan and exact IP SAN independently of TLS."""
    cert = x509.load_pem_x509_certificate(pem.encode("ascii"))
    now = datetime.now(UTC)
    if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
        raise ContractError("Peer certificate is expired or not yet valid")
    try:
        ips = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if IPv4Address(address) not in ips.get_values_for_type(x509.IPAddress):
            raise ContractError("Peer certificate does not name the selected address")
    except x509.ExtensionNotFound:
        raise ContractError("Peer certificate has no address identity") from None
    return sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def server_certificate(directory: Path, address: str) -> tuple[ssl.SSLContext, str, str]:
    """Self-signed per-interface leaf, never exported private key. No silent rotation."""
    cert_path = directory / ("certificate-" + address + ".pem")
    key_path = directory / ("key-" + address + ".pem")
    if not cert_path.exists() and not key_path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EDE LAN peer")])
        now = datetime.now(UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=90))
            .add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(IPv4Address(address))]), critical=False
            )
            .sign(key, hashes.SHA256())
        )
        _write(
            key_path,
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        )
        _write(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    pem = cert_path.read_text(encoding="ascii")
    fingerprint = certificate_info(pem, address)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_path, key_path)
    return context, pem, fingerprint
