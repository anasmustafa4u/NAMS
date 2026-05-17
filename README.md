# Network Automation & Monitoring System (NAMS)

> **Stage 1 — SSH Connectivity Engine** | Python · Netmiko · Cisco IOS

A production-quality network automation project demonstrating core skills for Cisco networking roles: secure SSH connectivity, structured output parsing, modular Python architecture, and industry-standard logging.

---

## Project Structure

```
NAMS/
├── main.py                  # Entry point — orchestrates the workflow
├── requirements.txt         # Pinned dependencies
├── .env.example             # Credential template (safe to commit)
├── .env                     # YOUR credentials (git-ignored, never commit)
├── .gitignore
│
├── config/
│   ├── __init__.py
│   └── settings.py          # Central config loader from environment variables
│
├── core/
│   ├── __init__.py
│   ├── connector.py         # SSH session manager (Netmiko wrapper)
│   ├── formatter.py         # Rich-based output formatting & parser
│   └── logger.py            # Loguru logging setup (console + file)
│
├── tests/
│   ├── __init__.py
│   ├── test_connector.py    # Unit tests for SSH connector (with mocks)
│   └── test_formatter.py    # Unit tests for interface output parser
│
└── logs/
    └── nams.log             # Auto-created rotating log file
```

---

## Quick Start

### 1. Create Virtual Environment

```bash
python3 -m venv venv
source venv/bin/activate      # macOS/Linux
# venv\Scripts\activate       # Windows
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure Credentials

```bash
cp .env.example .env
# Edit .env with your device's IP, username, and passwords
```

### 4. Run

```bash
python main.py
```

---

## Testing Without a Real Device

### Option A — Cisco Packet Tracer (Recommended for Beginners)

1. **Download** Packet Tracer from [Cisco NetAcad](https://www.netacad.com/) (free account required)
2. **Build a simple topology**: PC → Router (2811 or 1841)
3. **Configure the router** via CLI:

```
Router> enable
Router# configure terminal
Router(config)# hostname R1
R1(config)# interface GigabitEthernet0/0
R1(config-if)# ip address 192.168.1.1 255.255.255.0
R1(config-if)# no shutdown
R1(config-if)# exit
R1(config)# username cisco privilege 15 password cisco
R1(config)# crypto key generate rsa modulus 1024
R1(config)# ip ssh version 2
R1(config)# line vty 0 4
R1(config-line)# login local
R1(config-line)# transport input ssh
R1(config-line)# exit
R1(config)# end
R1# write memory
```

4. **Configure the PC** with IP `192.168.1.2 /24`, gateway `192.168.1.1`
5. **Update `.env`**: `DEVICE_HOST=192.168.1.1`, `DEVICE_USERNAME=cisco`, `DEVICE_PASSWORD=cisco`
6. **Run** `python main.py` from a terminal on the same network

### Option B — GNS3 (Advanced, Closer to Production)

GNS3 runs real IOS images and connects to your host machine's network stack:
1. Install [GNS3](https://www.gns3.com/)
2. Import a Cisco IOS image (c7200 or CSR1000v recommended)
3. Create a topology with a Cloud node linked to your host NIC
4. Apply the same IOS configuration as above
5. The device will be reachable at its configured IP from your machine

---

## Expected Output

```
╭──────────────────────────────────────────────────────╮
│    NAMS    Network Automation & Monitoring System    │
│  Stage 1 — SSH Connectivity Engine                  │
╰──────────────────────────────────────────────────────╯

────────────────── Loading Device Profile ───────────────────
  Target device:  192.168.1.1
  Device type  :  cisco_ios
  SSH port     :  22
  Username     :  cisco

──────────────── Establishing SSH Connection ────────────────
  ✓ CONNECTED  →  192.168.1.1  (connected in 3.21s)

──────────── Executing: show ip interface brief ─────────────
  Sending command to device...
  Response received in 1.05s | 312 characters

────────────────────── Interface Summary ────────────────────
╭──────────────────────────────────────────────────────────╮
│           Interface Status — 192.168.1.1                 │
├────────────────────────┬──────────────┬─────┬────────┬──────────────────────┬──────────╮
│ Interface              │ IP Address   │ OK? │ Method │ Status               │ Protocol │
├────────────────────────┼──────────────┼─────┼────────┼──────────────────────┼──────────┤
│ GigabitEthernet0/0     │ 192.168.1.1  │ YES │ NVRAM  │ up                   │ up       │
│ GigabitEthernet0/1     │ unassigned   │ YES │ unset  │ administratively down│ down     │
│ Loopback0              │ 1.1.1.1      │ YES │ NVRAM  │ up                   │ up       │
╰────────────────────────┴──────────────┴─────┴────────┴──────────────────────┴──────────╯
  Total interfaces: 3 | Up: 2 | Down: 1

  ✓ Stage 1 complete — session with 192.168.1.1 finished in 4.31s
```

---

## Running Tests

```bash
pytest tests/ -v
```

Expected: all tests pass without a physical device (using mocks).

---

## Networking Concepts

| Concept | Explanation |
|---|---|
| **SSH (Port 22)** | Encrypted remote management protocol replacing Telnet |
| **VTY Lines** | Virtual terminal lines on Cisco devices for remote access |
| **Privileged EXEC** | `#` prompt — accessed via `enable` — required for show commands |
| **Layer 1 Status** | Physical signal (cable plugged in, interface not shutdown) |
| **Layer 2 Protocol** | Data link layer handshake (both sides negotiated successfully) |
| **`terminal length 0`** | Disables pagination — Netmiko sends this automatically |
| **`crypto key generate rsa`** | Generates RSA keys needed to enable SSH on the device |

---

## Roadmap

| Stage | Feature |
|---|---|
| ✅ Stage 1 | SSH connectivity, `show ip interface brief` |
| 🔜 Stage 2 | Multi-device inventory (YAML), parallel connections |
| 🔜 Stage 3 | TextFSM/Genie structured parsing, JSON output |
| 🔜 Stage 4 | Configuration backup automation |
| 🔜 Stage 5 | Flask/FastAPI REST API + web dashboard |
| 🔜 Stage 6 | Alerting system (email/Slack on interface down) |

---

## Git Commit Message (Stage 1)

```
feat(stage1): implement SSH connectivity engine with Netmiko

- Add DeviceProfile dataclass for typed, safe credential management
- Add DeviceConnector context manager with full error handling
  (AuthenticationException, NetmikoTimeoutException, SSHException)
- Add centralized Loguru logging with rotating file sink
- Add Rich-based formatter with color-coded interface table
- Add regex parser for `show ip interface brief` output
- Add unit tests with mocks (no physical device required)
- Load credentials from .env (never hardcoded)

Tested with: Cisco Packet Tracer 8.x (IOS 15.x)
```
