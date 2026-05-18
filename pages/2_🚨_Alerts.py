import streamlit as st

from ui.data_loader import get_latest_monitoring_report

st.set_page_config(page_title="Alerts | NAMS", page_icon="🚨", layout="wide")

st.title("🚨 Active Alerts & Incidents")
st.markdown("Immediate attention required for the following devices.")

report = get_latest_monitoring_report()

if not report:
    st.warning("No monitoring data available.")
    st.stop()

devices = report.get("devices", [])
degraded_devices = [d for d in devices if not d.get("is_healthy", True)]

if not degraded_devices:
    st.success("✅ Zero active alerts. All devices are operating within normal parameters.")
    st.balloons()
    st.stop()

st.error(f"Found {len(degraded_devices)} degraded device(s).")

for d in degraded_devices:
    # Determine border color based on worst alert severity
    alerts = d.get("alerts", [])
    has_critical = any(a.get("severity") == "CRITICAL" for a in alerts)
    has_error = bool(d.get("error"))
    
    # We use st.container with an expander for clean UI
    with st.expander(f"⚠️ {d['id']} ({d['host']}) — {d['site']} / {d['role']}", expanded=True):
        col1, col2 = st.columns([2, 1])
        
        with col1:
            st.markdown("### Action Required")
            if not d.get("reachable"):
                st.error("**CRITICAL: Device is unreachable via ICMP Ping.** Check physical power and uplinks.")
            elif not d.get("ssh_success"):
                err_type = d.get("error_type", "UNKNOWN")
                if err_type == "AUTH":
                    st.error(f"**CRITICAL: SSH Authentication Failed.** Check credentials in `.env` and `devices.json`.")
                elif err_type == "TIMEOUT":
                    st.error(f"**CRITICAL: SSH Timeout.** Device is dropping SSH packets. Check ACLs and Control Plane Policing.")
                else:
                    st.error(f"**CRITICAL: SSH Error.** {d.get('error')}")
            
            # Print specific threshold alerts
            for alert in alerts:
                sev = alert.get("severity", "WARNING")
                msg = alert.get("message", "")
                if sev == "CRITICAL":
                    st.error(f"**{sev}:** {msg}")
                else:
                    st.warning(f"**{sev}:** {msg}")

        with col2:
            st.markdown("### Device Context")
            st.write(f"**Uptime:** {d.get('uptime', 'Unknown')}")
            st.write(f"**CPU (5m):** {d.get('cpu_percent', -1):.1f}%")
            st.write(f"**Memory:** {d.get('mem_percent', -1):.1f}%")
            st.write(f"**Retries Used:** {d.get('retries_used', 0)}")
            st.caption(f"Last checked: {report.get('run_timestamp')}")
