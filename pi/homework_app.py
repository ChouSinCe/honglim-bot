# Homework helper: voice + touchscreen (open http://honglim-pi.local:8080 on the tablet)
import base64, datetime, json, os, queue, re, subprocess, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
from faster_whisper import WhisperModel

# ---------- settings ----------
API = "https://honglim-pc.tail9a44c6.ts.net/v1/chat/completions"
MODEL = "qwen/qwen3-vl-8b"   # ONE vision model reads AND marks (no model swapping)
VOICE = "en-US-AnaNeural"
PROFILES = ["Jacob", "Joey"]
HINTS_BEFORE_SOLUTION = 3
PORT = 8080
HOME = os.path.expanduser("~/robot")
LOG = os.path.join(HOME, "homework_log.jsonl")
PHOTO = "/tmp/homework.jpg"

# ---------- shared state (what the screen shows) ----------
LOCK = threading.Lock()
CMDS = queue.Queue()
SPEAKING = threading.Event()
LAST_SPEAK_END = [0.0]
STATE = {}
def reset_state():
    with LOCK:
        STATE.clear()
        STATE.update(phase="profile", child=None, robot="", heard="", photo=0, questions=[],
                     score="", confirm=None, current=None, profiles=PROFILES)
def update(**kw):
    with LOCK: STATE.update(kw)
def set_q_status(n, status):
    with LOCK:
        for q in STATE["questions"]:
            if q["n"] == n: q["status"] = status

# ---------- voice out ----------
def say(text):
    print("Robot:", text)
    update(robot=text)
    SPEAKING.set()
    try:
        r = subprocess.run([os.path.join(HOME, "venv/bin/edge-tts"), "--voice", VOICE, "--text", text,
                            "--write-media", "/tmp/reply.mp3"], capture_output=True)
        if r.returncode == 0:
            subprocess.run(["mpg123", "-q", "/tmp/reply.mp3"])
        else:   # no internet: offline Piper voice
            subprocess.run([os.path.join(HOME, "venv/bin/python"), "-m", "piper", "-m",
                            os.path.join(HOME, "voices/en_US-lessac-medium.onnx"), "-f", "/tmp/reply.wav"],
                           input=text.encode(), capture_output=True)
            subprocess.run(["pw-play", "/tmp/reply.wav"])
        time.sleep(0.2)
    finally:
        LAST_SPEAK_END[0] = time.time()
        SPEAKING.clear()

# ---------- voice in ----------
cards = subprocess.run(["arecord", "-l"], capture_output=True, text=True).stdout
MIC = "plughw:%s,0" % re.search(r"card (\d+): .*(USB|C270|Webcam)", cards, re.I).group(1)
REC = ["arecord", "-q", "-D", MIC, "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"]
def rms(f): return float(np.sqrt(np.mean(f.astype(np.float32) ** 2))) if len(f) else 0.0
def listen():
    p = subprocess.Popen(REC, stdout=subprocess.PIPE)
    pre, buf, loud, quiet = [], [], 0, 0
    try:
        while True:
            f = np.frombuffer(p.stdout.read(960), np.int16)
            if not buf:
                pre = (pre + [f])[-10:]
                loud = loud + 1 if rms(f) > THR else 0
                if loud >= 3: buf = pre[:]
            else:
                buf.append(f)
                quiet = quiet + 1 if rms(f) < THR else 0
                if quiet >= 18 or len(buf) > 500: break
    finally:
        p.kill()
    return np.concatenate(buf).astype(np.float32) / 32768

def to_command(t):
    t = t.lower()
    for p in PROFILES:
        if p.lower() in t: return "profile:" + p
    if re.search(r"\d", t): return "say:" + t
    for words, cmd in [(["check", "mark"], "check"), (["hint", "help", "stuck", "don't know"], "hint"),
                       (["solution", "explain", "show me how"], "solution"), (["next", "skip"], "next"),
                       (["repeat", "say again"], "repeat"), (["bye", "finish", "stop"], "bye")]:
        if any(w in t for w in words): return cmd
    if re.search(r"\b(yes|yeah|yep|correct|right)\b", t): return "yes"
    if re.search(r"\b(no|nope|wrong)\b", t): return "no"
    return "say:" + t

NOISE = {"thank you", "thanks", "thanks for watching", "thank you for watching", "you", "bye bye",
         "subtitles by the amara.org community", "uh", "um", "hmm", ""}

last_nudge = [0.0]
def nudge(text):
    """Gently repeat what the robot is waiting for, at most every 15 seconds."""
    if time.time() - last_nudge[0] > 15:
        last_nudge[0] = time.time(); say(text)

def voice_loop():
    while True:
        while SPEAKING.is_set(): time.sleep(0.1)
        t0 = time.time()
        audio = listen()
        if SPEAKING.is_set() or LAST_SPEAK_END[0] > t0: continue      # it heard its own voice
        text = " ".join(s.text for s in ears.transcribe(audio, beam_size=1, vad_filter=True, language="en")[0]).strip()
        if text and text.strip(" .!?,").lower() not in NOISE:
            print("Child:", text); update(heard=text); CMDS.put(to_command(text))

def flush():
    while not CMDS.empty(): CMDS.get_nowait()
def wait_cmd(*allowed):
    while True:
        c = CMDS.get()
        if not allowed or any(c == a or (a.endswith(":") and c.startswith(a)) for a in allowed): return c

# ---------- brain ----------
def ask(model, messages, max_tokens=1500):
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2}
    req = urllib.request.Request(API, json.dumps(body).encode(), {"Content-Type": "application/json"})
    out = json.load(urllib.request.urlopen(req, timeout=600))["choices"][0]["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
def get_json(text):
    return json.loads(re.search(r"[\[{].*[\]}]", text, re.S).group(0))

def read_and_mark():
    subprocess.run(["fswebcam", "-q", "-r", "1280x720", "-S", "10", "--no-banner", PHOTO])
    with LOCK: STATE["photo"] += 1
    img = base64.b64encode(open(PHOTO, "rb").read()).decode()
    prompt = ("This is a photo of a primary school child's maths homework. For EVERY question on the page: "
              "1) read the question and the child's handwritten answer exactly as written, "
              "2) solve the question yourself carefully, 3) compare. Do not guess unreadable answers.\n"
              'Return ONLY a JSON list: [{"n": 1, "question": "full question text", "answer": "child\'s answer as written, or empty", '
              '"confidence": "high or low (low if the handwriting is hard to read)", '
              '"status": "correct | incorrect | partial | blank", "correct_answer": "...", '
              '"topic": "short topic, e.g. fractions", "mistake": "short description, or empty", '
              '"hints": ["level 1: ask the child to recheck one specific part", "level 2: a guiding question", '
              '"level 3: explain the idea without the final answer"], '
              '"solution": "step-by-step solution in 2 to 4 short sentences"}]\n'
              "Hints must NEVER contain the final answer. Use simple words a primary school child understands.")
    return get_json(ask(MODEL, [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}}]}], 6000))

def read_page():
    subprocess.run(["fswebcam", "-q", "-r", "1280x720", "-S", "10", "--no-banner", PHOTO])
    with LOCK: STATE["photo"] += 1
    img = base64.b64encode(open(PHOTO, "rb").read()).decode()
    prompt = ("You are reading a child's homework worksheet photographed from above. "
              "List every question you can see together with the child's handwritten answer. Do NOT solve anything. "
              'Return ONLY JSON like: [{"n": 1, "question": "full question text", "answer": "child\'s answer exactly as written, '
              'or empty if blank", "working": "any working shown, or empty", "confidence": "high"}] '
              'Use confidence "low" if the handwriting or the question is hard to read.')
    return get_json(ask(MODEL, [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}}]}], 2000))

def mark_all(qs):
    prompt = ("You are a patient primary school maths tutor. For EACH question below, solve it yourself carefully, "
              "then compare with the child's answer.\n\n" + json.dumps(qs, ensure_ascii=False) + "\n\n"
              'Return ONLY a JSON list, one item per question, in the same order: [{"n": 1, '
              '"status": "correct | incorrect | partial | blank", "correct_answer": "...", '
              '"topic": "short topic, e.g. fractions, multiplication, word problem", '
              '"mistake": "short description of the mistake, or empty", '
              '"hints": ["level 1: ask the child to recheck one specific part", "level 2: a guiding question", '
              '"level 3: explain the idea without the final answer"], '
              '"solution": "full step-by-step solution in 2 to 4 short sentences"}]\n'
              "Hints must NEVER contain the final answer. Use simple words a primary school child understands.")
    return get_json(ask(MODEL, [{"role": "user", "content": prompt}], 8000))

def log(q, r, used, fixed):
    entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "child": STATE["child"],
             "n": q["n"], "question": q["question"], "answer": q.get("answer"), "status": r.get("status"),
             "topic": r.get("topic"), "mistake": r.get("mistake"), "hints_used": used, "fixed": fixed}
    with open(LOG, "a") as f: f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def numbers(s): return set(re.findall(r"\d+(?:[./]\d+)?", str(s).replace(",", "")))

# ---------- homework flow ----------
def tutor(q, r):
    hints = r.get("hints") or []
    need = min(HINTS_BEFORE_SOLUTION, len(hints))
    cur = {"n": q["n"], "question": q["question"], "answer": q.get("answer", ""), "hints": [],
           "solution": None, "can_solve": need == 0}
    update(phase="tutoring", current=cur)
    flush()
    if r.get("status") == "blank":
        say(f"Question {q['n']} is not answered yet. Try it, or ask for a hint.")
    else:
        say(f"Question {q['n']}. You wrote {q.get('answer')}. That's not quite right. Can you check it again?")
    while True:
        c = wait_cmd("hint", "solution", "next", "repeat", "say:", "answer:")
        if c == "next": break
        if c == "repeat": say(q["question"]); continue
        if c == "hint":
            if len(cur["hints"]) < len(hints):
                h = hints[len(cur["hints"])]
                with LOCK:
                    cur["hints"].append(h); cur["can_solve"] = len(cur["hints"]) >= need
                say(h)
            else:
                say("You've used all my hints. Tap Show solution if you need it.")
            continue
        if c == "solution":
            if cur["can_solve"]:
                with LOCK: cur["solution"] = r.get("solution", "")
                say(r.get("solution", "")); say("Now write it in your book, then tap Next.")
            else:
                say("Let's try a hint first."); CMDS.put("hint")
            continue
        given = c.split(":", 1)[1]
        right = numbers(r.get("correct_answer", ""))
        if right and right & numbers(given):
            set_q_status(q["n"], "fixed")
            say("Yes! That's correct. Well done! Write it down in your book.")
            log(q, r, len(cur["hints"]), True); time.sleep(1); return
        say("Not yet. Try again, or ask for a hint.")
    log(q, r, len(cur["hints"]), False)

def check_homework():
    update(phase="reading", questions=[], score="", current=None, confirm=None)
    say("Okay, let me check. Keep the page still under my camera.")
    t0 = time.time()
    try:
        items = [q for q in read_and_mark() if q.get("question")]
    except Exception as e:
        print("check error:", e); items = []
    print("checked in %.0f s" % (time.time() - t0))
    if not items:
        update(phase="ready")
        say("I couldn't read the page. Make sure the whole page is under the camera with good light, then check again.")
        return
    qs = [{"n": q["n"], "question": q["question"], "answer": q.get("answer", ""), "working": ""} for q in items]
    update(questions=[{"n": q["n"], "question": q["question"], "answer": q["answer"], "status": "?"} for q in qs])
    changed = []
    for q, r in zip(qs, items):
        if r.get("confidence") == "low" and q["answer"]:
            update(phase="confirm", confirm={"n": q["n"], "answer": q["answer"]})
            flush()
            say(f"For question {q['n']}, I read your answer as {q['answer']}. Is that right?")
            if wait_cmd("yes", "no", "answer:", "say:") == "no":
                say(f"Okay. Please type or tell me your answer for question {q['n']}.")
                q["answer"] = wait_cmd("answer:", "say:").split(":", 1)[1]
                changed.append(q)
    if changed:   # re-mark only the corrected ones (text only, fast)
        update(phase="marking", confirm=None)
        try:
            for q, r in zip(changed, mark_all(changed)):
                items[[i["n"] for i in items].index(q["n"])].update(r)
        except Exception as e:
            print("re-mark error:", e)
    update(confirm=None, questions=[{"n": q["n"], "question": q["question"], "answer": q["answer"], "status": "?"} for q in qs])
    wrong = []
    for q, r in zip(qs, items):
        ok = r.get("status") == "correct"
        set_q_status(q["n"], "correct" if ok else "wrong")
        if ok: log(q, r, 0, None)
        else: wrong.append((q, r))
    update(score=f"{len(qs) - len(wrong)} / {len(qs)}")
    if not wrong:
        update(phase="done"); say(f"Wow, all {len(qs)} are correct! Great job, {STATE['child']}!"); return
    say(f"You got {len(qs) - len(wrong)} out of {len(qs)} correct. Let's look at the ones to fix.")
    for q, r in wrong:
        tutor(q, r)
    update(phase="done", current=None)
    say("That's all of them. When you've fixed your answers, tap Check again.")

def worker():
    while True:
        reset_state()
        flush()
        say("Hi! Who is studying today? " + " or ".join(PROFILES) + "?")
        while True:
            c = wait_cmd()
            if c.startswith("profile:"):
                child = c.split(":", 1)[1]; break
            nudge("Please say your name, " + " or ".join(PROFILES) + ", or tap your name on the screen.")
        update(child=child, phase="ready")
        say(f"Hi {child}! Put your homework under my camera, then tap Check or say check my homework.")
        while True:
            c = wait_cmd()
            if c not in ("check", "bye"):
                nudge("When your homework is under the camera, say check my homework, or tap the Check button.")
                continue
            if c == "bye":
                say(f"Good work today, {child}. Bye bye!"); time.sleep(1); break
            check_homework()

# ---------- web screen ----------
class Web(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, ctype, code=200):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path.startswith("/api/state"):
            with LOCK: self.send(json.dumps(STATE).encode(), "application/json")
        elif self.path.startswith("/photo.jpg") and os.path.exists(PHOTO):
            self.send(open(PHOTO, "rb").read(), "image/jpeg")
        elif self.path == "/" or self.path.startswith("/?"):
            self.send(HTML.encode(), "text/html; charset=utf-8")
        else:
            self.send(b"not found", "text/plain", 404)
    def do_POST(self):
        if self.path == "/api/cmd":
            n = int(self.headers.get("Content-Length", 0))
            cmd = json.loads(self.rfile.read(n) or b"{}").get("cmd", "")
            if cmd: CMDS.put(cmd)
            self.send(b'{"ok":true}', "application/json")
        else:
            self.send(b"not found", "text/plain", 404)

HTML = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<meta name="mobile-web-app-capable" content="yes"><title>Homework Helper</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,Segoe UI,Roboto,sans-serif;background:#f4f1ea;color:#2b2b2b;height:100vh;display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:14px;padding:12px 20px;background:#2f5d50;color:#fff}
header h1{font-size:22px;margin:0;flex:1}.pill{background:rgba(255,255,255,.18);padding:6px 14px;border-radius:99px;font-size:18px}
main{flex:1;display:flex;gap:18px;padding:18px;min-height:0}
.left{flex:1.1;display:flex;flex-direction:column;gap:12px;min-height:0}.right{flex:1;display:flex;flex-direction:column;gap:14px;min-height:0;overflow:auto}
.photo{flex:1;background:#ddd8cc;border-radius:16px;overflow:hidden;display:flex;align-items:center;justify-content:center;color:#777;font-size:18px;min-height:0}
.photo img{width:100%;height:100%;object-fit:contain}
.qs{display:flex;flex-wrap:wrap;gap:8px}.q{padding:8px 12px;border-radius:10px;background:#fff;font-size:17px;border:2px solid #e3ddd0}
.q.correct{border-color:#4a9b6e;background:#e6f4ec}.q.wrong{border-color:#d9822b;background:#fdf0e2}.q.fixed{border-color:#3a7bd5;background:#e6efff}
.card{background:#fff;border-radius:16px;padding:18px 20px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.robot{font-size:22px;line-height:1.4;display:flex;gap:12px}.robot .face{font-size:34px}
.question{font-size:21px;line-height:1.45}.label{font-size:14px;color:#888;text-transform:uppercase;letter-spacing:.05em;margin-bottom:6px}
.hint{background:#fff8e1;border-left:5px solid #f2b631;padding:10px 14px;border-radius:8px;margin-top:8px;font-size:19px}
.sol{background:#e8f0ff;border-left:5px solid #3a7bd5;padding:10px 14px;border-radius:8px;margin-top:8px;font-size:19px}
.btns{display:flex;flex-wrap:wrap;gap:12px}button{font:inherit;font-size:22px;padding:16px 24px;border-radius:14px;border:0;background:#2f5d50;color:#fff;flex:1;min-width:140px}
button.alt{background:#e3ddd0;color:#2b2b2b}button.warm{background:#d9822b}button:disabled{opacity:.35}
.row{display:flex;gap:10px}.row input{flex:1;font-size:24px;padding:12px;border-radius:12px;border:2px solid #cfc8b8}
.busy{display:flex;align-items:center;gap:14px;font-size:22px}.spin{width:34px;height:34px;border:5px solid #cfc8b8;border-top-color:#2f5d50;border-radius:50%;animation:s 1s linear infinite}@keyframes s{to{transform:rotate(360deg)}}
.profiles{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:28px}
.profiles h2{font-size:34px;margin:0}.profiles .btns{width:min(640px,90%)}.profiles button{font-size:32px;padding:30px}
.heard{font-size:15px;color:#888}
</style></head><body>
<header><h1>📚 Homework Helper</h1><span class="pill" id="child"></span><span class="pill" id="score"></span><button class="alt" style="flex:0;min-width:0;font-size:16px;padding:8px 14px" onclick="cmd('bye')">Finish</button></header>
<div id="app" style="flex:1;display:flex;min-height:0"></div>
<script>
let S={},photoV=-1,typing=false;
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function cmd(c){fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:c})})}
function sendAns(){const i=document.getElementById('ans');if(i&&i.value.trim()){cmd('answer:'+i.value.trim());i.value='';typing=false}}
function render(){
  document.getElementById('child').textContent=S.child?('👤 '+S.child):'';
  document.getElementById('score').textContent=S.score?('⭐ '+S.score):'';
  const app=document.getElementById('app');
  if(S.phase==='profile'){app.innerHTML=`<div class="profiles"><h2>Who is studying today?</h2><div class="btns">${(S.profiles||[]).map(p=>`<button onclick="cmd('profile:${esc(p)}')">${esc(p)}</button>`).join('')}</div><div class="heard">${esc(S.robot)}</div></div>`;photoV=-1;return}
  if(typing)return;
  let right=`<div class="card robot"><span class="face">🤖</span><span>${esc(S.robot)}</span></div>`;
  const busy=t=>`<div class="card busy"><div class="spin"></div>${t}</div>`;
  if(S.phase==='ready')right+=`<div class="btns"><button onclick="cmd('check')">📷 Check my homework</button></div>`;
  if(S.phase==='reading')right+=busy('Reading and checking your page…');
  if(S.phase==='marking')right+=busy('Checking your answers…');
  if(S.phase==='confirm'&&S.confirm)right+=`<div class="card"><div class="label">Question ${S.confirm.n}</div><div class="question">Is your answer <b>${esc(S.confirm.answer)}</b>?</div></div>
    <div class="btns"><button onclick="cmd('yes')">👍 Yes</button><button class="warm" onclick="cmd('no')">✏️ No</button></div>
    <div class="row"><input id="ans" placeholder="Type my answer" onfocus="typing=true" onblur="typing=false" onkeydown="if(event.key==='Enter')sendAns()"><button style="flex:0" onclick="sendAns()">OK</button></div>`;
  if(S.phase==='tutoring'&&S.current){const c=S.current;
    right+=`<div class="card"><div class="label">Question ${c.n}</div><div class="question">${esc(c.question)}</div>
      <div style="margin-top:8px;font-size:18px;color:#a35a14">You wrote: <b>${esc(c.answer||'(blank)')}</b></div>
      ${c.hints.map((h,i)=>`<div class="hint">💡 Hint ${i+1}: ${esc(h)}</div>`).join('')}${c.solution?`<div class="sol">📘 ${esc(c.solution)}</div>`:''}</div>
      <div class="row"><input id="ans" placeholder="Type your new answer" onfocus="typing=true" onblur="typing=false" onkeydown="if(event.key==='Enter')sendAns()"><button style="flex:0" onclick="sendAns()">Check</button></div>
      <div class="btns"><button class="warm" onclick="cmd('hint')">💡 Hint</button><button class="alt" ${c.can_solve?'':'disabled'} onclick="cmd('solution')">📘 Show solution</button><button class="alt" onclick="cmd('next')">➡️ Next</button></div>`}
  if(S.phase==='done')right+=`<div class="btns"><button onclick="cmd('check')">📷 Check again</button><button class="alt" onclick="cmd('bye')">✅ Finish</button></div>`;
  if(S.heard)right+=`<div class="heard">🎤 I heard: “${esc(S.heard)}”</div>`;
  const qs=(S.questions||[]).map(q=>`<div class="q ${q.status}">${q.status==='correct'?'✅':q.status==='wrong'?'❌':q.status==='fixed'?'🔵':'⬜'} Q${q.n}: ${esc(q.answer||'—')}</div>`).join('');
  const photo=S.photo?`<img src="/photo.jpg?v=${S.photo}">`:'Put your worksheet under the camera';
  if(!document.getElementById('L')||S.photo!==photoV){app.innerHTML=`<main><div class="left" id="L"><div class="photo">${photo}</div><div class="qs" id="QS"></div></div><div class="right" id="R"></div></main>`;photoV=S.photo}
  document.getElementById('QS').innerHTML=qs;document.getElementById('R').innerHTML=right;
}
async function poll(){try{S=await (await fetch('/api/state')).json();render()}catch(e){}setTimeout(poll,800)}
poll();
</script></body></html>"""

# ---------- start ----------
if __name__ == "__main__":
    reset_state()
    print("Loading ears...")
    ears = WhisperModel("base", device="cpu", compute_type="int8")
    print("Measuring room noise, stay quiet for 1 second...")
    THR = max(rms(np.frombuffer(subprocess.run(REC[:-2] + ["-d", "1", "-t", "raw"], capture_output=True).stdout, np.int16)) * 2.5, 400)
    threading.Thread(target=lambda: ThreadingHTTPServer(("0.0.0.0", PORT), Web).serve_forever(), daemon=True).start()
    print(f"Screen ready: open http://honglim-pi.local:{PORT} on the tablet")
    threading.Thread(target=voice_loop, daemon=True).start()
    worker()
