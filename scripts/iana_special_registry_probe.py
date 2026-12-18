"""Compare IANA special-purpose registries with ipaddress and Shoin's SSRF guard.

The probe fetches the official IANA IPv4/IPv6 special-purpose registry CSVs,
records retrieval time and SHA-256 for each artifact, evaluates a representative
address from every registry block with Python's ipaddress module, and measures
whether shoin.ingest._validate_resolved actually rejects that address.

Usage:
    python3 scripts/iana_special_registry_probe.py
    python3 scripts/iana_special_registry_probe.py --json

Exit status is 0 when no confirmed gap is found, 1 when at least one confirmed
gap is found, and 2 when fetching/parsing/measuring fails. A confirmed gap is
exactly the lane-defined shape: the registry says Globally Reachable=False,
ipaddress says the representative is non-global, and Shoin accepts it anyway.
When Shoin accepts a row but any of those three conditions differ, the row is
conditional rather than confirmed and is not sufficient evidence for a code
change. Rows Shoin rejects are covered; registry/ipaddress signal disagreements
on those rows remain visible in the JSON alignment field but are not exposures.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import http.client
import importlib
import ipaddress
import json
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

# Running a script by path puts scripts/ — not the repository root — at
# sys.path[0]. Without this pin the probe can silently measure an installed
# Shoin copy rather than the worktree it lives in, which defeats the ledger
# diff. Insert the root before importing the package.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if TYPE_CHECKING:
    import shoin.ingest as ingest
else:
    ingest = importlib.import_module("shoin.ingest")

IPV4_CSV_URL = (
    "https://www.iana.org/assignments/iana-ipv4-special-registry/"
    "iana-ipv4-special-registry-1.csv"
)
IPV6_CSV_URL = (
    "https://www.iana.org/assignments/iana-ipv6-special-registry/"
    "iana-ipv6-special-registry-1.csv"
)
EXPECTED_FIELDS = [
    "Address Block",
    "Name",
    "RFC",
    "Allocation Date",
    "Termination Date",
    "Source",
    "Destination",
    "Forwardable",
    "Globally Reachable",
    "Reserved-by-Protocol",
]
# IANA's front end currently truncates chunked responses for Python's default
# urllib user agent in some network environments. The probe is not scraping or
# bypassing access controls; it only needs the same public CSV a browser gets.
USER_AGENT = "Mozilla/5.0 (compatible; shoin-ledger-diff-probe/1.0)"
SENTINEL_BLOCK = "100:0:0:1::/64"

Network = ipaddress.IPv4Network | ipaddress.IPv6Network
Address = ipaddress.IPv4Address | ipaddress.IPv6Address


class ProbeError(Exception):
    """Operational failure that prevents a complete ledger comparison."""


@dataclass(frozen=True)
class RegistryArtifact:
    family: str
    url: str
    retrieved_at: str
    sha256: str
    bytes: int
    registry_rows: int
    fetch_method: str


@dataclass(frozen=True)
class RegistryEntry:
    family: str
    registry_row: int
    address_block: str
    name: str
    rfc: str
    allocation_date: str
    termination_date: str
    source: str
    destination: str
    forwardable: str
    globally_reachable_raw: str
    globally_reachable: str
    reserved_by_protocol: str
    network: Network
    sentinel: bool


@dataclass(frozen=True)
class ProbeResult:
    family: str
    registry_row: int
    address_block: str
    name: str
    globally_reachable_raw: str
    globally_reachable: str
    representative: str
    representative_note: str
    ip_is_global: bool
    ip_is_private: bool
    ip_is_reserved: bool
    ip_is_loopback: bool
    ip_is_link_local: bool
    ip_is_multicast: bool
    ip_is_unspecified: bool
    shoin_result: str
    shoin_detail: str
    classification: str
    ledger_python_alignment: str
    sentinel: bool


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def fetch_csv(url: str) -> tuple[bytes, str]:
    """Fetch a registry CSV, working around flaky chunked-response delivery.

    The environment this probe was built in terminates Python urllib's chunked
    reads early at random (often before byte zero) while curl reliably receives
    the same public object. urllib remains the primary path; curl is a fallback
    subprocess with a fixed argument vector, never a shell command.
    """
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
            "Connection": "close",
        },
    )
    urllib_errors: list[str] = []
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data: bytes = response.read()
            if data:
                return data, "urllib"
            urllib_errors.append(f"attempt {attempt + 1}: empty body")
        except (OSError, urllib.error.URLError, http.client.HTTPException) as exc:
            urllib_errors.append(f"attempt {attempt + 1}: {exc}")
        time.sleep(0.25 * (attempt + 1))

    curl_errors: list[str] = []
    if shutil.which("curl"):
        for attempt in range(2):
            try:
                completed = subprocess.run(
                    ["curl", "-fsSL", "--max-time", "30", "-A", USER_AGENT, url],
                    check=False,
                    capture_output=True,
                    timeout=35,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                curl_errors.append(f"attempt {attempt + 1}: {type(exc).__name__}: {exc}")
                continue
            if completed.returncode == 0 and completed.stdout:
                return completed.stdout, "curl-fallback"
            detail = completed.stderr.decode("utf-8", errors="replace").strip()
            curl_errors.append(f"attempt {attempt + 1}: rc={completed.returncode} {detail}")
    else:
        curl_errors.append("curl not installed")
    raise ProbeError(
        f"failed to fetch {url}: urllib ({'; '.join(urllib_errors)}); "
        f"curl fallback ({'; '.join(curl_errors)})"
    )


def normalize_registry_value(raw: str) -> str:
    token = raw.strip().split(maxsplit=1)[0] if raw.strip() else ""
    if token == "True":
        return "true"
    if token == "False":
        return "false"
    if token == "N/A":
        return "n/a"
    return "blank"


def parse_registry(
    family: str, url: str, data: bytes, fetch_method: str
) -> tuple[RegistryArtifact, list[RegistryEntry]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ProbeError(f"{family} registry is not valid UTF-8: {exc}") from exc
    reader = csv.DictReader(StringIO(text))
    if reader.fieldnames != EXPECTED_FIELDS:
        raise ProbeError(
            f"{family} registry header changed: expected {EXPECTED_FIELDS!r}, "
            f"got {reader.fieldnames!r}"
        )
    rows: list[dict[str, str]] = []
    for csv_line, raw_row in enumerate(reader, start=2):
        if None in raw_row:
            raise ProbeError(f"{family} registry CSV line {csv_line} has extra columns")
        missing = [field for field in EXPECTED_FIELDS if raw_row.get(field) is None]
        if missing:
            raise ProbeError(
                f"{family} registry CSV line {csv_line} is missing columns: {missing!r}"
            )
        rows.append({str(key): str(value) for key, value in raw_row.items()})

    entries: list[RegistryEntry] = []
    for row_number, row in enumerate(rows, start=1):
        blocks = row["Address Block"].split(",")
        for raw_block in blocks:
            parts = raw_block.strip().split()
            if not parts:
                raise ProbeError(f"{family} registry row {row_number} has an empty address block")
            try:
                network = ipaddress.ip_network(parts[0])
            except ValueError as exc:
                raise ProbeError(
                    f"{family} registry row {row_number} has invalid address block "
                    f"{raw_block.strip()!r}: {exc}"
                ) from exc
            expected_version = 4 if family == "ipv4" else 6
            if network.version != expected_version:
                raise ProbeError(
                    f"{family} registry row {row_number} block {network} has the wrong IP version"
                )
            entries.append(
                RegistryEntry(
                    family=family,
                    registry_row=row_number,
                    address_block=str(network),
                    name=row["Name"],
                    rfc=row["RFC"],
                    allocation_date=row["Allocation Date"],
                    termination_date=row["Termination Date"],
                    source=row["Source"],
                    destination=row["Destination"],
                    forwardable=row["Forwardable"],
                    globally_reachable_raw=row["Globally Reachable"],
                    globally_reachable=normalize_registry_value(row["Globally Reachable"]),
                    reserved_by_protocol=row["Reserved-by-Protocol"],
                    network=network,
                    sentinel=str(network) == SENTINEL_BLOCK,
                )
            )
    artifact = RegistryArtifact(
        family=family,
        url=url,
        retrieved_at=utc_now(),
        sha256=hashlib.sha256(data).hexdigest(),
        bytes=len(data),
        registry_rows=len(rows),
        fetch_method=fetch_method,
    )
    return artifact, entries


def strict_subnet_of(child: Network, parent: Network) -> bool:
    if child == parent or child.version != parent.version:
        return False
    if isinstance(child, ipaddress.IPv4Network) and isinstance(parent, ipaddress.IPv4Network):
        return child.subnet_of(parent)
    if isinstance(child, ipaddress.IPv6Network) and isinstance(parent, ipaddress.IPv6Network):
        return child.subnet_of(parent)
    return False


def first_representative(network: Network, networks: list[Network]) -> tuple[Address, str]:
    """Pick an address in network, preferably outside narrower registry rows.

    Broad registry rows (for example 192.0.0.0/24 and 2001::/23) contain more
    specific rows whose booleans can differ. A representative hidden inside one
    of those children measures the child rather than the broad row, so scan CIDR
    boundaries arithmetically instead of materializing potentially huge ranges.
    """
    children = sorted(
        (
            other
            for other in networks
            if strict_subnet_of(other, network)
        ),
        key=lambda item: (int(item.network_address), int(item.broadcast_address)),
    )
    candidate = int(network.network_address)
    if network.num_addresses > 1:
        candidate += 1
    end = int(network.broadcast_address)
    for child in children:
        child_start = int(child.network_address)
        child_end = int(child.broadcast_address)
        if child_end < candidate:
            continue
        if child_start > candidate:
            break
        candidate = max(candidate, child_end + 1)
        if candidate > end:
            break
    if candidate <= end:
        if network.version == 4:
            return ipaddress.IPv4Address(candidate), "outside-narrower-rows"
        return ipaddress.IPv6Address(candidate), "outside-narrower-rows"
    return network.network_address, "fallback-network-address-row-covered-by-narrower-rows"


def measure_shoin(address: Address) -> tuple[str, str]:
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    sockaddr: tuple[Any, ...]
    if address.version == 6:
        sockaddr = (str(address), 0, 0, 0)
    else:
        sockaddr = (str(address), 0)

    def fake_getaddrinfo(host: str, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        del host, args, kwargs
        return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]

    # ingest.py holds the same stdlib module object; patching socket here is
    # therefore exactly the same temporary interception its unit tests use.
    with patch.object(socket, "getaddrinfo", fake_getaddrinfo):
        try:
            returned = ingest._validate_resolved("iana-probe.invalid")
        except ingest.IngestError as exc:
            if exc.code == "INGEST_URL_BLOCKED":
                return "blocked", exc.code
            return "error", exc.code
        except Exception as exc:  # defensive: a measurement error is probe output, not a gap
            return "error", f"{type(exc).__name__}: {exc}"
    if returned == str(address):
        return "pass", returned
    return "error", f"unexpected returned address {returned!r}"


def ledger_python_alignment(globally_reachable: str, is_global: bool) -> str:
    if globally_reachable == "true":
        return "aligned-global" if is_global else "registry-global-python-non-global"
    if globally_reachable == "false":
        return "aligned-non-global" if not is_global else "registry-non-global-python-global"
    return f"registry-{globally_reachable}-python-{'global' if is_global else 'non-global'}"


def classify(globally_reachable: str, is_global: bool, shoin_result: str) -> str:
    if shoin_result != "pass":
        return "probe-error" if shoin_result == "error" else "covered"
    if globally_reachable == "false" and not is_global:
        return "confirmed-gap"
    return "conditional-pass"


def probe_entries(entries: list[RegistryEntry]) -> list[ProbeResult]:
    networks = [entry.network for entry in entries]
    results: list[ProbeResult] = []
    for entry in entries:
        representative, representative_note = first_representative(entry.network, networks)
        shoin_result, shoin_detail = measure_shoin(representative)
        results.append(
            ProbeResult(
                family=entry.family,
                registry_row=entry.registry_row,
                address_block=entry.address_block,
                name=entry.name,
                globally_reachable_raw=entry.globally_reachable_raw,
                globally_reachable=entry.globally_reachable,
                representative=str(representative),
                representative_note=representative_note,
                ip_is_global=representative.is_global,
                ip_is_private=representative.is_private,
                ip_is_reserved=representative.is_reserved,
                ip_is_loopback=representative.is_loopback,
                ip_is_link_local=representative.is_link_local,
                ip_is_multicast=representative.is_multicast,
                ip_is_unspecified=representative.is_unspecified,
                shoin_result=shoin_result,
                shoin_detail=shoin_detail,
                classification=classify(
                    entry.globally_reachable, representative.is_global, shoin_result
                ),
                ledger_python_alignment=ledger_python_alignment(
                    entry.globally_reachable, representative.is_global
                ),
                sentinel=entry.sentinel,
            )
        )
    return results


def ensure_sentinel(entries: list[RegistryEntry]) -> list[RegistryEntry]:
    if any(entry.sentinel for entry in entries):
        return entries
    network = ipaddress.ip_network(SENTINEL_BLOCK)
    sentinel = RegistryEntry(
        family="sentinel",
        registry_row=0,
        address_block=SENTINEL_BLOCK,
        name="Python-version drift sentinel (absent from fetched registries)",
        rfc="RFC 9780",
        allocation_date="",
        termination_date="",
        source="",
        destination="",
        forwardable="",
        globally_reachable_raw="",
        globally_reachable="blank",
        reserved_by_protocol="",
        network=network,
        sentinel=True,
    )
    return [*entries, sentinel]


def summarize(results: list[ProbeResult]) -> dict[str, int]:
    # Keep zero-valued keys explicit: automation consuming JSON must not have to
    # distinguish "no confirmed gaps" from "this probe version never emitted
    # that counter".
    summary = {"covered": 0, "conditional-pass": 0, "confirmed-gap": 0, "probe-error": 0}
    for result in results:
        summary[result.classification] += 1
    return summary


def build_payload(
    artifacts: list[RegistryArtifact], results: list[ProbeResult]
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "generated_at": utc_now(),
        "python_version": sys.version.split()[0],
        "shoin_ingest_path": str(Path(ingest.__file__).resolve()),
        "sentinel_block": SENTINEL_BLOCK,
        "artifacts": [asdict(artifact) for artifact in artifacts],
        "summary": summarize(results),
        "results": [asdict(result) for result in results],
    }


def render_text(payload: dict[str, Any]) -> str:
    results = payload["results"]
    lines = [
        "IANA special-registry ledger-diff probe",
        f"generated_at: {payload['generated_at']}",
        f"python_version: {payload['python_version']}",
        f"shoin_ingest: {payload['shoin_ingest_path']}",
    ]
    lines.extend(
        "artifact: {family} rows={registry_rows} bytes={bytes} "
        "sha256={sha256} retrieved_at={retrieved_at} fetch={fetch_method}".format(**artifact)
        for artifact in payload["artifacts"]
    )
    lines.append("")
    lines.append(
        f"{'fam':4} {'row':>3} {'block':24} {'representative':38} "
        f"{'IANA-GR':9} {'pyG':3} {'pyP':3} {'pyR':3} {'shoin':7} classification"
    )
    lines.extend(
        f"{row['family']:4} {row['registry_row']:>3} {row['address_block']:24} "
        f"{row['representative']:38} {row['globally_reachable']:9} "
        f"{'T' if row['ip_is_global'] else 'F':3} "
        f"{'T' if row['ip_is_private'] else 'F':3} "
        f"{'T' if row['ip_is_reserved'] else 'F':3} "
        f"{row['shoin_result']:7} {row['classification']}"
        for row in results
    )
    lines.append("")
    lines.append("summary: " + json.dumps(payload["summary"], sort_keys=True))
    for classification, label in (
        ("confirmed-gap", "confirmed gaps"),
        ("conditional-pass", "conditional passes"),
        ("probe-error", "probe errors"),
    ):
        selected = [row for row in results if row["classification"] == classification]
        if selected:
            lines.append(f"{label}:")
            lines.extend(
                f"  {row['address_block']} ({row['name']}), representative "
                f"{row['representative']}, detail {row['shoin_detail']}"
                for row in selected
            )
        else:
            lines.append(f"{label}: none")
    sentinel_rows = [row for row in results if row["sentinel"]]
    if sentinel_rows:
        row = sentinel_rows[0]
        lines.append(
            "sentinel: {address_block} representative={representative} "
            "is_global={ip_is_global} is_reserved={ip_is_reserved} "
            "shoin={shoin_result} classification={classification}".format(**row)
        )
    else:
        lines.append("sentinel: MISSING (probe error)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit the complete result as JSON")
    args = parser.parse_args(argv)

    try:
        artifacts: list[RegistryArtifact] = []
        entries: list[RegistryEntry] = []
        for family, url in (("ipv4", IPV4_CSV_URL), ("ipv6", IPV6_CSV_URL)):
            data, fetch_method = fetch_csv(url)
            artifact, parsed = parse_registry(family, url, data, fetch_method)
            artifacts.append(artifact)
            entries.extend(parsed)
        entries = ensure_sentinel(entries)
        results = probe_entries(entries)
    except ProbeError as exc:
        print(f"probe failed: {exc}", file=sys.stderr)
        return 2

    payload = build_payload(artifacts, results)
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(render_text(payload))

    summary = payload["summary"]
    if summary.get("probe-error", 0):
        return 2
    return 1 if summary.get("confirmed-gap", 0) else 0


if __name__ == "__main__":
    sys.exit(main())
