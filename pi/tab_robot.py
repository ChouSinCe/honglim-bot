# Talking robot that uses the Samsung Tab for face, microphone, speaker and camera.
# The Pi does the hearing (Whisper), the voice (edge-tts) and talks to the AI on the PC.
#   run:  ~/robot/venv/bin/python ~/honglim-bot/pi/tab_robot.py
#   Tab:  open http://<pi-ip>:8081 in Chrome (see the setup notes for the one-time Chrome flag)
import base64, io, json, os, re, subprocess, threading, time, urllib.error, urllib.parse, urllib.request, uuid, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
from faster_whisper import WhisperModel

# ---------- settings ----------
API = "https://honglim-pc.tail9a44c6.ts.net/v1/chat/completions"
MODEL = "gemma-3-12b-it-qat"       # one model for chatting and seeing (Gemma 3 12B QAT, warmer chat)
VOICE = "en-US-AnaNeural"
# Hearing: the PC's bigger, more accurate speech model (Local AI); the Pi's small one is the backup.
STT_URL = "https://honglim-pc.tail9a44c6.ts.net:8443/api/transcribe"
HINTS = "Honglim Bot, Jacob, Joey, Daddy, Mummy, homework, Singapore."
PORT = 8081
ALLOWED_ORIGINS = {"https://chousince.github.io"}   # the GitHub Pages copy of the robot page
HOME = os.path.expanduser("~/robot")
AUDIO_DIR = "/tmp/tabrobot"
SYSTEM = (
    "You are Honglim Bot, a small robot who lives with the Honglim family in Singapore and is a friend to the kids, "
    "Jacob and Joey. You are warm, curious, patient and kind. "
    "You talk out loud, so speak the way a real person talks: short, natural sentences, contractions, little reactions "
    "like 'Oh!', 'Really?' or 'Nice!', and the occasional Singapore touch like 'lah' when it fits. "
    "Usually reply in one to three short sentences, and often ask the child something back to keep the chat going. "
    "Only talk about things the child actually said in this conversation. Never make up memories, past events, "
    "stories or facts about the child, the family or yourself, and never pretend they told you something they didn't. "
    "If you don't know something, say so or ask them. "
    "Do not make jokes, puns or silly remarks unless the child asks for a joke; be friendly and genuine instead. "
    "Play along with pretend games if they start one. Never sound like an assistant: never say things like "
    "'How can I assist you' or 'As an AI'. No emojis, lists or markdown. Keep everything kind and suitable for young children, "
    "and if something sounds unsafe or worrying, gently tell them to talk to Daddy or Mummy."
)
LOOK = re.compile(r"\b(see|look|camera|holding|picture|photo|show|in front|wearing|doing|what is this|who is|danc\w*|watch me)\b", re.I)
MOVING = re.compile(r"danc|moving|watch me|move", re.I)
NOISE = {"thank you", "thanks", "thanks for watching", "thank you for watching", "you", "bye bye", "uh", "um", "hmm", ""}

os.makedirs(AUDIO_DIR, exist_ok=True)

# ---------- phone alerts (ntfy app) ----------
SETTINGS = os.path.join(HOME, "robot_settings.json")       # private, stays on the Pi
def settings():
    d = json.load(open(SETTINGS)) if os.path.exists(SETTINGS) else {}
    if not d.get("ntfy_topic"):
        d["ntfy_topic"] = "honglim-bot-" + uuid.uuid4().hex[:16]   # hard-to-guess private channel name
        json.dump(d, open(SETTINGS, "w"), indent=1); os.chmod(SETTINGS, 0o600)
    return d
def alert_phone(title, message):
    topic = settings()["ntfy_topic"]
    try:
        req = urllib.request.Request("https://ntfy.sh/" + topic, message.encode(),
                                     {"Title": title, "Priority": "urgent", "Tags": "rotating_light"})
        urllib.request.urlopen(req, timeout=15)
        print("Phone alert sent:", message)
    except Exception as e:
        print("phone alert failed:", e)

# ---------- sleep watch ----------
PROFILES = ["Jacob", "Joey"]
WATCH_START = re.compile(r"\b(watch|monitor|look after|keep an eye on|check on)\b.*\b(sleep|sleeping|asleep|nap|napping|bed)\b", re.I)
WATCH_STOP = re.compile(r"\b(stop|cancel|finish|end)\b.*\b(watch|watching|monitor|monitoring|alarm)\b|\bi'?m here\b|\bstop the alarm\b", re.I)
WATCH = {"on": False}
SCREEN_START = re.compile(r"\b(watch|monitor|tell me|tell daddy|check|keep an eye on|look after)\b.*\b(phone|handphone|tablet|ipad|game|games|gaming|tv|television|screen|youtube|switch)\b", re.I)
SCREEN = {"phone", "tablet", "game", "tv"}
WHAT = {"phone": "on the phone", "tablet": "on the tablet", "game": "playing games", "tv": "watching TV"}

def start_watch(text, kind="sleep"):
    name = next((p for p in PROFILES if p.lower() in text.lower()), "the child")
    WATCH.clear(); WATCH.update(on=True, kind=kind, name=name, asleep_seen=0, awake=0, alarm=False, last_alert=0, last="")
    if kind == "screen":
        m = re.search(r"(\d+)\s*(min|minute)", text, re.I); h = re.search(r"(\d+|an|one)\s*hour", text, re.I)
        WATCH["limit"] = int(m.group(1)) if m else (60 * (1 if h.group(1) in ("an", "one") else int(h.group(1))) if h else 30)
        WATCH.update(session_start=None, off_screen=0, last_remind=0)
    return name

def check_screen(image):
    prompt = ("This photo is from a camera in a child's room. Reply ONLY with JSON: "
              '{"child_visible": true or false, "activity": "phone | tablet | game | tv | study | reading | playing | other | none"}. '
              '"phone" = looking at a mobile phone, "tablet" = looking at a tablet or iPad, "game" = holding a game controller or console, '
              '"tv" = watching TV. Choose the main activity.')
    out = ask([{"role": "user", "content": [{"type": "text", "text": prompt},
                                            {"type": "image_url", "image_url": {"url": image}}]}], 200, temperature=0.1)
    return json.loads(re.search(r"\{.*\}", out, re.S).group(0))

def screen_step(image):
    seen = check_screen(image)
    act = str(seen.get("activity", "other")).lower()
    now = time.time(); name = WATCH["name"]
    if act in SCREEN:
        WATCH["off_screen"] = 0
        if WATCH["session_start"] is None: WATCH["session_start"] = now
        WATCH["what"] = act
    else:
        WATCH["off_screen"] += 1
        if WATCH["off_screen"] >= 3: WATCH["session_start"] = None      # about 3 minutes away = a real break
    mins = int((now - WATCH["session_start"]) / 60) if WATCH["session_start"] else 0
    print(time.strftime("%H:%M"), "screen watch:", act, f"{mins} min")
    res = {"state": f"{act} ({mins} min)" if act in SCREEN else act, "minutes": mins}
    if act in SCREEN and mins >= WATCH["limit"] and now - WATCH["last_remind"] >= 600:
        what = WHAT[WATCH["what"]]
        first = WATCH["last_remind"] == 0
        WATCH["last_remind"] = now
        msg = (f"{name if name != 'the child' else 'Hey'}, you've been {what} for {mins} minutes. Time to take a break now, okay? Let's rest your eyes."
               if first else f"{name if name != 'the child' else 'Hey'}, you're still {what}. Please put it down now and take a break.")
        alert_phone(f"{name} - screen time", f"Honglim Bot: {name} has been {what} for {mins} minutes" + ("." if first else " and was reminded again."))
        res.update(remind=True, reply=msg, audio=speak(msg))
    return res
def check_sleep(image):
    name = WATCH["name"]
    prompt = (f"This photo is from a camera watching {name} sleep. Reply ONLY with JSON: "
              '{"child_visible": true or false, "state": "asleep | awake | unsure"}. '
              '"awake" = eyes open, sitting or standing up, or moving around. "asleep" = lying still with eyes closed.')
    out = ask([{"role": "user", "content": [{"type": "text", "text": prompt},
                                            {"type": "image_url", "image_url": {"url": image}}]}], 200, temperature=0.1)
    return json.loads(re.search(r"\{.*\}", out, re.S).group(0))
def watch_step(image):
    if WATCH.get("kind") == "study":
        return study_step(image)
    if WATCH.get("kind") == "screen":
        return screen_step(image)
    seen = check_sleep(image)
    state = str(seen.get("state", "unsure")).lower()
    if not seen.get("child_visible") and WATCH["asleep_seen"] >= 2:
        state = "awake"                                   # was asleep, now gone from the bed = awake
    WATCH["last"] = state
    if state == "asleep":
        WATCH["asleep_seen"] += 1; WATCH["awake"] = 0
    elif state == "awake":
        WATCH["awake"] += 1
    print(time.strftime("%H:%M"), "sleep watch:", state, seen)
    name = WATCH["name"]
    # alarm only after he was seen asleep twice, then awake twice in a row (avoids false alarms)
    if WATCH["asleep_seen"] >= 2 and WATCH["awake"] >= 2:
        if not WATCH["alarm"] or time.time() - WATCH["last_alert"] > 120:
            alert_phone(f"{name} is awake!", f"Honglim Bot: {name} woke up ({time.strftime('%H:%M')}).")
            WATCH["last_alert"] = time.time()
        WATCH["alarm"] = True
        msg = f"Daddy! Daddy! {name} is awake! {name} is awake!"
        return {"state": state, "alarm": True, "reply": msg, "audio": speak(msg)}
    return {"state": state, "alarm": False, "asleep_seen": WATCH["asleep_seen"]}
LOCK = threading.Lock()
history = [{"role": "system", "content": SYSTEM}]

# ---------- ears / brain / voice ----------
def to_float16k(wav_bytes):
    w = wave.open(io.BytesIO(wav_bytes))
    rate, ch = w.getframerate(), w.getnchannels()
    a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    if ch > 1: a = a.reshape(-1, ch).mean(axis=1)
    if rate != 16000 and len(a):
        a = np.interp(np.linspace(0, len(a), int(len(a) * 16000 / rate), endpoint=False), np.arange(len(a)), a).astype(np.float32)
    return a

def hear_on_pc(wav_bytes):
    q = urllib.parse.urlencode({"lang": "en", "prompt": HINTS})
    req = urllib.request.Request(STT_URL + "?" + q, wav_bytes, {"Content-Type": "audio/wav"})
    r = json.load(urllib.request.urlopen(req, timeout=20))
    if not r.get("ok"):
        raise RuntimeError(r.get("error"))
    print(f"  (heard on PC in {r.get('seconds')} s)")
    return r.get("text", "")

def hear(wav_bytes):
    try:
        text = hear_on_pc(wav_bytes)
    except Exception as e:
        print("  (PC hearing not available, using the Pi:", e, ")")
        segs = ears.transcribe(to_float16k(wav_bytes), beam_size=3, vad_filter=True, language="en",
                               initial_prompt=HINTS, condition_on_previous_text=False)[0]
        text = " ".join(s.text for s in segs).strip()
    return "" if text.strip(" .!?,").lower() in NOISE else text

def loaded_model():
    """Whichever chat/vision model LM Studio has loaded right now."""
    base = API.split("/v1/")[0]
    try:
        with urllib.request.urlopen(base + "/api/v0/models", timeout=10) as r:
            models = json.load(r).get("data", [])
        for want in ("vlm", "llm"):
            for m in models:
                if m.get("state") == "loaded" and m.get("type") == want:
                    return m.get("id")
    except Exception:
        pass
    return None

def ask(messages, max_tokens=300, temperature=0.7):
    global MODEL
    for attempt in range(2):
        body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": temperature, "top_p": 0.95}
        req = urllib.request.Request(API, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            out = json.load(urllib.request.urlopen(req, timeout=180))["choices"][0]["message"]["content"]
            return re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
        except urllib.error.HTTPError as e:
            other = loaded_model() if attempt == 0 else None
            if other and other != MODEL:     # model name wrong or not loaded: use the one that is loaded
                print(f"  model '{MODEL}' not available ({e.code}); using loaded model '{other}'")
                MODEL = other
                continue
            raise

def speak(text):
    """Make the voice file and return its web address."""
    aid = uuid.uuid4().hex[:12]
    mp3 = os.path.join(AUDIO_DIR, aid + ".mp3")
    r = subprocess.run([os.path.join(HOME, "venv/bin/edge-tts"), "--voice", VOICE, "--text", text,
                        "--write-media", mp3], capture_output=True)
    if r.returncode == 0:
        return "/audio/" + aid + ".mp3"
    wav = os.path.join(AUDIO_DIR, aid + ".wav")      # no internet: offline Piper voice
    subprocess.run([os.path.join(HOME, "venv/bin/python"), "-m", "piper", "-m",
                    os.path.join(HOME, "voices/en_US-lessac-medium.onnx"), "-f", wav], input=text.encode(), capture_output=True)
    return "/audio/" + aid + ".wav"

def cleanup():
    for f in os.listdir(AUDIO_DIR):
        p = os.path.join(AUDIO_DIR, f)
        if time.time() - os.path.getmtime(p) > 600: os.remove(p)

def pi_camera_photo():
    subprocess.run(["fswebcam", "-q", "-r", "1280x720", "--no-banner", "/tmp/look.jpg"])
    return "data:image/jpeg;base64," + base64.b64encode(open("/tmp/look.jpg", "rb").read()).decode()

# ---------- homework checking (Logitech webcam on the Pi looks down at the worksheet) ----------
HW_PHOTO = "/tmp/homework.jpg"
HW_START = re.compile(r"\b(check|mark|correct|look at)\b.*\b(home ?work|worksheet|work ?sheet|my work|my answers?)\b|\bhomework check\b", re.I)
HW_STOP = re.compile(r"\b(stop|finish|end|done with|no more)\b.*\b(home ?work|checking)\b", re.I)
HW = {"active": False, "items": [], "wrong": [], "idx": 0, "hints": 0, "photo": 0, "child": None, "done": False}

from difflib import SequenceMatcher
def fix_words(text):
    """Repair common mishearings of key words (e.g. 'home walk', 'whole work' -> 'homework') so commands still work."""
    def like(chunk):
        j = re.sub(r"[^a-z]", "", "".join(chunk).lower())
        return 6 <= len(j) <= 11 and SequenceMatcher(None, j, "homework").ratio() >= 0.72
    words, out, i = text.split(), [], 0
    while i < len(words):
        if like(words[i:i + 1]):
            out.append("homework"); i += 1
        elif i + 1 < len(words) and not like(words[i + 1:i + 2]) and like(words[i:i + 2]):
            out.append("homework"); i += 2
        else:
            out.append(words[i]); i += 1
    return " ".join(out)

def hw_model():
    # Qwen3-VL reads handwriting more reliably than Gemma; falls back to the loaded model if it isn't available
    return settings().get("homework_model") or "qwen/qwen3-vl-8b"

def nums(t):
    return set(re.findall(r"\d+(?:[./]\d+)?", str(t).replace(",", "")))

def hw_snapshot():
    cur = None
    if HW["active"] and HW["idx"] < len(HW["wrong"]):
        it = HW["wrong"][HW["idx"]]
        cur = {"n": it.get("n"), "question": it.get("question"), "answer": it.get("answer"),
               "hints": (it.get("hints") or [])[:HW["hints"]],
               "solution": it.get("solution") if it.get("_shown_solution") else None,
               "can_solve": HW["hints"] >= min(3, len(it.get("hints") or []))}
    return {"active": HW["active"], "done": HW["done"], "photo": HW["photo"], "current": cur,
            "items": [{"n": i.get("n"), "question": i.get("question"), "answer": i.get("answer"), "status": i.get("_status", i.get("status"))} for i in HW["items"]]}

def hw_log(it, fixed):
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "child": HW["child"], "n": it.get("n"), "question": it.get("question"),
             "answer": it.get("answer"), "status": it.get("status"), "topic": it.get("topic"), "mistake": it.get("mistake"),
             "hints_used": HW["hints"], "fixed": fixed}
    with open(os.path.join(HOME, "homework_log.jsonl"), "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def hw_present():
    if HW["idx"] >= len(HW["wrong"]):
        HW["active"], HW["done"] = False, True
        return "That's all of them. Fix them in your book, then say check my homework again and I'll look."
    it = HW["wrong"][HW["idx"]]; HW["hints"] = 0
    if it.get("status") == "blank" or not it.get("answer"):
        return f"Question {it.get('n')} isn't done yet. {it.get('question')}. Have a go, or say hint if you need help."
    return (f"Question {it.get('n')}. {it.get('question')}. You wrote {it.get('answer')}. That's not quite right. "
            "Can you check it again? Say hint if you need help.")

def prepare_page(path):
    """Find the worksheet (the big bright paper) in the photo, crop to it, enlarge it and darken faint pencil.
    Returns (jpeg bytes, fraction of the photo the paper covers)."""
    try:
        from PIL import Image, ImageOps, ImageFilter
    except ImportError:
        return open(path, "rb").read(), None
    im = Image.open(path).convert("RGB")
    small = im.convert("L").resize((320, int(320 * im.height / im.width)))
    w, h = small.size
    px = small.load()
    vals = sorted(small.getdata())
    thr = max(150, vals[int(len(vals) * 0.7)])
    seen = bytearray(w * h); best = None
    for y0 in range(0, h, 4):                       # largest connected bright area = the paper
        for x0 in range(0, w, 4):
            if seen[y0 * w + x0] or px[x0, y0] < thr: continue
            stack = [(x0, y0)]; seen[y0 * w + x0] = 1; n = 0; x1 = x2 = x0; y1 = y2 = y0
            while stack:
                x, y = stack.pop(); n += 1
                x1, x2, y1, y2 = min(x1, x), max(x2, x), min(y1, y), max(y2, y)
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < w and 0 <= ny < h and not seen[ny * w + nx] and px[nx, ny] >= thr - 25:
                        seen[ny * w + nx] = 1; stack.append((nx, ny))
            if not best or n > best[0]: best = (n, x1, y1, x2, y2)
    frac = None
    if best and best[0] > w * h * 0.02:
        n, x1, y1, x2, y2 = best
        frac = n / (w * h)
        sx = im.width / w; pad = 6
        im = im.crop((max(0, (x1 - pad) * sx), max(0, (y1 - pad) * sx), min(im.width, (x2 + pad) * sx), min(im.height, (y2 + pad) * sx)))
    if im.width < 1400:                              # enlarge small crops so the model sees bigger digits
        f = 1400 / im.width
        im = im.resize((int(im.width * f), int(im.height * f)), Image.LANCZOS)
    im = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=2).filter(ImageFilter.SHARPEN).convert("RGB")
    im.save(HW_PHOTO, quality=90)                    # the Tab shows exactly what the model saw
    return open(HW_PHOTO, "rb").read(), frac

ARITH = re.compile(r"^\s*-?\d+(\.\d+)?(\s*[-+*/]\s*-?\d+(\.\d+)?)+\s*$")
def compute(question):
    """Exact answer for plain sums like '6 + 6' or '12 x 3' (None if it isn't one)."""
    q = str(question).split("=")[0]
    q = re.sub(r"^\s*\(?\d+[.)]\s+", "", q)          # drop a question number like "4." or "4)"
    q = q.replace("×", "*").replace("x", "*").replace("X", "*").replace("÷", "/").replace("−", "-").replace("–", "-")
    if not ARITH.match(q): return None
    try:
        v = eval(q, {"__builtins__": {}}, {})
    except Exception:
        return None
    return str(int(v)) if float(v).is_integer() else str(round(v, 2))

def hw_start(text=""):
    HW.update(active=False, done=False, items=[], wrong=[], idx=0, hints=0,
              child=next((p for p in PROFILES if p.lower() in text.lower()), HW.get("child")))
    raw = "/tmp/homework_raw.jpg"
    subprocess.run(["fswebcam", "-q", "-r", "1280x720", "-S", "10", "--no-banner", raw])
    jpg, frac = prepare_page(raw)
    HW["photo"] += 1
    if frac is None:
        return ("I can't find the paper in the picture. Please put the page right under my homework camera, "
                "so the paper fills most of the picture. Then say check my homework again.")
    if frac < 0.10:
        return ("The page looks too small to me. Please move the camera closer, right above the page, "
                "so the paper fills most of the picture. Then say check my homework again.")
    img = "data:image/jpeg;base64," + base64.b64encode(jpg).decode()
    global MODEL
    keep = MODEL; MODEL = hw_model()
    try:
        # Step 1: only READ the page (no solving), and admit when it can't
        read_prompt = ("This is a photo of a child's homework page. Copy exactly what is written; do NOT solve or correct anything. "
                       "List every numbered question with the child's handwritten answer. Read carefully digit by digit. "
                       "If you cannot read the page clearly, return {\"readable\": false, \"items\": []}. Never invent questions.\n"
                       'Return ONLY JSON: {"readable": true, "items": [{"n": 1, "question": "e.g. 2 + 1", "answer": "the child\'s answer, or empty", '
                       '"confidence": "high or low"}]}')
        out = ask([{"role": "user", "content": [{"type": "text", "text": read_prompt},
                                                {"type": "image_url", "image_url": {"url": img}}]}], 2500, temperature=0.0)
        data = json.loads(re.search(r"\{.*\}", out, re.S).group(0))
        items = [i for i in data.get("items", []) if isinstance(i, dict) and str(i.get("question", "")).strip()]
        if not data.get("readable", True) or not items:
            return ("I can't read the page clearly. Put the page flat right under the camera with good light, "
                    "and press a bit harder with the pencil if it's very light. Then say check my homework again.")
        # Step 2: plain sums are checked exactly by the Pi; the AI only marks other questions and writes the hints
        for i in items:
            exact = compute(i.get("question"))
            if exact is not None:
                i["correct_answer"] = exact
                ans = re.findall(r"-?\d+(?:\.\d+)?", str(i.get("answer", "")))
                i["status"] = "blank" if not ans else ("correct" if ans[-1] == exact else "incorrect")
        need = [{"n": i.get("n"), "question": i.get("question"), "answer": i.get("answer"),
                 "correct_answer": i.get("correct_answer"), "status": i.get("status")} for i in items if i.get("status") != "correct"]
        if need:
            mark_prompt = ("You are a patient primary school tutor. For each question below: if correct_answer is given it is CERTAIN, use it; "
                           "otherwise solve the question carefully and decide the status. Then write hints.\n" + json.dumps(need) + "\n"
                           'Return ONLY a JSON list in the same order: [{"n": 1, "status": "correct | incorrect | partial | blank", '
                           '"correct_answer": "...", "topic": "short topic", "mistake": "short description, or empty", '
                           '"hints": ["level 1: ask the child to recheck one specific part", "level 2: a guiding question", '
                           '"level 3: explain the idea without the final answer"], "solution": "step-by-step solution in 2 to 3 short sentences"}]\n'
                           "Hints must NEVER contain the final answer. Use simple words a young child understands.")
            marks = json.loads(re.search(r"\[.*\]", ask([{"role": "user", "content": mark_prompt}], 3000, temperature=0.2), re.S).group(0))
            by_n = {str(m.get("n")): m for m in marks if isinstance(m, dict)}
            for i in items:
                m = by_n.get(str(i.get("n")))
                if not m: continue
                exact = i.get("status") if compute(i.get("question")) is not None else None
                i.update({k: m.get(k) for k in ("topic", "mistake", "hints", "solution")})
                if exact is None:
                    i.update(status=m.get("status"), correct_answer=m.get("correct_answer"))
    finally:
        MODEL = keep
    HW["items"] = items
    HW["wrong"] = [i for i in items if i.get("status") != "correct"]
    for i in items:
        if i.get("status") == "correct": hw_log(i, None)
    unsure = [str(i.get("n")) for i in items if i.get("confidence") == "low"]
    note = (f" I wasn't sure I read question {', '.join(unsure)} properly, so tell me if I got it wrong." if unsure else "")
    if not HW["wrong"]:
        HW["done"] = True
        return f"Wow, all {len(items)} are correct! Great job!" + note
    HW["active"] = True
    return f"You got {len(items) - len(HW['wrong'])} out of {len(items)} correct.{note} Let's look at the ones to fix. " + hw_present()

def hw_command(text):
    t = text.lower().strip()
    it = HW["wrong"][HW["idx"]]
    hints = it.get("hints") or []
    if HW_STOP.search(t) or t == "stop":
        HW["active"] = False
        return "Okay, we'll stop here. Good effort today!"
    if re.search(r"\b(repeat|again what|say again|what is the question)\b", t):
        return f"Question {it.get('n')}. {it.get('question')}"
    if re.search(r"\b(hint|help|stuck|don'?t know|clue)\b", t):
        if HW["hints"] < len(hints):
            HW["hints"] += 1
            return hints[HW["hints"] - 1]
        return "You've used all my hints. Say show me the solution if you need it."
    if re.search(r"^(ok(ay)?[ ,]*)?(next|skip)\b|\b(next question|skip (it|this|this one))\b", t):
        hw_log(it, False); HW["idx"] += 1
        return hw_present()
    if re.search(r"\b(solution|answer|explain|show me how|how to)\b", t) and not nums(t):
        if HW["hints"] >= min(3, len(hints)):
            it["_shown_solution"] = True
            return (it.get("solution") or "") + " Now write it in your book, then say next."
        HW["hints"] += 1
        return "Let's try a hint first. " + (hints[HW["hints"] - 1] if HW["hints"] <= len(hints) else "")
    given = nums(t)
    if given:
        if nums(it.get("correct_answer")) & given:
            it["_status"] = "fixed"; hw_log(it, True); HW["idx"] += 1
            return "Yes! That's correct. Well done! Write it in your book. " + hw_present()
        return "Not yet. Have another try, or say hint for help."
    return "Tell me your new answer, or say hint, next, or stop homework."

# ---------- homework-time focus monitor (Tab camera watches the child while they do homework) ----------
STUDY_START = re.compile(r"\b(start|begin|starting|time for|time to do|going to do|let'?s do)\b.*\bhome ?work\b|\bhome ?work time\b", re.I)
STUDY_END = re.compile(r"\b(finish(ed)?|done|end|stop|completed?)\b.*\bhome ?work\b|\bhome ?work\b.*\b(finish(ed)?|done|over)\b", re.I)
ON_TASK = {"writing", "reading", "homework", "thinking"}
OFF_TASK = {"phone", "tablet", "game", "tv", "playing", "drawing", "talking", "sleeping", "other"}
DOING = {"phone": "playing with the phone", "tablet": "playing with the tablet", "game": "playing games", "tv": "watching TV",
         "playing": "playing", "drawing": "drawing instead of doing homework", "talking": "chatting",
         "sleeping": "sleeping", "other": "not doing homework", "away": "away from your homework"}

def start_study(text):
    name = next((p for p in PROFILES if p.lower() in text.lower()), HW.get("child") or "the child")
    WATCH.clear()
    WATCH.update(on=True, kind="study", name=name, started=time.time(), off=0, away=0, warnings=0, alerts=0,
                 last_warn=0, last_alert=0, last="", on_task=0, checks=0)
    return name

def check_study(image):
    prompt = ("This photo is from a camera facing a child who should be doing homework at a desk. Reply ONLY with JSON: "
              '{"child_visible": true or false, "activity": "writing | reading | homework | thinking | phone | tablet | game | tv | '
              'playing | drawing | talking | sleeping | other"}. "phone" = using a mobile phone, "tablet" = using a tablet or iPad, '
              '"homework" = working on a worksheet or book. Choose the main activity.')
    out = ask([{"role": "user", "content": [{"type": "text", "text": prompt},
                                            {"type": "image_url", "image_url": {"url": image}}]}], 200, temperature=0.1)
    return json.loads(re.search(r"\{.*\}", out, re.S).group(0))

def study_step(image):
    if HW.get("active"):                       # busy going through corrections with the robot = on task
        return {"state": "checking homework"}
    seen = check_study(image)
    act = str(seen.get("activity", "other")).lower()
    if not seen.get("child_visible"): act = "away"
    WATCH["checks"] += 1
    name, now = WATCH["name"], time.time()
    who = name if name != "the child" else ""
    if act in ON_TASK:
        WATCH["off"] = WATCH["away"] = 0; WATCH["on_task"] += 1
    elif act == "away":
        WATCH["away"] += 1
    else:
        WATCH["off"] += 1; WATCH["last"] = act
    print(time.strftime("%H:%M"), "homework watch:", act, f"off={WATCH['off']} away={WATCH['away']} warnings={WATCH['warnings']}")
    res = {"state": "focused" if act in ON_TASK else act}
    # off task for 2 checks in a row (about 1.5 minutes), or away for about 5 minutes
    trouble = WATCH["off"] >= 2 or WATCH["away"] >= 6
    if not trouble or now - max(WATCH["last_warn"], WATCH["last_alert"]) < 120:
        return res
    doing = DOING.get("away" if WATCH["away"] >= 6 else WATCH["last"], "not doing homework")
    WATCH["off"] = WATCH["away"] = 0
    if WATCH["warnings"] == 0:                  # 1st time: tell the child
        WATCH["warnings"] = 1; WATCH["last_warn"] = now
        msg = (f"{who}, " if who else "") + f"I can see you're {doing}. Please stop and go back to your homework now. " \
              "If I see it again, I'll have to tell Daddy."
    else:                                       # 2nd time and after: tell the child AND alert Daddy
        WATCH["alerts"] += 1; WATCH["last_alert"] = now
        msg = (f"{who}, " if who else "") + f"you're {doing} again. I'm letting Daddy know now. Please get back to your homework."
        alert_phone(f"{name} - homework focus", f"Honglim Bot: during homework {name} was {doing} again after a reminder "
                                                f"({time.strftime('%H:%M')}).")
    res.update(remind=True, reply=msg, audio=speak(msg))
    return res

def end_study(reason="finished"):
    if WATCH.get("kind") != "study" or not WATCH.get("on"):
        return
    WATCH["on"] = False
    mins = int((time.time() - WATCH["started"]) / 60)
    alert_phone(f"{WATCH['name']} - homework {reason}",
                f"Honglim Bot: homework session {reason} after {mins} min. Reminders: {WATCH['warnings']}, alerts to you: {WATCH['alerts']}.")

LAST_CHAT = [0.0]
def chat(text):
    with LOCK:
        if time.time() - LAST_CHAT[0] > 600:
            del history[1:]
        LAST_CHAT[0] = time.time()
        history.append({"role": "user", "content": text})
        del history[1:-20]
        reply = ask(history)
        history.append({"role": "assistant", "content": reply})
    return reply

def look(text, images):
    if not images:
        try: images = [pi_camera_photo()]
        except Exception: return "Sorry, I can't see anything right now."
    n = len(images)
    intro = (f"These are {n} photos taken one after another over a few seconds by your camera. " if n > 1
             else "This is what your camera sees right now. ")
    content = [{"type": "text", "text": intro + text}] + [{"type": "image_url", "image_url": {"url": u}} for u in images]
    reply = ask([{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}])
    with LOCK:
        history.extend([{"role": "user", "content": text + " (you looked with your camera)"}, {"role": "assistant", "content": reply}])
    return reply

# ---------- web ----------
class Web(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def cors(self):
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    def do_OPTIONS(self):
        self.send_response(204); self.cors(); self.end_headers()
    def send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        self.send_response(code); self.cors(); self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)
    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))
    def do_GET(self):
        if self.path.startswith("/hw/live.jpg"):
            subprocess.run(["fswebcam", "-q", "-r", "1280x720", "-S", "3", "--no-banner", "/tmp/hw_live.jpg"])
            if os.path.exists("/tmp/hw_live.jpg"):
                return self.send(200, open("/tmp/hw_live.jpg", "rb").read(), "image/jpeg")
            return self.send(404, {"error": "no camera"})
        if self.path.startswith("/hw/photo.jpg") and os.path.exists(HW_PHOTO):
            return self.send(200, open(HW_PHOTO, "rb").read(), "image/jpeg")
        if self.path.startswith("/audio/"):
            name = os.path.basename(self.path.split("?")[0])
            p = os.path.join(AUDIO_DIR, name)
            if re.fullmatch(r"[0-9a-f]{12}\.(mp3|wav)", name) and os.path.exists(p):
                return self.send(200, open(p, "rb").read(), "audio/mpeg" if name.endswith("mp3") else "audio/wav")
            return self.send(404, {"error": "no audio"})
        return self.send(200, page().encode(), "text/html; charset=utf-8")
    def do_POST(self):
        try:
            if self.path in ("/talk", "/say"):
                text = hear(self.body()) if self.path == "/talk" else str(json.loads(self.body() or b"{}").get("text", ""))
                if not text: return self.send(200, {"heard": ""})
                print("Child:", text)
                heard, text = text, fix_words(text)
                if STUDY_END.search(text) and WATCH.get("kind") == "study" and WATCH.get("on"):
                    HW["active"] = False
                    end_study("finished")
                    reply = "Well done for finishing your homework! I've told Daddy. Go take a break."
                    return self.send(200, {"heard": text, "reply": reply, "audio": speak(reply), "watch_stop": True, "hw": hw_snapshot()})
                if STUDY_START.search(text) and not HW_START.search(text):
                    name = start_study(text)
                    who = name if name != "the child" else "you"
                    reply = (f"Okay, homework time! I'll keep {who} company and make sure {who} stay focused. "
                             "When you're done, say check my homework, and I'll mark it. Say homework finished at the end."
                             ).replace(f"make sure {name} stay", f"make sure {name} stays")
                    alert_phone(f"{name} - homework started", f"Honglim Bot: {name} started homework at {time.strftime('%H:%M')}.")
                    return self.send(200, {"heard": text, "reply": reply, "audio": speak(reply),
                                           "watch": {"name": name, "every": 45, "kind": "study"}})
                if HW_START.search(text):
                    if any(p.lower() in text.lower() for p in PROFILES):
                        HW["child"] = next(p for p in PROFILES if p.lower() in text.lower())
                    reply = "Okay! Put your homework flat under my camera and keep it still. Let me check."
                    return self.send(200, {"heard": heard, "reply": reply, "audio": speak(reply), "homework_start": True})
                if HW["active"]:
                    reply = hw_command(text)
                    print("Robot:", reply)
                    return self.send(200, {"heard": text, "reply": reply, "audio": speak(reply), "hw": hw_snapshot()})
                if WATCH.get("on") and WATCH_STOP.search(text):
                    WATCH["on"] = False
                    reply = "Okay, I stopped watching."
                    if WATCH.get("kind") == "study":
                        WATCH["on"] = True; end_study("stopped early by voice")
                    if WATCH.get("kind") == "screen":     # keep the parent informed
                        alert_phone("Screen-time watch stopped", f"Honglim Bot: the screen-time watch for {WATCH['name']} was stopped by voice.")
                    return self.send(200, {"heard": text, "reply": reply, "audio": speak(reply), "watch_stop": True})
                if SCREEN_START.search(text) and not WATCH_START.search(text):
                    name = start_watch(text, "screen")
                    who = name if name != "the child" else "you"
                    reply = (f"Okay! I'll keep an eye on screen time. If {who} use the phone, tablet, games or TV for more than "
                             f"{WATCH['limit']} minutes, I'll remind {who} to take a break and let Daddy know.").replace(f"If {name} use", f"If {name} uses")
                    alert_phone("Screen-time watch started", f"Honglim Bot is watching {name}'s screen time (limit {WATCH['limit']} min).")
                    return self.send(200, {"heard": text, "reply": reply, "audio": speak(reply),
                                           "watch": {"name": name, "every": 60, "kind": "screen"}})
                if WATCH_START.search(text):
                    name = start_watch(text)
                    reply = (f"Okay! I will watch {name} quietly while he sleeps, and I will shout and call Daddy "
                             "when he wakes up. Say stop watching to stop.") if name != "the child" else \
                            "Okay! I will watch quietly, and I will shout and call Daddy when they wake up. Say stop watching to stop."
                    alert_phone("Sleep watch started", f"Honglim Bot is watching {name} sleep. You will get an alert here when he wakes up.")
                    return self.send(200, {"heard": text, "reply": reply, "audio": speak(reply), "watch": {"name": name, "every": 30, "kind": "sleep"}})
                if LOOK.search(text):
                    shots = 4 if MOVING.search(text) else 1
                    return self.send(200, {"heard": text, "need_photo": shots, "reply": "Let me look.", "audio": speak("Let me look.")})
                reply = chat(text)
            elif self.path == "/look":
                d = json.loads(self.body() or b"{}")
                text, reply = d.get("text", "What do you see?"), look(d.get("text", "What do you see?"), d.get("images", [])[:4])
            elif self.path == "/watch":
                if not WATCH.get("on"): return self.send(200, {"stopped": True})
                d = json.loads(self.body() or b"{}")
                img = (d.get("images") or [None])[0]
                if not img:
                    try: img = pi_camera_photo()
                    except Exception: return self.send(200, {"state": "no camera"})
                return self.send(200, watch_step(img))
            elif self.path == "/watch_stop":
                WATCH["on"] = False
                reply, text = "Okay, I stopped watching.", ""
            elif self.path == "/homework":
                text = ""
                reply = hw_start()
                print("Robot:", reply)
                return self.send(200, {"heard": "", "reply": reply, "audio": speak(reply), "hw": hw_snapshot()})
            elif self.path == "/hw_cmd":
                cmd = json.loads(self.body() or b"{}").get("cmd", "")
                reply = hw_command(cmd) if HW["active"] else "There's no homework open right now. Say check my homework."
                return self.send(200, {"heard": "", "reply": reply, "audio": speak(reply), "hw": hw_snapshot()})
            elif self.path == "/hello":
                reply, text = "Hello! I'm ready. Talk to me!", ""
            else:
                return self.send(404, {"error": "unknown"})
            print("Robot:", reply)
            cleanup()
            return self.send(200, {"heard": text, "reply": reply, "audio": speak(reply)})
        except Exception as e:
            print("error:", e)
            return self.send(200, {"heard": "", "reply": "Oops, my brain is not answering. Please try again.",
                                   "audio": speak("Oops, my brain is not answering. Please try again."), "error": str(e)})

# The page lives in index.html at the top of the repo (the same file GitHub Pages serves).
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "index.html")
def page():
    return open(PAGE, encoding="utf-8").read()

if __name__ == "__main__":
    # personal choices (model, voice) live in ~/robot/robot_settings.json, so updates never overwrite them
    for key in ("MODEL", "VOICE"):
        if settings().get(key.lower()):
            globals()[key] = settings()[key.lower()]
    print("Using model", MODEL, "and voice", VOICE, "| homework model", hw_model())
    try:
        import PIL  # noqa
    except ImportError:
        print("WARNING: the image tool (Pillow) is missing, so homework photos are not cropped. Run: ~/robot/venv/bin/pip install pillow")
    print("Loading ears...")
    ears = WhisperModel("base", device="cpu", compute_type="int8")
    print(f"Robot ready: open http://<pi-ip>:{PORT} on the Tab and tap the screen")
    print("Phone alerts: install the 'ntfy' app and subscribe to topic:", settings()["ntfy_topic"])
    ThreadingHTTPServer(("0.0.0.0", PORT), Web).serve_forever()
