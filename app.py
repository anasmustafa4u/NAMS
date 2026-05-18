"""
app.py
======
NAMS Enterprise Web Dashboard — Main Entry Point.

Run with:
    streamlit run app.py
"""

import streamlit as st
import pandas as pd
from datetime import datetime

# Set page config FIRST before any other streamlit commands
st.set_page_config(
    page_title="NAMS | Network Automation & Monitoring System",
    page_icon="🌐",
    layout="wide",
    initial_sidebar_state="expanded"
)

from ui.data_loader import get_inventory, get_latest_monitoring_report


def render_dashboard_summary():
    """Renders the high-level dashboard metrics."""
    st.title("🌐 NAMS Executive Dashboard")
    st.markdown("Enterprise Network Automation, Monitoring, & Configuration Management.")

    inventory = get_inventory()
    report = get_latest_monitoring_report()

    if not report:
        st.warning("No monitoring data found. Go to 'Automation' and run a monitoring job.")
        st.stop()

    # Top Level Metrics
    st.subheader("Network Health Overview")
    
    total_devices = report.get("total_devices", 0)
    healthy = report.get("healthy", 0)
    degraded = report.get("degraded", 0)
    
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Total Devices", total_devices)
    with col2:
        st.metric("Healthy Devices", healthy, delta="All Good" if healthy == total_devices else None)
    with col3:
        st.metric("Degraded / Offline", degraded, delta=f"{degraded} Action Reqd" if degraded > 0 else None, delta_color="inverse")
    with col4:
        run_ts = report.get("run_timestamp", "")
        # Format the timestamp nicely if present
        if run_ts:
            try:
                dt = datetime.fromisoformat(run_ts)
                fmt_time = dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                fmt_time = run_ts
        else:
            fmt_time = "Unknown"
        st.metric("Last Monitored", fmt_time)

    st.divider()

    # Device Status Table
    st.subheader("Device Status Matrix")
    
    devices = report.get("devices", [])
    if devices:
        # Convert to Pandas DataFrame for a clean table presentation
        df = pd.DataFrame(devices)
        
        # Select and rename columns for the UI
        display_df = df[["id", "host", "site", "role", "reachable", "ssh_success", "is_healthy", "uptime"]].copy()
        display_df.rename(columns={
            "id": "Device ID",
            "host": "IP / Hostname",
            "site": "Site",
            "role": "Role",
            "reachable": "Ping",
            "ssh_success": "SSH",
            "is_healthy": "Healthy",
            "uptime": "Uptime"
        }, inplace=True)

        # Style the dataframe using pandas Styler to add colors
        def color_status(val):
            if val is True:
                return 'color: green; font-weight: bold'
            elif val is False:
                return 'color: red; font-weight: bold'
            return ''

        styled_df = display_df.style.map(color_status, subset=['Ping', 'SSH', 'Healthy'])
        
        st.dataframe(styled_df, use_container_width=True, hide_index=True)
    else:
        st.info("No device data available in the latest report.")


if __name__ == "__main__":
    # Streamlit uses the file structure in the pages/ directory for the sidebar routing automatically.
    render_dashboard_summary()
