#!/bin/sh
# Start the Tab robot automatically when the Pi boots.
set -e
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/tab-robot.service << UNIT
[Unit]
Description=Honglim Bot (Tab robot)
After=network-online.target

[Service]
ExecStartPre=/bin/sleep 10
ExecStart=$HOME/robot/venv/bin/python -u $HOME/honglim-bot/pi/tab_robot.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
UNIT
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user disable --now robot 2>/dev/null || true
systemctl --user enable --now tab-robot
echo "Tab robot will now start on boot. Logs: journalctl --user -u tab-robot -f"
