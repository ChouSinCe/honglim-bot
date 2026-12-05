#!/bin/sh
# Keeps the robot in step with GitHub: if there is a new version, download it and restart the robot.
# Private settings live in ~/robot/robot_settings.json, so nothing personal is lost.
cd "$HOME/honglim-bot" || exit 0
git fetch -q origin main || exit 0
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
git reset -q --hard origin/main
systemctl --user restart tab-robot
echo "Robot updated to: $(git log --oneline -1)"
