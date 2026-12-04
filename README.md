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

```sh
cd ~/honglim-bot && git pull
systemctl --user restart tab-robot      # if installed as a service
```

The page itself updates automatically from GitHub Pages.

## Settings

At the top of each file in `pi/`: AI address (`API`), model (`MODEL`), voice (`VOICE`).
Private settings such as the Reolink password are kept only on the Pi (`~/robot/screen_time.json`) and never committed.
