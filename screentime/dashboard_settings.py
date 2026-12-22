# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Protected settings and credentials for the LAN parent dashboard."""
from base64 import b64decode, b64encode
from dataclasses import asdict, dataclass
from hashlib import scrypt
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from secrets import compare_digest, token_bytes
import json
import re

PORT = 8443
CONFIG_NAME = "lan-dashboard.json"
LAN_NETWORKS = tuple(IPv4Network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def lan_address(value):
    if not isinstance(value, str):
        raise ValueError("Enter this PC’s private IPv4 address.")
    address = IPv4Address(value)
    if not any(address in network for network in LAN_NETWORKS):
        raise ValueError("Choose this PC’s private IPv4 address on the home network.")
    return str(address)


def password_record(password):
    if not isinstance(password, str) or len(password) < 14 or len(password.encode()) > 256:
        raise ValueError("Choose a password of at least 14 characters and at most 256 bytes.")
    salt = token_bytes(16)
    return b64encode(salt).decode(), b64encode(_derive(password, salt)).decode()


def _derive(password, salt):
    return scrypt(password.encode(), salt=salt, n=32768, r=8, p=2, maxmem=64 << 20, dklen=32)


@dataclass(frozen=True)
class DashboardSettings:
    enabled: bool
    address: str
    salt: str
    verifier: str
    identity: str
    generated_at: int

    @property
    def url(self):
        return f"https://{self.address}:{PORT}"

    def check_password(self, password):
        if not isinstance(password, str) or not password or len(password.encode()) > 256:
            return False
        return compare_digest(_derive(password, b64decode(self.salt)), b64decode(self.verifier))

    def identity_paths(self, folder):
        return tuple(Path(folder) / f"dashboard-{self.identity}-{ending}" for ending in ("trust.pem", "server.pem", "key.pem"))

    def payload(self):
        return asdict(self)


def load_dashboard_settings(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    try:
        settings = DashboardSettings(**data)
        lan_address(settings.address)
        if type(settings.enabled) is not bool or type(settings.generated_at) is not int:
            raise ValueError()
        if not re.fullmatch(r"[0-9a-f]{16}", settings.identity):
            raise ValueError()
        if len(b64decode(settings.salt, validate=True)) != 16 or len(b64decode(settings.verifier, validate=True)) != 32:
            raise ValueError()
    except (TypeError, ValueError) as error:
        raise ValueError("The saved LAN dashboard configuration is invalid.") from error
    return settings
