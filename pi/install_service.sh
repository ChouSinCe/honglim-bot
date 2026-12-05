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
cat > ~/.config/systemd/user/honglim-update.service << UNIT
[Unit]
Description=Update Honglim Bot from GitHub

[Service]
Type=oneshot
ExecStart=/bin/sh $HOME/honglim-bot/pi/auto_update.sh
UNIT
cat > ~/.config/systemd/user/honglim-update.timer << UNIT
[Unit]
Description=Check GitHub for robot updates every 10 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=10min

[Install]
WantedBy=timers.target
UNIT
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user disable --now robot 2>/dev/null || true
systemctl --user enable --now tab-robot
systemctl --user enable --now honglim-update.timer
echo "Tab robot starts on boot and updates itself from GitHub every 10 minutes."
