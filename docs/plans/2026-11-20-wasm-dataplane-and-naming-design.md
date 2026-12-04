# WASM Dataplane & Naming Design

Status: DRAFT · Date: 2026-11-20 · Base: `release/v1.2.X` · Owner: tobogganing

## 1. Decisions (user-confirmed 2026-11-20)

| # | Decision |
|---|---|
| D1 | WASM modules are dataplane only. `hub-api` stays plain Python (no WASM) |
| D2 | Rust host embeds wasmtime. No separate executor image |
| D3 | Guest <-> host tool calls are WIT imports only (in-process); no localhost mirror this phase (`hub-mcp` uses hub-api REST, D12). Intra-pod localhost gRPC/JSON-RPC stays PERMITTED if a future in-pod consumer needs it. gRPC-only rule covers inter-node/inter-pod traffic only |
| D4 | Names: `hub-api`, `hub-webui`, `hub-mcp`, `svc-{gateway,router,firewall,dns,perf,...}` |
| D5 | No Go unless Rust genuinely cannot do the job |
| D6 | `node-agent` merged into `penguind` as a module (decided 2026-11-20). See section 6 |
| D7 | WASM hosts are `svc-gateway` and `svc-firewall` ONLY; modules embedded in those Rust host binaries. No separate image or executor. `svc-router`, `svc-dns`, `svc-perf` are plain Rust hosts this phase (may adopt `svc-wasm-host` later) |
| D8 | `svc-wasm-host` crate lives in THIS repo (tobogganing Rust workspace), shared by `svc-gateway` and `svc-firewall`. May move to penguin-libs later (decided 2026-11-20) |
| D9 | Module signing keys/certs issued by org cfssl (Cloudflare PKI) CA (user-confirmed 2026-11-23). Modules signed with code-signing leaf cert, ECDSA P-256 (org ECC standard; ASSUMED, user to confirm). Default policy: host verifies signature + chain to the configured CA bundle, checks codeSigning EKU and validity window before link (policy is configurable, D10). Differs from Waddles pinned raw Ed25519 pubkeys (`signing.rs:89`); keep its domain-separated, length-prefixed payload |
| D10 | Signing verification policy is configuration, not code (user, 2026-11-23): see table below. Default = cfssl PKI is PRIMARY (user, 2026-11-23); every knob is overridable for other PKIs / air-gapped sites. NO unsigned/disabled mode in production; a dev-only mode needs an explicit flag, is loudly logged, never default (fail loud) |
| D11 | Air-gap readiness (user, 2026-11-23; longer-term goal; sites keep GitLab/GHE, PyPI cache, apt cache): OCI registry host configurable, may be an internal mirror (GitLab/GHE container registry or equivalent); digest-pinned refs resolve by digest on any mirror; no runtime fetches from the public internet; builds use internal mirrors (PyPI cache, apt cache, Cargo mirror or vendored crates per O8); WIT deps vendored in-repo |
| D12 | `hub-mcp`, `hub-cli`, `hub-webui` are thin presentation-layer wrappers over hub-api REST (user, 2026-11-30): SAME features/options, full API coverage from both admin and user perspectives. Dataplane-only APIs (e.g. gRPC hub-api <-> `svc-*`) NOT exposed. OpenAPI (`openapi/v{major}.yaml`) = single source of truth; CLI commands and MCP tools generated from or checked against it. Each wrapper calls hub-api with the CALLER's own OIDC token (no privileged service account in `hub-mcp`; scopes + tenant isolation enforced once, in hub-api). `hub-cli` = Rust (org rule: CLI tools always Rust). `hub-mcp` = ALWAYS Python 3.13, tools generated/validated against OpenAPI (O9) |

D10 configurable knobs:

| Knob | Values | Default |
|---|---|---|
| Trust-anchor (CA) bundle | File path | Org cfssl (Cloudflare PKI) root CA bundle, supplied as the default chart/config value (public CA cert only, no key material); overridable per site (air-gap, other PKI) |
| Accepted algorithms | List | ECDSA P-256 |
| Verification mode | `cert-chain` (chain + EKU + validity) or `pinned-key` (sites without a CA) | `cert-chain` |
| Revocation mode | Per O7 (CRL file, validity-window-only, etc.) | Fail-closed when data unavailable |

## 2. Current state vs target

| Area | Current (facts) | Target |
|---|---|---|
| Module model | `hub_api` modules are in-process Python (`hub_api/app.py:116-128`) | `hub-api` stays Python; dataplane policy logic runs as WASM guests in Rust hosts |
| WASM | No WASM, wasmtime, or `runtimeClassName` anywhere | `svc-wasm-host` crate + signed guest modules |
| Proto | `proto/` holds only `ManagerService` (control plane); no tool-call API | Add dataplane tool-call API (WIT host imports; no localhost mirror, D3) |
| Router | `services/hub-router` = Go, ~5.8k LOC; wgctrl, but shells out to `wg`/`ip`/`iptables` | Split into `svc-router`, `svc-gateway`, `svc-firewall` in Rust (section 6, confirmed) |
| Testserver | `engines/testserver` = Go, ~3.5k LOC | `svc-perf` in Rust |
| Shared Go | `shared/go_libs` unused | Delete |
| DNS | `netsvcs-dns` = Python; hickory already in Rust workspace | `svc-dns` in Rust |
| Privilege | hub-router runs root with `SYS_MODULE` | Least-privilege caps; no root unless proven |
| Images | `:latest` tags; 3 divergent manifest sets (helm, kustomize, `k8s/manifests`) + legacy sasewaddle deploy trees | Pinned digests; one manifest source |
| Names | `hub_api`, `portal`, `node-agent-*`, `netsvcs-*`, `testserver` | Section 6 map |

Caveat: local checkout was at PR #140 and may predate Go->Rust migration PRs #155-158. Re-verify all rows after `git fetch` (phase 2).

## 3. Architecture

Pod = one Rust host binary + signed guest `.wasm` modules.

```
 hub-api (Py/Quart, REST+gRPC)        hub-mcp/cli/webui -> hub-api REST (D12)
        | gRPC (inter-pod, dataplane only)
        v
 +--------------------- pod -------------------------------+
 |  svc-gateway | svc-firewall host (Rust)                  |
 |   +-- dataplane (net I/O, forwarding)                    |
 |   +-- svc-wasm-host (wasmtime, component model)          |
 |   |     guests: see host map below                       |
 |   |     WIT world = host imports (in-process tool calls) |
 |   +-- exec tools: net.probe (ping/traceroute/scan)       |
 +----------------------------------------------------------+
```

WASM host pods: `svc-gateway`, `svc-firewall` only (D7). Other `svc-*` hosts (`svc-router`, `svc-dns`, `svc-perf`) have no WASM host this phase.

`svc-router` gets no WASM: nothing there needs sandboxing (relay/proxy/listeners are fixed trusted code, routes are data, auth is JWT verify only). Revisit if routing policy or protocol parsing becomes tenant-extensible; `svc-wasm-host` is reusable, so that stays open.

Rules:
- Tool calls defined once in WIT (in-process host imports).
- Guest <-> host tool calls are WIT imports only. No localhost mirror this phase: `hub-mcp` uses hub-api REST (D12). Intra-pod localhost gRPC/JSON-RPC remains permitted (D3) if a future in-pod consumer needs it.
- Modules that exec binaries (ping, traceroute, scanners) cannot be WASM. Host exposes them as tools (e.g. `net.probe`); guests call the tool.
- Guest sandbox: no ambient network, no filesystem except read-only inputs and `/scratch`.

Candidate guest modules:

| Module | Host | Purpose |
|---|---|---|
| `transport-admission` | `svc-gateway` | WireGuard/OpenZiti admission and session policy |
| `swg-fetch` / classifier | `svc-gateway` | SWG fetch + content classification (if SWG in scope) |
| `ioc-filter` | `svc-firewall` | IOC / threat-intel filtering |
| `fw-policy` | `svc-firewall` | Firewall policy engine |
| (none) | `svc-perf` | Perf probe logic stays native this phase; I/O via host tools |

## 4. Reuse from Waddles `release/v3.0.X` (`core/bundle_executor`)

| Reuse | Source |
|---|---|
| Engine config: component-model, fuel, epoch interruption, memory limiter, pooling allocator | `engine_config.rs:34-53` |
| Deny-all WASI sockets; read-only `/scratch` | `host/mod.rs:286-301` |
| One WIT world per capability set; per-manifest linker | `engine.rs`, `manifest.rs:104` |
| Domain-separated, length-prefixed signed payloads (Waddles: Ed25519 pinned pubkeys, replaced by configurable cert-chain/pinned-key policy per D9/D10); signed precompiled `.cwasm` | `signing.rs:89`, `precompile.rs:57` |
| Isolation tests: `linker_isolation`, `metrics_emission`, `dependency_policy` | Waddles test suite |
| Starting limits: 2s call timeout, 64MB memory, 500M fuel | Waddles defaults |
| `wasmtime = "=49.0.7"` with `wasmtime-wasi` p2 | Waddles `Cargo.toml` |

Skip:
- Separate executor StatefulSet
- mTLS host-API hop
- KEDA slot ownership
- S3 module pull
- External git-rev wire crate

Elder v4.0.X has no WASM design. Reuse only its `svc-*` / `elder-int-*` naming and NetworkPolicy + Tetragon hardening.

## 5. Packaging

| Item | Decision |
|---|---|
| Shared crate | `svc-wasm-host`, home = this repo (tobogganing Rust workspace) per D8; may move to penguin-libs later |
| Hosts | `svc-gateway`, `svc-firewall` only (D7); no separate image |
| Module distribution | OCI artifacts, pinned by digest; DECIDED (O6): hosts pull the OCI artifact at startup, digest-pinned; nothing baked into the host image. Registry host is configurable, may be an internal mirror (D11) |
| Verification | Signature verified per configured policy (D10) before link/instantiate; default = cert-chain to configured CA bundle + codeSigning EKU + validity window (D9) |
| Precompiled | Signed `.cwasm` alongside `.wasm`; reject unsigned |
| Failure | Verify failure = refuse load + fail loud (no fallback) |
| Parity gate | CI script + make target: every admin/user OpenAPI operation must be exposed in `hub-cli`, `hub-mcp`, `hub-webui` (D12); webui via route-to-operation map or e2e. Zero operations examined = FAIL |

Air-gap notes (mention only, no new design): license server (`license.penguintech.io`) and PostHog feature flags must run from offline cached values per org rule (last-known cached value, never crash; never-seen flags default OFF). See D11.

## 6. Naming map

| Current | Target | Notes |
|---|---|---|
| `hub_api` | `hub-api` | Python package stays `hub_api` |
| `portal` | `hub-webui` | |
| (new) | `hub-mcp` | MCP presentation layer over hub-api REST (D12) |
| (new) | `hub-cli` | Rust CLI over hub-api REST (D12) |
| `hub-router` | Split, see table below | Not a 1:1 rename. CONFIRMED 2026-11-23 (O4) |
| `hub-client` | `svc-gateway` | |
| `bridge-router` | `svc-gateway` egress mode, or own `svc-*` | Decide in phase 3 |
| Envoy inspection | `svc-firewall` | |
| `netsvcs-dns` | `svc-dns` | Port to Rust (phase 5) |
| `testserver` / `hub-perf` | `svc-perf` | Rust (phase 4) |
| `node-agent-*` | Merged into `penguind` as a module (decided 2026-11-20) | Port `core`, `transport`, `connectivity`, `netsvcs-edge` crates into `penguind` (penguin repo). Consolidation per `client.md` |
| `netsvcs-*` (other) | `svc-*` | Per table; confirm per crate in phase 3 |

`hub-router` split (CONFIRMED 2026-11-23, O4):

| Capability in `hub-router` | Target | Status |
|---|---|---|
| c2c/node relay, TCP/UDP proxy, dynamic port listeners | `svc-router` | CONFIRMED |
| WireGuard and/or OpenZiti front door | `svc-gateway` = VPN/zero-trust front door, pluggable transports (WireGuard and/or OpenZiti, selectable per deployment, either or both). OpenZiti SDK embedded in the Rust host, no sidecar (O5). Ziti control-plane stays in `hub-api` (`hub_api/modules/ziti`); gateway hosts data-plane side only | CONFIRMED |
| Firewall rules + Suricata GRE mirror | `svc-firewall` | CONFIRMED |
| OIDC/SAML login | `hub-api` (services only verify JWT) | CONFIRMED |

## 7. Go removal

Policy (decided 2026-11-23): Go code is DELETED once its replacement lands. Any Go area NOT being replaced needs a documented exception reason. No new Go (D5). No technical exception found; none of the surveyed Go needs Go. O3 (re-survey after `git fetch`) may change the inventory.

| Item | Replacement | Delete when | Exception reason |
|---|---|---|---|
| `services/hub-router` | `svc-router` (relay, proxy, listeners), `svc-gateway` (WireGuard and/or OpenZiti data-plane, embedded SDK), `svc-firewall` (rules, GRE mirror); OIDC/SAML to `hub-api`; shell-outs to `wg`/`ip`/`iptables` replaced by Rust netlink/wg libs | All three reach parity | None |
| `engines/testserver` | `svc-perf` (Rust) | `svc-perf` reaches parity | None |
| `shared/go_libs` | None (unused, no importers) | Now | None |
| `shared/database/*.go`, `shared/licensing/*.go` | Existing Python/Rust licensing paths (to verify); no `go.mod`, no importers | After verifying Python/Rust licensing paths exist. No replacement found: record replacement or exception reason before deletion | None found yet |

## 8. Phases

| Phase | Work | Exit gate |
|---|---|---|
| 1 | Spike `svc-wasm-host` in one host (`svc-gateway` or `svc-firewall`; user to pick): prove fuel, epoch, and memory limits fire; sockets denied | Negative tests pass for each limit and for socket deny. Risk to validate here: OpenZiti SDK choice, version pin, and Rust binding availability for embed in `svc-gateway` (O5) |
| 2 | `git fetch --all`; re-survey section 2 facts | Survey table updated; stale rows corrected |
| 3 | Scripted rename PR set; delete sasewaddle trees; unify manifests to one source with pinned digests | Rename script run; zero `:latest` refs; one manifest source |
| 4 | Go removal: `svc-router`, `svc-gateway`, `svc-firewall` (hub-router split), `svc-perf`; delete `go_libs` | No Go in `services/` or `engines/`; build green |
| 5 | Port `netsvcs-dns` to `svc-dns` (Rust), then policy modules to WASM. Port `node-agent` crates into `penguind` (section 6) | DNS parity tests; module load/unload tests; penguind module builds |

## 9. Open items

| # | Item | Owner / next step |
|---|---|---|
| O1 | **RESOLVED 2026-11-20 (D8)**: `svc-wasm-host` lives in this repo (tobogganing Rust workspace), shared by `svc-gateway` and `svc-firewall`; may move to penguin-libs later | Closed |
| O2 | **RESOLVED 2026-11-23 (D9)**: module signing certs issued by org cfssl (Cloudflare PKI) CA; CI key custody moved to O7 | Closed |
| O3 | Confirm Go state after `git fetch` (phase 2) | Re-survey |
| O4 | **RESOLVED 2026-11-23**: `hub-router` split CONFIRMED (`svc-router` / `svc-gateway` / `svc-firewall` / `hub-api`, section 6) | Closed |
| O5 | **RESOLVED 2026-11-23**: `svc-gateway` EMBEDS the OpenZiti SDK in the Rust host; no sidecar. Risk (not a decision): SDK choice, version pin, and Rust binding availability validated in the phase 1 spike | Closed; risk tracked in phase 1 |
| O6 | **RESOLVED 2026-11-23**: module delivery = OCI pull at startup, digest-pinned, signature + cert-chain verified (cfssl PKI); not baked into host image | Closed |
| O7 | Module signing cert revocation and rotation, air-gap aware: (a) CRL file distributed via internal mirror vs. short-lived certs where validity window alone gates trust (OCSP needs live reach, poor fit offline); (b) behavior when revocation data unavailable: configurable fail-closed (default) vs fail-open (D10); (c) offline CA bundle distribution and rotation; (d) where signing key is held in CI (no key material in repo or images) | User decision |
| O8 | Cargo registry/mirror strategy for air-gapped builds: vendored crates in-repo vs. internal registry (GitLab/GHE package registry). PyPI and apt caches exist; crates not yet named | User decision |
| O9 | **RESOLVED 2026-11-30 (D12)**: `hub-mcp` is ALWAYS Python 3.13, tools generated/validated against OpenAPI | Closed |
