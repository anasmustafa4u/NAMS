# 🌐 NAMS: Network Automation & Monitoring System

> **Enterprise-Grade Network Operations Platform** | Python · Netmiko · Streamlit · Cisco IOS

A production-quality network automation platform demonstrating core capabilities required for modern **Cisco Network Engineering** and **DevSecOps** roles. 

This project evolves from a simple SSH script into a massively parallel, intent-based network orchestrator complete with a beautiful real-time Web Dashboard.

---

## 🚀 Core Capabilities (Stages 1-6)

*   **✅ Stage 1 & 2: Parallel Execution Engine** — Leverages Python's `ThreadPoolExecutor` and `Netmiko` to establish highly concurrent, thread-safe SSH connections to fleets of Cisco devices.
*   **✅ Stage 3: Automated Backups & Versioning** — Captures `show running-config` across the topology, validates MD5 checksums, and flags configuration drift.
*   **✅ Stage 4: Intent-Based VLAN Provisioning** — Reads JSON network topologies (`vlan_config.json`) and safely provisions Access/Trunk ports using dry-run safety checks.
*   **✅ Stage 5: Live Telemetry & Health Monitoring** — Polls ICMP reachability, CPU, and Memory utilization. Generates real-time alerts if usage exceeds 80%.
*   **✅ Stage 6: The Cockpit (Web Dashboard)** — A stunning Streamlit web application that unifies all automation tasks, visualizes Plotly metrics, and streams terminal execution logs in real-time.

---

## 🗂️ Project Architecture

```text
NAMS/
├── app.py                   # Stage 6: Main Streamlit Web Dashboard
├── run_all.py               # Master Pipeline (Runs Stages 1-5 sequentially)
├── configure_ip.py          # Live interactive IP Configurator for Network Managers
├── mock_cisco_server.py     # Stateful Python-based Virtual Cisco SSH Daemon
├── .env                     # Secrets & environment configurations
│
├── core/                    # The Engine Room
│   ├── connector.py         # SSH Session Manager (Netmiko wrapper)
│   ├── monitor.py           # Parallel health polling engine
│   └── inventory.py         # Dynamic inventory loader
│
├── pages/                   # Streamlit Dashboard Views
│   ├── 1_📈_Metrics.py
│   ├── 3_💾_Backups.py
│   ├── 4_🕸️_VLANs.py
│   └── 5_⚙️_Automation.py   # Real-time streaming execution controls
│
├── data/                    # Topologies and Inventories
├── backups/                 # Nightly network configs
└── logs/                    # Centralized Loguru logs
```

---

## 🚦 Quick Start Guide

### 1. Installation
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### 2. Launch the Web Dashboard (Cockpit)
This is the primary way to interact with the system.
```bash
streamlit run app.py
```
*Open `http://localhost:8501` in your browser. Use the **Automation Controls** page to run jobs.*

### 3. CLI Operations
Run the entire automation pipeline (Stages 1-5) from the terminal:
```bash
python run_all.py
```

---

## 🛠️ Simulation & Testing Modes

Don't have physical Cisco hardware? NAMS includes two powerful simulation modes for development and live presentations:

### Option A: Offline Mock Mode (Recommended for Demos)
Perfect for restrictive corporate/university Wi-Fi. 
1. Open `.env` and set `MOCK_ROUTER=True`.
2. Run any script or hit the dashboard buttons. NAMS will intercept Netmiko calls and simulate successful device interactions instantly.

### Option B: The Virtual Cisco Daemon
Want to test real TCP socket connections without hardware?
1. Open a terminal and run `python mock_cisco_server.py`.
2. This spins up a stateful loopback SSH server on `127.0.0.1:8022`.
3. Open `.env`, set `MOCK_ROUTER=False` and point `DEVICE_HOST=127.0.0.1`.
4. Run `python configure_ip.py` to interactively push real configuration commands to the virtual daemon!

---

## 🧪 Automated Testing
The system includes a massive 89-test Pytest suite to ensure continuous reliability of parsers, regex, and core logic.
```bash
pytest tests/ -v
```

---

## 🎓 Cisco Engineering Concepts Demonstrated

| Concept | Implementation in NAMS |
|---|---|
| **Single Responsibility** | Modular decoupled architecture isolating inventory, SSH, and UI. |
| **Idempotency** | VLAN provisioning uses `set` intersections to apply only necessary commands. |
| **High Availability** | Health monitor uses ICMP pre-checks before allocating expensive SSH threads. |
| **DevSecOps** | Zero hardcoded credentials (`.env`), dry-run configuration safety checks. |
