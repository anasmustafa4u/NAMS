import streamlit as st
import pandas as pd
from pathlib import Path
from datetime import datetime

from config.settings import BASE_DIR
from ui.data_loader import get_latest_backup_report

st.set_page_config(page_title="Backups | NAMS", page_icon="💾", layout="wide")

st.title("💾 Configuration Backups")
st.markdown("Monitor and verify automated network configuration backups.")

# 1. Overview Metrics
report = get_latest_backup_report()

if report:
    st.subheader("Latest Backup Run Overview")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Total Devices", report.get("total_devices", 0))
    with col2:
        success = report.get("succeeded", 0)
        st.metric("Successful", success, delta="100%" if success == report.get("total_devices") else None)
    with col3:
        failed = report.get("failed", 0)
        st.metric("Failed", failed, delta=f"{failed} Action Reqd" if failed > 0 else None, delta_color="inverse")
    with col4:
        st.metric("Execution Time", f"{report.get('wall_clock_sec', 0):.2f}s")
    
    st.divider()

# 2. File Explorer
st.subheader("Backup File Repository")

backup_dir = BASE_DIR / "backups"
if not backup_dir.exists():
    st.warning("No backups directory found. Run a backup job first.")
    st.stop()

# Build a list of all backup files
backup_files = []
for p in backup_dir.rglob("*.txt"):
    # Path looks like backups/SW1/SW1_20260517_153022_running-config.txt
    device_id = p.parent.name
    stat = p.stat()
    backup_files.append({
        "Device": device_id,
        "Filename": p.name,
        "Size (Bytes)": stat.st_size,
        "Modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "Path": str(p.relative_to(BASE_DIR))
    })

if not backup_files:
    st.info("No backup files found in the repository.")
else:
    df = pd.DataFrame(backup_files)
    df.sort_values(by="Modified", ascending=False, inplace=True)
    
    # Add filtering
    selected_device = st.selectbox("Filter by Device", ["All"] + list(df["Device"].unique()))
    if selected_device != "All":
        df = df[df["Device"] == selected_device]
        
    st.dataframe(df, use_container_width=True, hide_index=True)

# 3. Report Details Table
if report:
    st.subheader("Detailed Execution Logs")
    devices = report.get("devices", [])
    if devices:
        log_df = pd.DataFrame(devices)
        # Select columns to show
        cols = ["id", "success", "bytes_saved", "checksum_match", "error"]
        available_cols = [c for c in cols if c in log_df.columns]
        
        display_df = log_df[available_cols].copy()
        
        def color_bool(val):
            if val is True: return 'color: green'
            if val is False: return 'color: red'
            return ''
            
        st.dataframe(
            display_df.style.map(color_bool, subset=[c for c in ["success", "checksum_match"] if c in display_df.columns]),
            use_container_width=True,
            hide_index=True
        )
