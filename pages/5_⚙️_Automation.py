import streamlit as st
import subprocess
import os
import sys
from pathlib import Path

from config.settings import BASE_DIR
from ui.data_loader import get_latest_monitoring_report, get_latest_backup_report, get_latest_vlan_report

st.set_page_config(page_title="Automation | NAMS", page_icon="⚙️", layout="wide")

st.title("⚙️ Automation Controls")
st.markdown("Execute backend network automation jobs directly from the dashboard.")

# A helper to run python scripts and stream output to the UI
def run_job(script_name: str, args: list = None):
    script_path = BASE_DIR / script_name
    if not script_path.exists():
        st.error(f"Script not found: {script_name}")
        return

    cmd = [sys.executable, str(script_path)]
    if args:
        cmd.extend(args)
        
    st.info(f"Executing: `{' '.join(cmd)}`")
    
    # We use a container to hold the terminal output
    terminal_output = st.empty()
    output_text = ""
    
    with st.spinner(f"Running {script_name}..."):
        try:
            # We use Popen to stream stdout/stderr as it happens to prevent UI hanging
            process = subprocess.Popen(
                cmd,
                cwd=str(BASE_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1
            )
            
            # Read line by line and update the UI
            for line in process.stdout:
                output_text += line
                # Update the code block dynamically
                terminal_output.code(output_text, language="bash")
                
            process.wait()
            
            if process.returncode == 0:
                st.success(f"Job completed successfully.")
            else:
                st.error(f"Job failed with exit code {process.returncode}.")
                
            # Clear caches so the other pages show the new data immediately
            st.cache_data.clear()
            
        except Exception as e:
            st.error(f"Failed to execute job: {e}")


# --- Layout ---
col1, col2 = st.columns(2)

with col1:
    st.subheader("Health Monitoring")
    st.markdown("Polls all devices for Reachability, CPU, and Memory usage.")
    
    # We allow injecting custom thresholds for demo purposes
    with st.expander("Override Thresholds"):
        cpu_t = st.slider("CPU Alert Threshold %", 0, 100, 80)
        mem_t = st.slider("Memory Alert Threshold %", 0, 100, 80)
        
    if st.button("Run Health Monitor", type="primary", use_container_width=True):
        # We pass these to the environment
        os.environ["CPU_THRESH_PERCENT"] = str(cpu_t)
        os.environ["MEM_THRESH_PERCENT"] = str(mem_t)
        run_job("stage5_monitor.py")


with col2:
    st.subheader("Configuration Backup")
    st.markdown("Captures `show running-config`, saves to disk, and verifies checksums.")
    
    if st.button("Run Backup Job", use_container_width=True):
        run_job("stage3_backup.py")


st.divider()

st.subheader("VLAN Provisioning")
st.markdown("Applies VLANs and port assignments defined in `vlan_config.json`.")

col3, col4 = st.columns(2)
with col3:
    if st.button("Run VLAN Dry-Run (Safe)", use_container_width=True):
        run_job("stage4_vlan.py", ["--dry-run"])
with col4:
    if st.button("Apply VLAN Configuration ⚠️", type="primary", use_container_width=True):
        st.warning("You are applying changes to live equipment!")
        run_job("stage4_vlan.py")
