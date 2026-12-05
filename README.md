# Honglim Bot

A home robot for the kids. The **Samsung Tab** is the robot's face, ears, mouth and eyes;
the **Raspberry Pi 5** does the hearing (Whisper) and the voice, and asks the AI on the home PC (LM Studio).

**Open on the Tab:** https://chousince.github.io/honglim-bot/  (the Tab must be on Tailscale)

## What's here

| File | What it does |
|---|---|
| `index.html` | The robot page: animated face, microphone, speaker and camera on the Tab |
| `pi/tab_robot.py` | The robot's brain server on the Pi (port 8081) |
| `pi/homework_app.py` | Homework checker with hints (port 8080) |
| `pi/screen_time.py` | Reminds the kids when TV / game time is too long (Reolink camera) |
| `pi/face.py` | Face-only add-on for the older `talk.py` (Pi mic + speaker) |
| `pi/install_service.sh` | Starts the Tab robot automatically when the Pi boots |

## First-time setup on the Pi

```sh
git clone https://github.com/ChouSinCe/honglim-bot ~/honglim-bot
sudo tailscale serve --bg 8081          # gives https://honglim-pi.tail9a44c6.ts.net
~/robot/venv/bin/python ~/honglim-bot/pi/tab_robot.py
```

Uses the existing `~/robot/venv` (faster-whisper, edge-tts, piper) from the robot setup.

## Updating

Automatic: the Pi checks GitHub every 10 minutes and restarts the robot when there is a new version
(installed by `pi/install_service.sh`). To update right away: `sh ~/honglim-bot/pi/auto_update.sh`

Your own choices go in `~/robot/robot_settings.json` (never overwritten), for example:

```json
{"model": "gemma-3-12b-it-qat", "voice": "en-US-AnaNeural", "ntfy_topic": "..."}
```

## Homework time (focus monitor)

Say *"Jacob is starting homework"* or *"homework time"*. The Tab camera checks every 45 seconds what the child is doing.
If they're on the phone, tablet, games, TV or otherwise off task (twice in a row), the robot tells them to stop and warns
that it will tell Daddy. If it happens again, it tells them **and** sends an alert to Daddy's phone. Being away from the desk
for about 5 minutes counts too. Daddy gets a message when homework starts and when it ends ("homework finished"),
with the number of reminders. Stopping the watch by voice also tells Daddy.

## Homework checking

Two cameras: the **Logitech webcam on the Pi** looks down at the worksheet; the **Tab camera** watches the kids.
Say *"check my homework"*: the robot photographs the page with the Logitech camera, reads and marks every question,
then goes through the wrong ones with hints (never the answer first). Say "hint", "next", your new answer (e.g. "it's 48"),
"show me the solution" (after 3 hints) or "stop homework" - or tap the buttons on the Tab.
Results are logged in `~/robot/homework_log.jsonl`. Model: the robot's model, or `"homework_model"` in robot_settings.json.

## Sleep watch

Say: *"Monitor if Jacob is sleeping"* (or "watch Jacob sleep").
The robot checks the Tab camera every 30 seconds. After it has seen him asleep, and then sees him awake twice in a row,
it shouts on the Tab (red flashing eyes) and sends an urgent alert to the parent's phone.
Tap the screen or say "stop watching" to stop.

Phone alerts use the free **ntfy** app: install it, then subscribe to the topic shown in the Pi log
(`journalctl --user -u tab-robot | grep ntfy`). The topic is a random private name stored only on the Pi.
This is a helper, not a safety device: don't rely on it in place of checking on a child yourself.

## Screen-time watch

Say: *"Tell me if Jacob plays the phone for more than 30 minutes"* (or "watch Jacob's screen time"; default 30 min).
The robot checks the Tab camera every minute for phone, tablet, games or TV. At the limit it reminds the child out loud
and alerts the parent's phone, then again every 10 minutes if they carry on. About 3 minutes away from screens counts as a break.
If someone stops the watch by voice, the parent gets a message too.

## Settings

At the top of each file in `pi/`: AI address (`API`), model (`MODEL`), voice (`VOICE`).
Private settings such as the Reolink password are kept only on the Pi (`~/robot/screen_time.json`) and never committed.
