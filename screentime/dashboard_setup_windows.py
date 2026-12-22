# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Administrator-only LAN dashboard setup on the monitored Windows PC."""
from dataclasses import replace
from pathlib import Path
import os
import socket
import ssl
import subprocess
import time
from uuid import uuid4

from .dashboard_settings import CONFIG_NAME, PORT, DashboardSettings, lan_address, load_dashboard_settings, password_record
from .dashboard_tls import issue_identity
from .service import STAGE_NAME
from .staging_service_windows import DEPLOYED, _installation_data, known_folder
from .storage import write_json

DASHBOARD_CONFIG = DEPLOYED / "data" / CONFIG_NAME
RULE = "HomeScreenTimeStage-ParentDashboard"


def default_address():
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            try:
                return lan_address(info[4][0])
            except ValueError:
                continue
    except OSError:
        pass
    return ""


def _firewall(address=None):
    system = Path(os.environ["SystemRoot"]) / "System32"
    powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    executable = str(DEPLOYED / "runtime" / "python.exe").replace("'", "''")
    command = (
        "$ErrorActionPreference='Stop'; "
        "try { "
        "$rule = Get-NetFirewallRule -PolicyStore PersistentStore | "
        f"Where-Object {{ $_.Name -eq '{RULE}' }}; "
    )
    if address is None:
        command += "if ($rule) { Remove-NetFirewallRule -InputObject $rule }; "
    else:
        address = lan_address(address)
        command += (
            "$parameters = @{ Direction='Inbound'; Action='Allow'; Enabled='True'; Protocol='TCP'; "
            f"LocalPort={PORT}; LocalAddress='{address}'; RemoteAddress='LocalSubnet'; "
            f"EdgeTraversalPolicy='Block'; Profile='Any'; Program='{executable}'; Service='{STAGE_NAME}' }}; "
            "if ($rule) { Set-NetFirewallRule -InputObject $rule @parameters | Out-Null } "
            f"else {{ New-NetFirewallRule -PolicyStore PersistentStore -Name '{RULE}' "
            "-DisplayName 'Screen Time parent dashboard' @parameters | Out-Null }; "
        )
    command += "} catch { [Console]::Error.WriteLine($_.FullyQualifiedErrorId + ': ' + $_.Exception.Message); exit 1 }"
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
    )
    if result.returncode:
        detail = " ".join((result.stderr or result.stdout).split())[:260]
        error = OSError(f"Windows Firewall could not update the dashboard rule. {detail}")
        error.log_detail = f"PowerShell exit {result.returncode}. {detail}".rstrip()
        raise error


def prepare_dashboard(address, password):
    address = lan_address(address)
    current = load_dashboard_settings(DASHBOARD_CONFIG)
    salt, verifier = password_record(password) if password or current is None else (current.salt, current.verifier)
    # Binding an ephemeral port checks that this IP actually belongs to this PC.
    with socket.socket(socket.AF_INET) as probe:
        probe.bind((address, 0))
    data = _installation_data()
    now = int(time.time())
    if (current and current.address == address and now - current.generated_at < 360 * 86400
            and all(path.is_file() for path in current.identity_paths(data))):
        settings = replace(current, enabled=True, salt=salt, verifier=verifier)
    else:
        settings = DashboardSettings(True, address, salt, verifier, uuid4().hex[:16], now)
        identity = issue_identity(address)
        for path, content in zip(settings.identity_paths(data), (identity.root_pem, identity.server_pem, identity.private_key_pem)):
            with path.open("xb") as stream:
                stream.write(content)
    return settings


def apply_dashboard(settings):
    _firewall(settings.address)
    write_json(DASHBOARD_CONFIG, settings.payload(), retry_replace=True)

def enable_saved_dashboard():
    settings = load_dashboard_settings(DASHBOARD_CONFIG)
    if settings:
        apply_dashboard(replace(settings, enabled=True))
        return settings.url
    return None


def disable_dashboard():
    current = load_dashboard_settings(DASHBOARD_CONFIG)
    if current:
        write_json(DASHBOARD_CONFIG, replace(current, enabled=False).payload(), retry_replace=True)
    _firewall()


def export_dashboard_certificate():
    current = load_dashboard_settings(DASHBOARD_CONFIG)
    if current is None:
        raise ValueError("Enable the LAN dashboard first.")
    root, _, _ = current.identity_paths(DASHBOARD_CONFIG.parent)
    downloads = known_folder("374de290-123f-4565-9164-39c4925e467b")
    destination = downloads / f"Screen Time {current.address}.cer"
    destination.write_bytes(ssl.PEM_cert_to_DER_cert(root.read_text(encoding="ascii")))
    return destination
