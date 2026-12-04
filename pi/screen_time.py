# Screen-time helper: looks through the Reolink camera, and the robot reminds the kids
# when they've been watching TV / gaming too long.
#   first run:  ~/robot/venv/bin/python ~/robot/screen_time.py --setup
#   normal run: ~/robot/venv/bin/python ~/robot/screen_time.py
import argparse, base64, datetime, getpass, json, os, random, re, ssl, subprocess, sys, time, urllib.parse, urllib.request

HOME = os.path.expanduser("~/robot")
CONFIG = os.path.join(HOME, "screen_time.json")
LOG = os.path.join(HOME, "screen_time_log.jsonl")
SNAP = "/tmp/livingroom.jpg"

DEFAULTS = {
    "camera_ip": "", "camera_user": "admin", "camera_password": "",
    "api": "https://honglim-pc.tail9a44c6.ts.net/v1/chat/completions",
    "model": "qwen/qwen3-vl-8b",
    "voice": "en-US-AnaNeural",
    "check_every_seconds": 60,
    "session_limit_minutes": 45,      # continuous TV / game time before the first reminder
    "repeat_every_minutes": 10,       # remind again this often while they keep going
    "daily_limit_minutes": 120,       # total screen time per day
    "break_minutes": 10,              # this long away from screens = a new session
    "active_hours": "07:00-22:00",    # only watch during these hours
    "quiet_hours": "",                # e.g. "13:00-14:00" = never speak then
    "telegram_bot_token": "", "telegram_chat_id": "",   # optional: also alert the parent
}
SCREEN = {"tv", "game", "device"}

def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG):
        cfg.update(json.load(open(CONFIG)))
    return cfg

def setup():
    cfg = load_config()
    print("Screen-time helper setup (press Enter to keep the value in brackets)")
    for key, label in [("camera_ip", "Reolink camera IP address"), ("camera_user", "Reolink username"),
                       ("session_limit_minutes", "Minutes of TV/game before a reminder"),
                       ("daily_limit_minutes", "Total screen minutes per day"),
                       ("active_hours", "Hours to watch (HH:MM-HH:MM)")]:
        v = input(f"{label} [{cfg[key]}]: ").strip()
        if v: cfg[key] = int(v) if isinstance(DEFAULTS[key], int) else v
    pw = getpass.getpass("Reolink password (hidden, Enter to keep): ")
    if pw: cfg["camera_password"] = pw
    with open(CONFIG, "w") as f: json.dump(cfg, f, indent=1)
    os.chmod(CONFIG, 0o600)
    print("Saved to", CONFIG, "- testing the camera...")
    try:
        snapshot(cfg); print("Camera OK, snapshot saved to", SNAP)
    except Exception as e:
        print("Camera test failed:", e)

def in_window(window, now):
    if not window: return False
    a, b = [datetime.datetime.strptime(x.strip(), "%H:%M").time() for x in window.split("-")]
    t = now.time()
    return a <= t < b if a <= b else (t >= a or t < b)

def snapshot(cfg):
    q = urllib.parse.urlencode({"cmd": "Snap", "channel": 0, "rs": str(random.randint(1, 10**9)),
                                "user": cfg["camera_user"], "password": cfg["camera_password"]})
    ctx = ssl._create_unverified_context()       # the camera uses a self-signed certificate on the home network
    last = None
    for scheme in ("http", "https"):
        try:
            with urllib.request.urlopen(f"{scheme}://{cfg['camera_ip']}/cgi-bin/api.cgi?{q}", timeout=15, context=ctx) as r:
                data = r.read()
            if data[:2] == b"\xff\xd8":
                open(SNAP, "wb").write(data); return data
            last = data[:200]
        except Exception as e:
            last = e
    raise RuntimeError(f"no picture from camera ({last})")

def look(cfg, jpg):
    prompt = ("This is a home living-room camera picture. Look only at children. Reply ONLY with JSON: "
              '{"children": <number of children visible>, "activity": "tv | game | device | study | reading | '
              'playing | eating | other | none", "confidence": "high or low"}. '
              '"tv" = watching the TV, "game" = holding a game controller or handheld console, '
              '"device" = looking at a phone or tablet, "none" = no child visible. Choose the main activity.')
    body = {"model": cfg["model"], "temperature": 0, "max_tokens": 300, "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}}]}]}
    req = urllib.request.Request(cfg["api"], json.dumps(body).encode(), {"Content-Type": "application/json"})
    out = json.load(urllib.request.urlopen(req, timeout=180))["choices"][0]["message"]["content"]
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S)
    return json.loads(re.search(r"\{.*\}", out, re.S).group(0))

def say(cfg, text):
    print(time.strftime("%H:%M"), "Robot:", text)
    r = subprocess.run([os.path.join(HOME, "venv/bin/edge-tts"), "--voice", cfg["voice"], "--text", text,
                        "--write-media", "/tmp/st.mp3"], capture_output=True)
    if r.returncode == 0:
        subprocess.run(["mpg123", "-q", "/tmp/st.mp3"])
    else:
        subprocess.run([os.path.join(HOME, "venv/bin/python"), "-m", "piper", "-m",
                        os.path.join(HOME, "voices/en_US-lessac-medium.onnx"), "-f", "/tmp/st.wav"],
                       input=text.encode(), capture_output=True)
        subprocess.run(["pw-play", "/tmp/st.wav"])

def tell_parent(cfg, text):
    if not (cfg["telegram_bot_token"] and cfg["telegram_chat_id"]): return
    try:
        url = f"https://api.telegram.org/bot{cfg['telegram_bot_token']}/sendMessage"
        urllib.request.urlopen(url, urllib.parse.urlencode({"chat_id": cfg["telegram_chat_id"], "text": text}).encode(), timeout=15)
    except Exception as e:
        print("telegram failed:", e)

WHAT = {"tv": "watching TV", "game": "playing games", "device": "on the tablet or phone"}
FIRST = ["Hey! You've been {what} for {m} minutes. Time for a break. How about stretching, reading, or getting a drink of water?",
         "Hello! That's {m} minutes of {what}. Let's rest your eyes now. Look out of the window for a little while.",
         "Ding ding! {m} minutes of {what}. Break time! Can you find something fun to do without a screen?"]
AGAIN = ["Reminder: you're still {what}. Please switch it off now and take a break.",
         "I can see you're still {what}. Time to stop now, please. Your eyes need a rest.",
         "Hey, break time was a while ago! Please turn it off now."]
DAILY = "That's {m} minutes of screen time today, which is the limit. No more screens today, please. Well done if you stop now!"

def main():
    p = argparse.ArgumentParser(); p.add_argument("--setup", action="store_true"); a = p.parse_args()
    if a.setup or not os.path.exists(CONFIG):
        return setup()
    cfg = load_config()
    print("Screen-time helper running. Checking the camera every", cfg["check_every_seconds"], "seconds.")
    day, daily, session_start, last_screen, last_warn, what, warned_daily = None, 0.0, None, None, None, None, False
    step = cfg["check_every_seconds"] / 60
    while True:
        now = datetime.datetime.now()
        if now.date() != day:
            day, daily, warned_daily = now.date(), 0.0, False
        if not in_window(cfg["active_hours"], now):
            time.sleep(cfg["check_every_seconds"]); continue
        try:
            seen = look(cfg, snapshot(cfg))
        except Exception as e:
            print(time.strftime("%H:%M"), "check failed:", e); time.sleep(cfg["check_every_seconds"]); continue
        act = str(seen.get("activity", "other")).lower()
        if seen.get("confidence") == "low" and act in SCREEN:
            act = "unsure"                                  # don't count unclear pictures
        with open(LOG, "a") as f:
            f.write(json.dumps({"time": now.isoformat(timespec="seconds"), **seen}) + "\n")
        if act in SCREEN:
            if session_start is None or (last_screen and (now - last_screen).total_seconds() > cfg["break_minutes"] * 60):
                session_start, last_warn = now, None
            last_screen, what = now, act
            daily += step
        mins = int((last_screen - session_start).total_seconds() / 60) if session_start and last_screen else 0
        print(time.strftime("%H:%M"), f"{act:8} session {mins} min, today {int(daily)} min")
        quiet = in_window(cfg["quiet_hours"], now)
        if act in SCREEN and not quiet:
            if daily >= cfg["daily_limit_minutes"] and not warned_daily:
                say(cfg, DAILY.format(m=int(daily))); warned_daily, last_warn = True, now
                tell_parent(cfg, f"Screen time: daily limit reached ({int(daily)} min today).")
            elif mins >= cfg["session_limit_minutes"]:
                if last_warn is None:
                    say(cfg, random.choice(FIRST).format(what=WHAT[what], m=mins)); last_warn = now
                    tell_parent(cfg, f"Screen time: {mins} min of {WHAT[what]} - reminded the kids.")
                elif (now - last_warn).total_seconds() >= cfg["repeat_every_minutes"] * 60:
                    say(cfg, random.choice(AGAIN).format(what=WHAT[what])); last_warn = now
                    tell_parent(cfg, f"Screen time: still {WHAT[what]} after {mins} min - reminded again.")
        time.sleep(cfg["check_every_seconds"])

if __name__ == "__main__":
    main()
