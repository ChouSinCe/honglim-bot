#!/bin/sh
# Keeps the robot in step with GitHub: if there is a new version, download it and restart the robot.
# Private settings live in ~/robot/robot_settings.json, so nothing personal is lost.
cd "$HOME/honglim-bot" || exit 0
# extra Python packages the robot needs (installed once)
"$HOME/robot/venv/bin/python" -c "import PIL" 2>/dev/null || "$HOME/robot/venv/bin/pip" install -q pillow
git fetch -q origin main || exit 0
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
git reset -q --hard origin/main
systemctl --user restart tab-robot
echo "Robot updated to: $(git log --oneline -1)"
