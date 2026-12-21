#!/bin/bash
set -e

cleanup () {
    kill -s SIGTERM $!
    exit 0
}
trap cleanup SIGINT SIGTERM

VNC_IP=$(hostname -i)

# Change vnc password
mkdir -p "$HOME/.vnc"
PASSWD_PATH="$HOME/.vnc/passwd"

if [[ -f $PASSWD_PATH ]]; then
    rm -f "$PASSWD_PATH"
fi

echo "$VNC_PW" | vncpasswd -f >> "$PASSWD_PATH"
chmod 600 "$PASSWD_PATH"

# Remove old vnc locks
vncserver -kill "$DISPLAY" &> "$START_DIR"/vnc_startup.log || rm -rf /tmp/.X*-lock /tmp/.X11-unix &> "$START_DIR"/vnc_startup.log

echo -e "\nDISPLAY = $DISPLAY\nVNC_COL_DEPTH = $VNC_COL_DEPTH\nVNC_RESOLUTION = $VNC_RESOLUTION\nVNC_IP = $VNC_IP\nVNC_PORT = $VNC_PORT"
vncserver "$DISPLAY" -depth "$VNC_COL_DEPTH" -geometry "$VNC_RESOLUTION" &> "$START_DIR"/vnc_startup.log

echo -e "\nConnect to $VNC_IP:$VNC_PORT"

# generate .Xauthority required by pyautogui / requires "apt-get install vim-common"
# xauth add ${HOST}:0 . $(xxd -l 16 -p /dev/urandom)

# Start xfce4
"$START_DIR"/xfce.sh &> /home/zoomrec/data/logs/xfce.log

# # Cleanup to ensure pulseaudio is stateless
# rm -rf /var/run/pulse /var/lib/pulse /home/zoomrec/.config/pulse

# # Start audio
# pulseaudio -D --exit-idle-time=-1 --log-level=error

# # Create speaker Dummy-Output
# pactl load-module module-null-sink sink_name=speaker sink_properties=device.description="speaker" > /dev/null
# pactl set-source-volume 1 100%

# # Create microphone Dummy-Output
# pactl load-module module-null-sink sink_name=microphone sink_properties=device.description="microphone" > /dev/null
# pactl set-source-volume 2 100%

# # Map microphone-Output to microphone-Input
# pactl load-module module-loopback latency_msec=1 source=2 sink=microphone > /dev/null
# pactl load-module module-remap-source master=microphone.monitor source_name=microphone source_properties=device.description="microphone" > /dev/null
# # Set microphone Volume
# pactl set-source-volume 3 60%

# Cleanup to ensure pulseaudio is stateless
rm -rf /var/run/pulse /var/lib/pulse /home/zoomrec/.config/pulse

# Start audio
pulseaudio -D --exit-idle-time=-1 --log-level=error

# Create speaker Dummy-Output
pactl load-module module-null-sink sink_name=speaker sink_properties=device.description="speaker" > /dev/null
pactl set-source-volume 1 100%

# Create microphone Dummy-Output
pactl load-module module-null-sink sink_name=microphone sink_properties=device.description="microphone" > /dev/null
pactl set-source-volume 2 100%

# REMOVED: garbling/loopback problem
# pactl load-module module-loopback latency_msec=1 source=2 sink=microphone > /dev/null

# Map microphone-Output to microphone-Input (this part is correct)
pactl load-module module-remap-source master=microphone.monitor source_name=microphone source_properties=device.description="microphone" > /dev/null

# Set microphone Volume
pactl set-source-volume 3 60%

# Detect outdated Temporal SQLite schema (pre-1.31 DBs) and recreate with backup if needed
python3 ${HOME}/shared/temporal_db_upgrade.py ${HOME}/data/temporaldb || echo "WARNING: temporal DB upgrade check failed; continuing startup" >&2

# start temporal server with db backend --ui-ip 0.0.0.0 is to expose UI outside docker for debugging
TEMPORAL_BIN=${HOME}/.temporalio/bin/temporal
if [ -x "$TEMPORAL_BIN" ]; then
  "$TEMPORAL_BIN" server start-dev \
    --search-attribute Event_Key=Keyword \
    --search-attribute Event_Title=Text \
    --search-attribute Event_Start=Datetime \
    --search-attribute Event_Start_Instance=Datetime \
    --search-attribute Event_Filename=Text \
    --ui-ip 0.0.0.0 \
    --db-filename ${HOME}/data/temporaldb \
    >> ${HOME}/data/logs/temporal-server_log.txt 2>&1 &
else
  echo "ERROR: temporal binary not found at $TEMPORAL_BIN - temporal server will not start" >> ${HOME}/data/logs/temporal-server_log.txt 2>&1
fi

echo -e "\nStart Zoomrec Client.."

# Start python script in separated terminal
if [[ "$LOG_LEVEL" == "DEBUG" ]]; then
  # Wait if something failed
  echo -e "Starting zoomrec.py with DEBUG mode" 
  xfce4-terminal -H --geometry 85x7+0 --title=zoomrec --hide-toolbar --hide-menubar --hide-scrollbar --hide-borders --zoom=-3 -e "python3 -u ${HOME}/client/zoomrec_client.py" 2>&1 | tee ${HOME}/data/logs/starting_log.txt
  # allow for some time to see/copy error message in the xfce4-terminal
  sleep 120
else
  echo -e "Starting zoomrec.py with normal mode" 
  # Exit container if something failed
  xfce4-terminal --geometry 85x7+0 --title=zoomrec --hide-toolbar --hide-menubar --hide-scrollbar --hide-borders --zoom=-3 -e "python3 -u ${HOME}/client/zoomrec_client.py" 2>&1 | tee ${HOME}/data/logs/starting.log.txt
fi
# docker container restars
echo -e "End of starting script - restarting container"