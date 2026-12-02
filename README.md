# tunnel

Personal network configuration templates, custom rules, and helper scripts.

## Quick Start

```bash
cp config.example.json config.json   # fill server & client settings (supports // comments & config.schema.json)
python config.py --preview           # dry-run output list (see --guide / --list)
python config.py                     # compile into dist/client/ and dist/server/
```

## Docs

- [docs/config.md](docs/config.md)
- [docs/client.md](docs/client.md)
- [docs/server.md](docs/server.md)
- [docs/rules.md](docs/rules.md)
- [docs/scripts.md](docs/scripts.md)

## Credits

### Core & Dashboard

- [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) — Client proxy core powering TUN, FakeIP DNS, and rule-based routing.
- [SagerNet/sing-box](https://github.com/SagerNet/sing-box) — Server-side proxy core for VLESS-Reality, AnyTLS, Hysteria2, and VLESS-WS inbounds.
- [MetaCubeX/metacubexd](https://github.com/MetaCubeX/metacubexd) — Web dashboard UI for managing Mihomo.

### Rules & Configuration References

- [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat) — Binary `.mrs` (client) and `.srs` (server relay) GeoSite and GeoIP rule-sets.
- [qichiyuhub/rule](https://github.com/qichiyuhub/rule) — `fakeipfilter-cn` and `fakeipfilter-!cn` domain lists for FakeIP bypass.
- [TG-Twilight/AWAvenue-Ads-Rule](https://github.com/TG-Twilight/AWAvenue-Ads-Rule) — Lightweight `.mrs` ad-blocking rule set used by the optional AdBlock overlay.
- [powerfullz/override-rules](https://github.com/powerfullz/override-rules) — Mihomo override reference inspiring native Tailscale outbound templates, Steam/Google Play CN direct fixes, sniffer tweaks, and DNS HTTP/3 preference.

### VPS Benchmarking & Diagnostic Scripts

- [MeowVPS](https://meowvps.com/blog/script/) — Reference taxonomy of common VPS benchmarking scripts, external sites, and diagnostic practices organized in `scripts/vps_bench/`.
- [LloydAsp/NodeQuality](https://github.com/LloydAsp/NodeQuality) — All-in-one VPS benchmark launcher integrating the `xykt` test suite:
  - [xykt/HardwareQuality](https://github.com/xykt/HardwareQuality) — CPU (`Sysbench`, Geekbench 5), memory, and `fio` disk I/O benchmark module.
  - [xykt/IPQuality](https://github.com/xykt/IPQuality) — IPv4/IPv6 geolocation, IP type, risk scoring, and basic unlock module.
  - [xykt/NetQuality](https://github.com/xykt/NetQuality) — BGP upstream inspection, China three-carrier TCP large-packet latency, return routes, and global peering module.
- [oneclickvirt/ecs](https://github.com/oneclickvirt/ecs) (`spiritLHLS`) — Comprehensive VPS benchmark (`融合怪`) covering hardware, network, streaming unlock, IP quality, mail port (25), and return routes.
- [masonr/yet-another-bench-script](https://github.com/masonr/yet-another-bench-script) — International VPS benchmark (`YABS`) for virtualization flags, mixed `fio` disk I/O, global `iperf3`, and Geekbench 6.
- [nxtrace/NTrace-core](https://github.com/nxtrace/NTrace-core) — Visual traceroute CLI (`NextTrace`) with ASN and carrier route tagging.
- [ibsgss/TcpQuality](https://github.com/ibsgss/TcpQuality) — Return-path TCP large-packet and single-thread speed check to China Telecom, Unicom, Mobile, and CERNET.
- [lmc999/RegionRestrictionCheck](https://github.com/lmc999/RegionRestrictionCheck) — International and regional streaming media unlock checker (fetched directly from `main/check.sh`).
- [Ookla Speedtest CLI](https://www.speedtest.net/apps/cli) — Official bandwidth test CLI (`speedtest`) for verifying server port speed.
- [iPerf3](https://iperf.fr/) & [ar51an/iperf3-win-builds](https://github.com/ar51an/iperf3-win-builds) — End-to-end TCP/UDP throughput and stability benchmark (with Windows binary distribution reference).

### External Diagnostic Sites & Tuning References

- [BGP.tools](https://bgp.tools/) — ASN routing topology, upstream transit, and IX peering lookup.
- [ITDOG](https://www.itdog.cn/) — China nationwide multi-carrier Ping, port TCPing, and outbound Traceroute diagnostics.
- [Ping.pe](https://ping.pe/) — Global multi-region Ping, TCPing, and MTR reachability diagnostics.
- [IPLARK](https://iplark.com/) — Multi-source IP geolocation raw data and ASN ownership history lookup.
- [IPQualityScore (IPQS)](https://www.ipqualityscore.com/) — IP fraud, proxy, and VPN risk scoring with configurable strictness levels.
- [ipify](https://www.ipify.org/) — Public IPv4/IPv6 echo API (`api.ipify.org`, `api64.ipify.org`) used for on-demand public IP detection.
- [ylx BBR / TCP Script](https://blog.ylx.me/) — Legacy Linux kernel BBR/congestion control management script (`tcp.sh`).
- [OmniTT](https://omnitt.com/) — TCP buffer and congestion parameter tuning reference.
- [03k UE-DDNS](https://blog.03k.org/post/ue-ddns.html) — Dynamic IP DDNS updater script reference (`ddns.03k.org`).

### Reality SNI Discovery Sources

- [Arch Linux Mirror Status](https://archlinux.org/mirrors/status/) — Global active HTTPS mirror directory queried by `scripts/reality_sni/`.
- [Gentoo Mirror List](https://api.gentoo.org/mirrors/distfiles.xml) — Country-tagged academic and open-source HTTPS mirror XML feed.
- [Debian Mirrors Masterlist](https://mirror-master.debian.org/status/Mirrors.masterlist) — Official global university and national research mirror directory.
- [CRAN Mirrors](https://cran.r-project.org/CRAN_mirrors.csv) — Comprehensive R Archive Network directory of university and research mirrors.
- [Team Cymru IP-to-ASN DNS](https://www.team-cymru.com/ip-asn-mapping) — Keyless DNS TXT IP-to-ASN mapping used for CDN detection and locality scoring.
