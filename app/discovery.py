"""Auto-discovery combining mDNS, Epson ENPC (UDP 3289), SNMP Broadcast, WS-Discovery, and Subnet Scanning."""

from __future__ import annotations

import ipaddress
import random
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import ifaddr
from zeroconf import InterfaceChoice, ServiceBrowser, ServiceListener, Zeroconf

from app.config import config
from app.models import PrinterRecord
from app.printer_service import (
    OID_PRT_MARKER_LIFE_COUNT,
    OID_SYS_DESCR,
    probe_printer,
)
from app.snmp_client import (
    PDU_GET_REQUEST,
    SNMP_V1,
    SnmpError,
    SnmpExceptionValue,
    build_snmp_packet,
    decode_snmp_text,
    encode_null,
    parse_snmp_response,
)

MDNS_SERVICE_TYPES = [
    "_pdl-datastream._tcp.local.",
    "_ipp._tcp.local.",
    "_ipps._tcp.local.",
    "_printer._tcp.local.",
    "_uscan._tcp.local.",
]

# Epson ENPC (EpsonNet Config / EpsonNet Print) UDP port 3289 discovery payloads
ENPC_PORT = 3289
ENPC_DISCOVERY_PACKETS = (
    b"EPSONQ\x03\x00\x00\x10\x00\x00\x00\x00",
    b"EPSONQ\x03\x00\x00\x00\x10\x00\x00\x00\x00\x00",
)

WSD_MULTICAST_ADDR = "239.255.255.250"
WSD_PORT = 3702

PRINTER_DESCR_KEYWORDS = (
    "epson",
    "printer",
    "print server",
    "xerox",
    "brother",
    "canon",
    "hp ",
    "hewlett",
    "ricoh",
    "kyocera",
    "lexmark",
    "konica",
    "sharp",
    "oki",
    "samsung",
    "zebra",
    "toshiba",
    "pantum",
)


def _primary_ipv4() -> str | None:
    """Detect the host's primary outbound LAN IPv4 address without sending packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            ip = s.getsockname()[0]
            addr = ipaddress.IPv4Address(ip)
            if not addr.is_loopback and not addr.is_link_local:
                return str(addr)
    except OSError:
        return None
    return None


def _local_lan_interfaces() -> list[tuple[str, ipaddress.IPv4Network]]:
    """Return non-virtual local IPv4 (ip, network) pairs, with the primary outbound NIC first."""
    primary_ip = _primary_ipv4()
    primary: list[tuple[str, ipaddress.IPv4Network]] = []
    others: list[tuple[str, ipaddress.IPv4Network]] = []
    seen_ips: set[str] = set()

    try:
        adapters = ifaddr.get_adapters()
    except Exception:
        adapters = []

    for adapter in adapters:
        adapter_label = f"{adapter.nice_name} {adapter.name}".lower()
        is_virtual = any(
            token in adapter_label
            for token in ("vethernet", "wsl", "hyper-v", "docker", "loopback", "vmware", "virtualbox", "tailscale")
        )
        for ip_info in adapter.ips:
            if not isinstance(ip_info.ip, str):
                continue
            try:
                addr = ipaddress.IPv4Address(ip_info.ip)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_link_local or addr.is_multicast:
                continue
            ip_str = str(addr)
            if ip_str in seen_ips:
                continue
            seen_ips.add(ip_str)
            net = ipaddress.IPv4Interface(f"{ip_str}/{ip_info.network_prefix}").network
            if primary_ip and ip_str == primary_ip:
                primary.append((ip_str, net))
            elif not is_virtual:
                others.append((ip_str, net))

    if not primary and primary_ip:
        primary.append((primary_ip, ipaddress.IPv4Interface(f"{primary_ip}/24").network))

    return primary + others


def detect_local_subnets() -> list[str]:
    """Return local IPv4 /24 subnets around active LAN interfaces."""
    subnets: list[str] = []
    seen: set[str] = set()
    for ip_str, net in _local_lan_interfaces():
        prefix = max(net.prefixlen, 24)
        cidr = str(ipaddress.IPv4Interface(f"{ip_str}/{prefix}").network)
        if cidr not in seen:
            seen.add(cidr)
            subnets.append(cidr)
    return subnets


def detect_windows_printer_subnets() -> list[str]:
    """Read Windows Standard TCP/IP printer port registry entries to detect remote printer VLAN /24s."""
    try:
        import winreg
    except ImportError:
        return []

    subnets: list[str] = []
    seen: set[str] = set()
    reg_path = r"SYSTEM\CurrentControlSet\Control\Print\Monitors\Standard TCP/IP Port\Ports"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path) as ports_key:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(ports_key, idx)
                except OSError:
                    break
                idx += 1
                host_candidates = [sub_name.removeprefix("IP_").strip()]
                try:
                    with winreg.OpenKey(ports_key, sub_name) as sub_key:
                        for value_name in ("IPAddress", "HostName"):
                            try:
                                val, _ = winreg.QueryValueEx(sub_key, value_name)
                                if isinstance(val, str) and val.strip():
                                    host_candidates.insert(0, val.strip())
                            except OSError:
                                pass
                except OSError:
                    pass

                for candidate in host_candidates:
                    try:
                        addr = ipaddress.IPv4Address(candidate)
                    except ValueError:
                        continue
                    if addr.is_loopback or addr.is_link_local or not addr.is_private:
                        continue
                    cidr = str(ipaddress.IPv4Interface(f"{addr}/24").network)
                    if cidr not in seen:
                        seen.add(cidr)
                        subnets.append(cidr)
                    break
    except OSError:
        return []

    return subnets


# ---------------------------------------------------------------------------
# Protocol 1: mDNS / Bonjour (zeroconf)
# ---------------------------------------------------------------------------


def _collect_mdns_ips(timeout: float) -> dict[str, tuple[str | None, int]]:
    discovered: dict[str, tuple[str | None, int]] = {}
    lock = threading.Lock()

    class PrinterListener(ServiceListener):
        def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            try:
                info = zc.get_service_info(type_, name, timeout=1500)
            except Exception:
                return
            if not info:
                return
            ipv4 = next(
                (addr for addr in info.parsed_addresses() if "." in addr and not addr.startswith("127.")),
                None,
            )
            if not ipv4:
                return
            clean_name = name.split(".")[0].strip() or None
            raw_port = info.port if type_ == "_pdl-datastream._tcp.local." and info.port else 9100
            with lock:
                if ipv4 not in discovered or (discovered[ipv4][0] is None and clean_name):
                    discovered[ipv4] = (clean_name, raw_port)

        def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            self.add_service(zc, type_, name)

        def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            pass

    zc: Zeroconf | None = None
    try:
        zc = Zeroconf(interfaces=InterfaceChoice.All)
    except Exception:
        try:
            zc = Zeroconf()
        except Exception:
            return {}

    try:
        ServiceBrowser(zc, MDNS_SERVICE_TYPES, PrinterListener())
        time.sleep(max(0.2, timeout))
    finally:
        if zc is not None:
            zc.close()

    return discovered


def discover_mdns(
    timeout: float | None = None,
    read_community: str = "public",
    write_community: str = "private",
    low_ink_threshold: int = 20,
) -> list[PrinterRecord]:
    """Listen for printers broadcasting via mDNS/Bonjour on the local LAN."""
    wait_seconds = timeout if timeout is not None else config.mdns_timeout
    discovered_raw = _collect_mdns_ips(wait_seconds)
    if not discovered_raw:
        return []

    def enrich(item: tuple[str, tuple[str | None, int]]) -> PrinterRecord:
        ip, (friendly_name, port) = item
        return probe_printer(
            ip,
            name=friendly_name,
            port=port,
            read_community=read_community,
            write_community=write_community,
            discovery_source="mdns",
            low_ink_threshold=low_ink_threshold,
        )

    with ThreadPoolExecutor(max_workers=min(16, len(discovered_raw))) as executor:
        return list(executor.map(enrich, discovered_raw.items()))


# ---------------------------------------------------------------------------
# Protocol 2: Epson ENPC Native Broadcast Discovery (UDP 3289)
# ---------------------------------------------------------------------------


def discover_epson_enpc_ips(timeout: float = 2.5) -> set[str]:
    """Broadcast Epson ENPC discovery packets (UDP 3289) across the entire local broadcast domain."""
    found: set[str] = set()
    interfaces = _local_lan_interfaces()
    if not interfaces:
        return found

    local_ips = {ip for ip, _ in interfaces}

    def query_interface(local_ip: str, net: ipaddress.IPv4Network) -> set[str]:
        iface_found: set[str] = set()
        targets = {str(net.broadcast_address), "255.255.255.255"}
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((local_ip, 0))
                sock.settimeout(0.25)

                # Send twice (spaced briefly) to guard against UDP drops
                deadline = time.monotonic() + timeout
                next_send = 0.0
                sends_done = 0
                while time.monotonic() < deadline:
                    now = time.monotonic()
                    if sends_done < 2 and now >= next_send:
                        for target in targets:
                            for pkt in ENPC_DISCOVERY_PACKETS:
                                try:
                                    sock.sendto(pkt, (target, ENPC_PORT))
                                except OSError:
                                    pass
                        sends_done += 1
                        next_send = now + 0.6

                    try:
                        data, (sender_ip, _sender_port) = sock.recvfrom(4096)
                        if sender_ip not in local_ips and data.startswith(b"EPSON"):
                            iface_found.add(sender_ip)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
        except OSError:
            pass
        return iface_found

    with ThreadPoolExecutor(max_workers=max(1, len(interfaces))) as ex:
        for res in ex.map(lambda pair: query_interface(pair[0], pair[1]), interfaces):
            found.update(res)

    return found


# ---------------------------------------------------------------------------
# Protocol 3: SNMP Broadcast Discovery (UDP 161 to subnet broadcast)
# ---------------------------------------------------------------------------


def discover_snmp_broadcast_ips(timeout: float = 2.5, community: str = "public") -> set[str]:
    """Send SNMPv1 Printer-MIB & sysDescr GET broadcasts across the entire local broadcast domain."""
    found: set[str] = set()
    interfaces = _local_lan_interfaces()
    if not interfaces:
        return found

    local_ips = {ip for ip, _ in interfaces}
    req_id_printer = random.randint(1, 0x3FFFFFFF)
    req_id_descr = req_id_printer + 1

    # Query 1: Printer-MIB prtMarkerLifeCount (only printers answer with noError + integer)
    pkt_printer = build_snmp_packet(
        PDU_GET_REQUEST, community, req_id_printer, [(OID_PRT_MARKER_LIFE_COUNT, encode_null())], version=SNMP_V1
    )
    # Query 2: sysDescr (catch printers that don't expose prtMarkerLifeCount; filtered by keyword)
    pkt_descr = build_snmp_packet(
        PDU_GET_REQUEST, community, req_id_descr, [(OID_SYS_DESCR, encode_null())], version=SNMP_V1
    )

    def query_interface(local_ip: str, net: ipaddress.IPv4Network) -> set[str]:
        iface_found: set[str] = set()
        targets = {str(net.broadcast_address), "255.255.255.255"}
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((local_ip, 0))
                sock.settimeout(0.25)

                deadline = time.monotonic() + timeout
                next_send = 0.0
                sends_done = 0
                while time.monotonic() < deadline:
                    now = time.monotonic()
                    if sends_done < 2 and now >= next_send:
                        for target in targets:
                            for pkt in (pkt_printer, pkt_descr):
                                try:
                                    sock.sendto(pkt, (target, 161))
                                except OSError:
                                    pass
                        sends_done += 1
                        next_send = now + 0.6

                    try:
                        raw, (sender_ip, _sender_port) = sock.recvfrom(65535)
                        if sender_ip in local_ips:
                            continue
                        req_id, err_status, _err_idx, varbinds = parse_snmp_response(raw)
                        if err_status != 0 or not varbinds:
                            continue
                        val = varbinds[0][1]
                        if isinstance(val, SnmpExceptionValue) or val is None:
                            continue
                        if req_id == req_id_printer:
                            iface_found.add(sender_ip)
                        elif req_id == req_id_descr:
                            text = (decode_snmp_text(val) or "").lower()
                            if any(kw in text for kw in PRINTER_DESCR_KEYWORDS):
                                iface_found.add(sender_ip)
                    except (socket.timeout, SnmpError):
                        continue
                    except OSError:
                        break
        except OSError:
            pass
        return iface_found

    with ThreadPoolExecutor(max_workers=max(1, len(interfaces))) as ex:
        for res in ex.map(lambda pair: query_interface(pair[0], pair[1]), interfaces):
            found.update(res)

    return found


# ---------------------------------------------------------------------------
# Protocol 4: WS-Discovery Multicast (UDP 3702 — Windows / Epson WSD)
# ---------------------------------------------------------------------------


def _build_wsd_probe() -> bytes:
    msg_id = f"urn:uuid:{uuid.uuid4()}"
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:wsa="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:wsd="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:wprt="http://schemas.microsoft.com/windows/2006/08/wdp/print">'
        "<soap:Header>"
        "<wsa:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</wsa:To>"
        "<wsa:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</wsa:Action>"
        f"<wsa:MessageID>{msg_id}</wsa:MessageID>"
        "</soap:Header>"
        "<soap:Body>"
        "<wsd:Probe><wsd:Types>wprt:PrintDeviceType</wsd:Types></wsd:Probe>"
        "</soap:Body>"
        "</soap:Envelope>"
    )
    return xml.encode("utf-8")


def discover_ws_discovery_ips(timeout: float = 2.5) -> set[str]:
    """Send WS-Discovery multicast Probe for network printers (UDP 3702)."""
    found: set[str] = set()
    interfaces = _local_lan_interfaces()
    if not interfaces:
        return found

    local_ips = {ip for ip, _ in interfaces}

    def query_interface(local_ip: str) -> set[str]:
        iface_found: set[str] = set()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
                sock.bind((local_ip, 0))
                sock.settimeout(0.25)

                deadline = time.monotonic() + timeout
                next_send = 0.0
                sends_done = 0
                while time.monotonic() < deadline:
                    now = time.monotonic()
                    if sends_done < 2 and now >= next_send:
                        try:
                            sock.sendto(_build_wsd_probe(), (WSD_MULTICAST_ADDR, WSD_PORT))
                        except OSError:
                            pass
                        sends_done += 1
                        next_send = now + 0.6

                    try:
                        data, (sender_ip, _sender_port) = sock.recvfrom(65535)
                        if sender_ip not in local_ips and b"ProbeMatches" in data:
                            iface_found.add(sender_ip)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
        except OSError:
            pass
        return iface_found

    with ThreadPoolExecutor(max_workers=max(1, len(interfaces))) as ex:
        for res in ex.map(lambda pair: query_interface(pair[0]), interfaces):
            found.update(res)

    return found


# ---------------------------------------------------------------------------
# Protocol 5: Parallel Subnet Scanner (supports comma-separated CIDRs)
# ---------------------------------------------------------------------------


def _scan_port_9100_hosts(hosts: list[str], port: int = 9100) -> list[str]:
    open_ips: list[str] = []

    def check_port(ip_str: str) -> str | None:
        try:
            with socket.create_connection((ip_str, port), timeout=config.scan_timeout):
                return ip_str
        except OSError:
            return None

    workers = min(128, max(16, len(hosts)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for found_ip in executor.map(check_port, hosts):
            if found_ip:
                open_ips.append(found_ip)
    return open_ips


def scan_subnet(
    cidr: str,
    *,
    read_community: str = "public",
    write_community: str = "private",
    low_ink_threshold: int = 20,
    port: int = 9100,
) -> list[PrinterRecord]:
    """Scan one or more comma-separated CIDR ranges (e.g. '10.1.1.0/24, 10.1.50.0/24') for Port 9100."""
    raw_parts = [part.strip() for part in cidr.replace(";", ",").split(",") if part.strip()]
    if not raw_parts:
        raise ValueError("Subnet CIDR cannot be empty. Example: 192.168.1.0/24")

    all_hosts: list[str] = []
    seen_hosts: set[str] = set()
    for part in raw_parts:
        try:
            network = ipaddress.ip_network(part, strict=False)
        except ValueError as exc:
            raise ValueError(f"Invalid CIDR subnet {part!r}. Example: 10.1.1.0/24") from exc

        if not isinstance(network, ipaddress.IPv4Network):
            raise ValueError("Only IPv4 subnets are supported.")

        est_hosts = max(1, network.num_addresses - 2) if network.num_addresses > 2 else network.num_addresses
        if len(all_hosts) + est_hosts > config.max_subnet_hosts:
            raise ValueError(
                f"Target range contains {len(all_hosts) + est_hosts} hosts, exceeding safety limit ({config.max_subnet_hosts}). "
                "Scan smaller ranges (e.g. /24 or comma-separated /24 subnets like '10.1.1.0/24, 10.1.2.0/24')."
            )

        hosts = [str(ip) for ip in network.hosts()] if network.num_addresses > 1 else [str(network.network_address)]
        for h in hosts:
            if h not in seen_hosts:
                seen_hosts.add(h)
                all_hosts.append(h)

    if len(all_hosts) > config.max_subnet_hosts:
        raise ValueError(
            f"Target range contains {len(all_hosts)} hosts, exceeding safety limit ({config.max_subnet_hosts}). "
            "Scan smaller ranges (e.g. /24 or comma-separated /24 subnets like '10.1.1.0/24, 10.1.2.0/24')."
        )

    open_ips = _scan_port_9100_hosts(all_hosts, port=port)
    if not open_ips:
        return []

    def enrich(ip_str: str) -> PrinterRecord:
        return probe_printer(
            ip_str,
            port=port,
            read_community=read_community,
            write_community=write_community,
            discovery_source="subnet",
            low_ink_threshold=low_ink_threshold,
        )

    with ThreadPoolExecutor(max_workers=min(24, len(open_ips))) as executor:
        return list(executor.map(enrich, open_ips))


# ---------------------------------------------------------------------------
# Combined LAN Auto-Discovery (all protocols in parallel)
# ---------------------------------------------------------------------------


def discover_lan(
    *,
    timeout: float | None = None,
    read_community: str = "public",
    write_community: str = "private",
    low_ink_threshold: int = 20,
    fallback_local_subnet: bool = True,
    saved_subnets: list[str] | None = None,
) -> tuple[list[PrinterRecord], str]:
    """Run mDNS + Epson ENPC (3289) + SNMP Broadcast + WS-Discovery in parallel, plus active & saved subnets."""
    mdns_wait = max(timeout if timeout is not None else config.mdns_timeout, 4.0)
    bcast_wait = min(3.0, mdns_wait)

    # Phase 1: Run all 4 zero-config broadcast/multicast protocols simultaneously (~4s total)
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_mdns = pool.submit(_collect_mdns_ips, mdns_wait)
        f_enpc = pool.submit(discover_epson_enpc_ips, bcast_wait)
        f_snmp = pool.submit(discover_snmp_broadcast_ips, bcast_wait, read_community)
        f_wsd = pool.submit(discover_ws_discovery_ips, bcast_wait)

        mdns_map = f_mdns.result()
        enpc_ips = f_enpc.result()
        snmp_ips = f_snmp.result()
        wsd_ips = f_wsd.result()

    # Merge all discovered candidate IPs (preserve friendly mDNS names where available)
    candidates: dict[str, tuple[str | None, int, str]] = {}
    for ip, (friendly_name, port) in mdns_map.items():
        candidates[ip] = (friendly_name, port, "mdns")
    for ip in enpc_ips | snmp_ips | wsd_ips:
        if ip not in candidates:
            candidates[ip] = (None, 9100, "mdns")

    methods_used = ["mDNS", "Epson ENPC", "SNMP Broadcast", "WS-Discovery"]

    # Phase 2: Scan local /24, saved VLAN subnets, plus any other /24 blocks where printers answered
    if fallback_local_subnet or saved_subnets:
        active_24s: list[str] = []
        seen_24s: set[str] = set()

        def add_cidr(raw_cidr: str) -> None:
            try:
                net = ipaddress.ip_network(raw_cidr.strip(), strict=False)
                if not isinstance(net, ipaddress.IPv4Network):
                    return
                if net.num_addresses > config.max_subnet_hosts:
                    return
                norm = str(net)
            except ValueError:
                return
            if norm not in seen_24s:
                seen_24s.add(norm)
                active_24s.append(norm)

        for cidr in saved_subnets or []:
            add_cidr(cidr)
        if fallback_local_subnet:
            for cidr in detect_local_subnets():
                add_cidr(cidr)
            for ip in sorted(candidates.keys()):
                try:
                    add_cidr(str(ipaddress.IPv4Interface(f"{ip}/24").network))
                except ValueError:
                    continue

        scan_cidrs = active_24s[:10]
        if scan_cidrs:
            hosts_to_scan: list[str] = []
            seen_hosts: set[str] = set()
            for cidr in scan_cidrs:
                net = ipaddress.IPv4Network(cidr)
                hosts = [str(h) for h in net.hosts()] if net.num_addresses > 1 else [str(net.network_address)]
                for ip_str in hosts:
                    if ip_str not in candidates and ip_str not in seen_hosts:
                        seen_hosts.add(ip_str)
                        hosts_to_scan.append(ip_str)
            if hosts_to_scan and len(hosts_to_scan) <= config.max_subnet_hosts:
                for ip_str in _scan_port_9100_hosts(hosts_to_scan, port=9100):
                    if ip_str not in candidates:
                        candidates[ip_str] = (None, 9100, "subnet")
                methods_used.append(f"Port 9100 ({', '.join(scan_cidrs)})")

    if not candidates:
        return [], " + ".join(methods_used)

    # Phase 3: Enrich every discovered printer in parallel via TCP 9100 + SNMP telemetry
    def enrich(item: tuple[str, tuple[str | None, int, str]]) -> PrinterRecord:
        ip, (friendly_name, port, source) = item
        return probe_printer(
            ip,
            name=friendly_name,
            port=port,
            read_community=read_community,
            write_community=write_community,
            discovery_source=source,
            low_ink_threshold=low_ink_threshold,
        )

    with ThreadPoolExecutor(max_workers=min(24, len(candidates))) as executor:
        records = list(executor.map(enrich, candidates.items()))

    return records, " + ".join(methods_used)
