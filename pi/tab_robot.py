# Talking robot that uses the Samsung Tab for face, microphone, speaker and camera.
# The Pi does the hearing (Whisper), the voice (edge-tts) and talks to the AI on the PC.
#   run:  ~/robot/venv/bin/python ~/honglim-bot/pi/tab_robot.py
#   Tab:  open http://<pi-ip>:8081 in Chrome (see the setup notes for the one-time Chrome flag)
import base64, io, json, os, re, subprocess, threading, time, urllib.request, uuid, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
from faster_whisper import WhisperModel

# ---------- settings ----------
API = "https://honglim-pc.tail9a44c6.ts.net/v1/chat/completions"
MODEL = "qwen/qwen3-vl-8b"          # one model for chatting and seeing
VOICE = "en-US-AnaNeural"
PORT = 8081
ALLOWED_ORIGINS = {"https://chousince.github.io"}   # the GitHub Pages copy of the robot page
HOME = os.path.expanduser("~/robot")
AUDIO_DIR = "/tmp/tabrobot"
SYSTEM = ("You are Honglim Bot, a cheerful, kind robot friend for children. Reply in 1 or 2 short, simple sentences. "
          "Be playful and encouraging. Never use emojis. Keep everything suitable for young children.")
LOOK = re.compile(r"\b(see|look|camera|holding|picture|photo|show|in front|wearing|doing|what is this|who is|danc\w*|watch me)\b", re.I)
MOVING = re.compile(r"danc|moving|watch me|move", re.I)
NOISE = {"thank you", "thanks", "thanks for watching", "thank you for watching", "you", "bye bye", "uh", "um", "hmm", ""}

os.makedirs(AUDIO_DIR, exist_ok=True)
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

def hear(wav_bytes):
    segs = ears.transcribe(to_float16k(wav_bytes), beam_size=1, vad_filter=True, language="en")[0]
    text = " ".join(s.text for s in segs).strip()
    return "" if text.strip(" .!?,").lower() in NOISE else text

def ask(messages, max_tokens=300):
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens}
    req = urllib.request.Request(API, json.dumps(body).encode(), {"Content-Type": "application/json"})
    out = json.load(urllib.request.urlopen(req, timeout=180))["choices"][0]["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()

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

def chat(text):
    with LOCK:
        history.append({"role": "user", "content": text + " /no_think"})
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
        if self.path.startswith("/audio/"):
            name = os.path.basename(self.path.split("?")[0])
            p = os.path.join(AUDIO_DIR, name)
            if re.fullmatch(r"[0-9a-f]{12}\.(mp3|wav)", name) and os.path.exists(p):
                return self.send(200, open(p, "rb").read(), "audio/mpeg" if name.endswith("mp3") else "audio/wav")
            return self.send(404, {"error": "no audio"})
        return self.send(200, page().encode(), "text/html; charset=utf-8")
    def do_POST(self):
        try:
            if self.path == "/talk":
                text = hear(self.body())
                if not text: return self.send(200, {"heard": ""})
                print("Child:", text)
                if LOOK.search(text):
                    shots = 4 if MOVING.search(text) else 1
                    return self.send(200, {"heard": text, "need_photo": shots, "reply": "Let me look.", "audio": speak("Let me look.")})
                reply = chat(text)
            elif self.path == "/look":
                d = json.loads(self.body() or b"{}")
                text, reply = d.get("text", "What do you see?"), look(d.get("text", "What do you see?"), d.get("images", [])[:4])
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
    print("Loading ears...")
    ears = WhisperModel("base", device="cpu", compute_type="int8")
    print(f"Robot ready: open http://<pi-ip>:{PORT} on the Tab and tap the screen")
    ThreadingHTTPServer(("0.0.0.0", PORT), Web).serve_forever()
