import streamlit as st
import pandas as pd
import json

from config.settings import BASE_DIR
from ui.data_loader import get_latest_vlan_report

st.set_page_config(page_title="VLANs | NAMS", page_icon="🕸️", layout="wide")

st.title("🕸️ VLAN Configuration")
st.markdown("Overview of automated VLAN provisioning and switch port assignments.")

# 1. Load the intent (vlan_config.json)
vlan_cfg_path = BASE_DIR / "data" / "vlan_config.json"
try:
    with open(vlan_cfg_path, "r", encoding="utf-8") as f:
        vlan_intent = json.load(f)
except Exception as e:
    st.error(f"Could not read data/vlan_config.json: {e}")
    st.stop()

# 2. Display the Topology Definition
st.subheader("Configured VLAN Topology")
vlans = vlan_intent.get("vlans", [])
if vlans:
    vlan_df = pd.DataFrame(vlans)
    st.dataframe(vlan_df, use_container_width=True, hide_index=True)
else:
    st.info("No VLANs defined in config.")

# 3. Display Switch Port Assignments
st.subheader("Switch Port Assignments")
switches = vlan_intent.get("switches", [])
if switches:
    port_data = []
    for sw in switches:
        dev_id = sw.get("device_id")
        for p in sw.get("ports", []):
            mode = p.get("mode", "")
            port_data.append({
                "Switch": dev_id,
                "Interface": p.get("interface"),
                "Mode": mode.upper(),
                "VLAN": str(p.get("vlan")) if mode == "access" else ", ".join(map(str, p.get("allowed_vlans", []))),
                "Native VLAN": str(p.get("native_vlan", "")),
                "Description": p.get("description", "")
            })
    
    port_df = pd.DataFrame(port_data)
    
    # Filter by switch
    selected_sw = st.selectbox("Filter by Switch", ["All"] + list(port_df["Switch"].unique()))
    if selected_sw != "All":
        port_df = port_df[port_df["Switch"] == selected_sw]
        
    st.dataframe(port_df, use_container_width=True, hide_index=True)
else:
    st.info("No switches defined in config.")

# 4. Deployment Results
st.divider()
st.subheader("Latest Deployment Verification")
report = get_latest_vlan_report()

if report:
    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric("Devices Processed", report.get("total_devices", 0))
    with col2:
        success = report.get("succeeded", 0)
        st.metric("Successful", success, delta="OK" if success > 0 else None)
    with col3:
        failed = report.get("failed", 0)
        st.metric("Failed", failed, delta=f"{failed} Errors" if failed > 0 else None, delta_color="inverse")
        
    devices = report.get("devices", [])
    if devices:
        res_df = pd.DataFrame(devices)
        # Format the arrays to strings for display
        res_df["vlans_targeted"] = res_df["vlans_targeted"].apply(lambda x: ", ".join(map(str, x)) if isinstance(x, list) else x)
        res_df["vlans_verified"] = res_df["vlans_verified"].apply(lambda x: ", ".join(map(str, x)) if isinstance(x, list) else x)
        
        display_cols = ["id", "success", "vlans_targeted", "vlans_verified", "commands_generated", "error"]
        available_cols = [c for c in display_cols if c in res_df.columns]
        
        def color_success(val):
            if val is True: return 'color: green'
            if val is False: return 'color: red'
            return ''
            
        st.dataframe(
            res_df[available_cols].style.map(color_success, subset=["success"]),
            use_container_width=True,
            hide_index=True
        )
else:
    st.info("No VLAN deployment report found. Run Stage 4 to deploy VLANs.")
