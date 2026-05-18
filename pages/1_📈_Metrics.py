import streamlit as st
import pandas as pd
import plotly.express as px

from ui.data_loader import get_latest_monitoring_report, get_all_monitoring_reports

st.set_page_config(page_title="Metrics | NAMS", page_icon="📈", layout="wide")

st.title("📈 Performance Metrics")
st.markdown("Visualizing CPU and Memory utilization across the network.")

report = get_latest_monitoring_report()

if not report:
    st.warning("No monitoring data available.")
    st.stop()

devices = report.get("devices", [])
if not devices:
    st.info("No devices in the current monitoring report.")
    st.stop()

# Convert devices to DataFrame
df = pd.DataFrame(devices)

# Filter out unreachable devices for charts
df_active = df[df["reachable"] == True]

if df_active.empty:
    st.error("All devices are unreachable. No metrics to display.")
    st.stop()

st.subheader("Current CPU & Memory Utilization")

col1, col2 = st.columns(2)

with col1:
    fig_cpu = px.bar(
        df_active, 
        x="id", 
        y="cpu_percent", 
        title="CPU Utilization (%)",
        color="cpu_percent",
        color_continuous_scale="RdYlGn_r",  # Red for high, Green for low
        range_color=[0, 100],
        labels={"id": "Device ID", "cpu_percent": "CPU %"}
    )
    fig_cpu.update_layout(yaxis_range=[0, 100])
    # Add a horizontal line for the generic 80% threshold
    fig_cpu.add_hline(y=80, line_dash="dash", line_color="red", annotation_text="80% Threshold")
    st.plotly_chart(fig_cpu, use_container_width=True)

with col2:
    fig_mem = px.bar(
        df_active, 
        x="id", 
        y="mem_percent", 
        title="Memory Utilization (%)",
        color="mem_percent",
        color_continuous_scale="RdYlGn_r",
        range_color=[0, 100],
        labels={"id": "Device ID", "mem_percent": "Memory %"}
    )
    fig_mem.update_layout(yaxis_range=[0, 100])
    fig_mem.add_hline(y=80, line_dash="dash", line_color="red", annotation_text="80% Threshold")
    st.plotly_chart(fig_mem, use_container_width=True)


# --- Historical Trends ---
st.divider()
st.subheader("Historical Trends (Last 10 Polls)")

history = get_all_monitoring_reports()
if len(history) > 1:
    # Build a time-series dataframe
    trend_data = []
    for r in history:
        ts = r.get("run_timestamp")
        for d in r.get("devices", []):
            if d.get("reachable"):
                trend_data.append({
                    "timestamp": ts,
                    "device_id": d["id"],
                    "cpu_percent": d["cpu_percent"],
                    "mem_percent": d["mem_percent"]
                })
    
    if trend_data:
        trend_df = pd.DataFrame(trend_data)
        # Convert string timestamp to datetime object for Plotly
        trend_df["timestamp"] = pd.to_datetime(trend_df["timestamp"])
        
        tab1, tab2 = st.tabs(["CPU Trend", "Memory Trend"])
        
        with tab1:
            fig_cpu_line = px.line(
                trend_df, x="timestamp", y="cpu_percent", color="device_id",
                markers=True, title="CPU Usage Over Time"
            )
            fig_cpu_line.update_layout(yaxis_range=[0, 100])
            st.plotly_chart(fig_cpu_line, use_container_width=True)
            
        with tab2:
            fig_mem_line = px.line(
                trend_df, x="timestamp", y="mem_percent", color="device_id",
                markers=True, title="Memory Usage Over Time"
            )
            fig_mem_line.update_layout(yaxis_range=[0, 100])
            st.plotly_chart(fig_mem_line, use_container_width=True)
    else:
         st.info("Not enough historical data to generate trend charts.")
else:
    st.info("Need at least 2 monitoring runs to show trends. Go to the Automation page to run more.")
