"""Validation helpers for user-supplied media URLs."""
import ipaddress
import socket
from urllib.parse import urlsplit


def validate_media_source(source):
    """Accept public HTTP(S) URLs only; reject local paths and local hosts.

    This is a conservative input check, not a complete network sandbox. The
    media host should still run with restricted filesystem/network privileges.
    """
    if not isinstance(source, str):
        raise ValueError("media source must be a URL")
    source = source.strip()
    if not source or len(source) > 2048:
        raise ValueError("media URL must contain 1 to 2048 characters")
    try:
        parsed = urlsplit(source)
        hostname = parsed.hostname
        # Accessing .port also validates malformed port numbers.
        _ = parsed.port
    except ValueError:
        raise ValueError("media URL is malformed")
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("only HTTP and HTTPS media URLs are allowed")
    if not hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("media URL must have a public host and no embedded credentials")
    # Normalize IDNs before checking host suffixes. Unicode full-stop
    # variants (\u3002, \uff0e, \uff61) are mapped to ASCII dots by IDNA;
    # without this, localhost-lookalike names can bypass suffix checks.
    try:
        host = hostname.encode("idna").decode("ascii").rstrip(".").lower()
    except UnicodeError:
        raise ValueError("media URL host is malformed")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("local network hosts are not allowed")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None

    # Some URL/network stacks accept legacy IPv4 spellings that ipaddress
    # intentionally rejects (single-integer, shortened, octal or hex forms).
    # inet_aton parses those forms to their actual 32-bit address so they
    # cannot disguise loopback/private destinations as ordinary DNS names.
    if address is None:
        try:
            address = ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError, UnicodeError):
            address = None

    if address is not None and not address.is_global:
        raise ValueError("private or reserved IP addresses are not allowed")
    return source
