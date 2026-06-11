"""
app.py
======
NAMS Enterprise Web Dashboard — Main entry point serving the HTML UI and API endpoints.

Run with:
    python app.py
"""

import os
import sys
import json
import subprocess
import webbrowser
from pathlib import Path
from datetime import datetime
from threading import Timer
from flask import Flask, jsonify, render_template, request, Response, stream_with_context

# Import BASE_DIR and inventory loader
from config.settings import BASE_DIR
from core.inventory import load_inventory

app = Flask(__name__, template_folder=".")

# Safe scripts that can be executed from the UI
SAFE_SCRIPTS = {
    "stage3_backup.py": "Stage 3: Multi-Device Configuration Backups",
    "stage4_vlan.py": "Stage 4: Automated VLAN Provisioning",
    "stage5_monitor.py": "Stage 5: Health Telemetry & Resource Monitoring"
}

def get_latest_monitoring_report():
    """Finds and loads the most recent JSON report in monitoring_reports/."""
    report_dir = BASE_DIR / "monitoring_reports"
    if not report_dir.exists():
        return None
    files = sorted(report_dir.glob("*_monitoring_report.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        return None
    try:
        with open(files[0], "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Error reading monitoring report: {e}")
        return None

def get_all_monitoring_reports():
    """Loads up to the last 10 monitoring reports to show historical trends."""
    report_dir = BASE_DIR / "monitoring_reports"
    if not report_dir.exists():
        return []
    files = sorted(report_dir.glob("*_monitoring_report.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:10]
    reports = []
    for file in files:
        try:
            with open(file, "r", encoding="utf-8") as f:
                reports.append(json.load(f))
        except Exception:
            continue
    return list(reversed(reports))

def get_latest_vlan_report():
    """Finds and loads the most recent VLAN configuration report."""
    report_dir = BASE_DIR / "outputs"
    if not report_dir.exists():
        return None
    files = sorted(report_dir.glob("*_vlan_report.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        return None
    try:
        with open(files[0], "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Error reading VLAN report: {e}")
        return None

def get_latest_backup_report():
    """Finds and loads the most recent backup report."""
    report_dir = BASE_DIR / "outputs"
    if not report_dir.exists():
        return None
    files = sorted(report_dir.glob("*_backup_report.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        return None
    try:
        with open(files[0], "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Error reading backup report: {e}")
        return None


# ---------------------------------------------------------------------------
# HTTP Web Routes & REST API Endpoints
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    """Renders the main single-page HTML dashboard."""
    return render_template("index.html")

@app.route("/api/summary")
def api_summary():
    """Aggregates telemetry statistics and reports for dashboard consumption."""
    # Load inventory list
    try:
        inventory = load_inventory()
        inv_count = len(inventory)
    except Exception:
        inv_count = 0

    # Load latest monitoring report
    report = get_latest_monitoring_report()
    
    # Defaults if no report exists
    healthy_count = 0
    degraded_count = 0
    devices = []
    last_monitored = None

    if report:
        healthy_count = report.get("healthy", 0)
        degraded_count = report.get("degraded", 0)
        devices = report.get("devices", [])
        last_monitored = report.get("run_timestamp")

    # Load latest backup and VLAN reports
    backup_report = get_latest_backup_report()
    vlan_report = get_latest_vlan_report()

    # Load VLAN topology definition file
    vlan_config_path = BASE_DIR / "data" / "vlan_config.json"
    vlan_config = None
    if vlan_config_path.exists():
        try:
            with open(vlan_config_path, "r", encoding="utf-8") as f:
                vlan_config = json.load(f)
        except Exception:
            pass

    return jsonify({
        "inventory_count": inv_count,
        "healthy_count": healthy_count,
        "degraded_count": degraded_count,
        "last_monitored": last_monitored,
        "devices": devices,
        "backup_report": backup_report,
        "vlan_report": vlan_report,
        "vlan_config": vlan_config
    })

@app.route("/api/inventory")
def api_inventory():
    """Returns the list of managed devices from devices.json."""
    try:
        devices = load_inventory()
        return jsonify([
            {
                "id": d.id,
                "host": d.host,
                "label": d.label,
                "site": d.site,
                "role": d.role,
                "tags": d.tags
            } for d in devices
        ])
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/monitoring/reports")
def api_monitoring_reports():
    """Returns the historical trend list of monitoring reports."""
    return jsonify(get_all_monitoring_reports())

@app.route("/api/vlan/config")
def api_vlan_config():
    """Returns the vlan_config.json topology definition."""
    vlan_config_path = BASE_DIR / "data" / "vlan_config.json"
    if not vlan_config_path.exists():
        return jsonify({"error": "VLAN config file not found"}), 404
    try:
        with open(vlan_config_path, "r", encoding="utf-8") as f:
            return jsonify(json.load(f))
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/backups/list")
def api_backups_list():
    """Scans backups directory and lists configuration file snapshots."""
    backup_dir = BASE_DIR / "backups"
    if not backup_dir.exists():
        return jsonify([])

    backup_files = []
    for p in backup_dir.rglob("*.txt"):
        device_id = p.parent.name
        stat = p.stat()
        backup_files.append({
            "Device": device_id,
            "Filename": p.name,
            "Size (Bytes)": stat.st_size,
            "Modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        })
    # Sort with newest first
    backup_files.sort(key=lambda x: x["Modified"], reverse=True)
    return jsonify(backup_files)

@app.route("/api/backups/content")
def api_backups_content():
    """Reads and returns config file contents safely."""
    device = request.args.get("device")
    filename = request.args.get("filename")
    
    if not device or not filename:
        return jsonify({"error": "Missing device or filename params"}), 400

    # Prevent directory traversal attacks
    if ".." in device or ".." in filename:
        return jsonify({"error": "Invalid file path"}), 400

    filepath = BASE_DIR / "backups" / device / filename
    if not filepath.exists() or not filepath.is_file():
        return jsonify({"error": "Backup file not found"}), 404

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        return jsonify({"content": content})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/stream-job")
def api_stream_job():
    """Streams stdout/stderr of automated python jobs as Server-Sent Events."""
    script = request.args.get("script")
    if not script or script not in SAFE_SCRIPTS:
        return jsonify({"error": "Invalid or missing script parameter"}), 400

    cpu_t = request.args.get("cpu_t", "80")
    mem_t = request.args.get("mem_t", "80")
    args_str = request.args.get("args", "")

    # Set threshold values in execution environment
    os.environ["CPU_THRESH_PERCENT"] = cpu_t
    os.environ["MEM_THRESH_PERCENT"] = mem_t

    cmd = [sys.executable, str(BASE_DIR / script)]
    if args_str:
        cmd.extend(args_str.split())

    @stream_with_context
    def generate_logs():
        yield f"data: + Executing: {' '.join(cmd)}\n\n"
        
        try:
            process = subprocess.Popen(
                cmd,
                cwd=str(BASE_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1
            )
            
            for line in process.stdout:
                # Format each log line as an SSE data block
                yield f"data: {line.rstrip()}\n\n"
                
            process.wait()
            
            if process.returncode == 0:
                yield f"data: ✓ Automation job completed successfully.\n\n"
            else:
                yield f"data: ✗ Automation job failed with exit code {process.returncode}.\n\n"
                
        except Exception as e:
            yield f"data: ✗ Failed to run subprocess: {str(e)}\n\n"

    return Response(generate_logs(), mimetype="text/event-stream")


def open_browser():
    """Target function to open browser window automatically on start."""
    webbrowser.open("http://127.0.0.1:5000")


if __name__ == "__main__":
    print("*" * 60)
    print(" NAMS Cockpit server initializing...")
    print(" Opening: http://127.0.0.1:5000")
    print("*" * 60)
    
    # Launch browser window after a 1.2-second delay to allow Flask server to load
    Timer(1.2, open_browser).start()
    
    app.run(host="127.0.0.1", port=5000, debug=False)
