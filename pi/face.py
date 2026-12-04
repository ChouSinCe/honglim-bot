# Robot face for the Samsung Tab: animated eyes that follow what the robot is doing.
#   install once:  python3 ~/robot/face.py --install      (adds the face to talk.py)
#   then run talk.py as usual and open  http://<pi-ip>:8081  on the Tab
import json, os, re, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8081
STATE = {"mode": "idle", "text": "", "t": time.time()}

def set(mode, text=None):
    STATE["mode"] = mode
    if text is not None:
        STATE["text"] = text
    STATE["t"] = time.time()

HTML = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<title>Robot</title>
<style>
html,body{margin:0;height:100%;background:#000;overflow:hidden;touch-action:none;font-family:system-ui,Roboto,sans-serif}
canvas{display:block;width:100vw;height:100vh}
#say{position:fixed;left:5%;right:5%;bottom:4%;color:#bff;text-align:center;font-size:4.2vmin;line-height:1.3;
     text-shadow:0 0 10px #0ff8;opacity:0;transition:opacity .3s}
#tip{position:fixed;top:2%;left:0;right:0;text-align:center;color:#356;font-size:2.5vmin}
</style></head><body>
<canvas id="c"></canvas><div id="say"></div><div id="tip">tap to go full screen</div>
<script>
const c=document.getElementById('c'),x=c.getContext('2d'),sayEl=document.getElementById('say');
let W,H,S={mode:'idle',text:''},look={x:0,y:0},target={x:0,y:0},blink=0,nextBlink=0,happyUntil=0,mouth=0;
function size(){W=c.width=innerWidth*devicePixelRatio;H=c.height=innerHeight*devicePixelRatio}
addEventListener('resize',size);size();
document.body.addEventListener('click',()=>{
  if(!document.fullscreenElement&&document.documentElement.requestFullscreen)document.documentElement.requestFullscreen().catch(()=>{});
  document.getElementById('tip').style.display='none';
  happyUntil=performance.now()+1800;           // tap = tickle: happy eyes
});
async function poll(){try{S=await(await fetch('/state',{cache:'no-store'})).json()}catch(e){S={mode:'sleep',text:''}}setTimeout(poll,250)}
poll();
function rr(cx,cy,w,h,r){x.beginPath();x.roundRect(cx-w/2,cy-h/2,w,h,r);x.fill()}
function draw(t){
  const m=S.mode, now=performance.now(), u=Math.min(W,H);
  // where the eyes look
  if(m==='thinking'){target={x:.35,y:-.45}}
  else if(m==='looking'){target={x:Math.sin(now/350)*.7,y:0}}
  else if(m==='listening'){target={x:0,y:0}}
  else if(Math.random()<.008){target={x:(Math.random()-.5)*1.2,y:(Math.random()-.5)*.6}}
  look.x+=(target.x-look.x)*.08; look.y+=(target.y-look.y)*.08;
  // blinking
  if(now>nextBlink){blink=1;nextBlink=now+2500+Math.random()*3500}
  blink=Math.max(0,blink-.12);
  const open=1-Math.sin(Math.min(1,blink)*Math.PI);
  x.fillStyle='#000';x.fillRect(0,0,W,H);
  const glow=m==='listening'?(.75+.25*Math.sin(now/180)):1;
  x.shadowColor='#0ff';x.shadowBlur=u*.06*glow;x.fillStyle=m==='sleep'?'#145':'#5ff';
  const ew=u*.28,eh=(m==='listening'?u*.42:m==='looking'?u*.18:u*.36),gap=u*.42,cy=H*.43;
  const happy=now<happyUntil||(m==='talking'&&/[!]|great|yay|wow|fun|love/i.test(S.text||''));
  for(const s of[-1,1]){
    const cx=W/2+s*gap/2+look.x*u*.08, ey=cy+look.y*u*.08;
    if(m==='sleep'){x.fillRect(cx-ew/2,ey,ew,u*.025);continue}
    if(happy){x.lineWidth=u*.05;x.strokeStyle=x.fillStyle;x.lineCap='round';x.beginPath();x.arc(cx,ey+eh*.15,ew*.45,Math.PI*1.15,Math.PI*1.85);x.stroke();continue}
    rr(cx,ey,ew,Math.max(u*.02,eh*open),u*.08);
  }
  // mouth while talking, dots while thinking
  if(m==='talking'){mouth+=((.3+Math.abs(Math.sin(now/90))*.7)-mouth)*.4;rr(W/2,H*.76,u*.22,u*.03+u*.07*mouth,u*.04)}
  if(m==='thinking'){for(let i=0;i<3;i++){const a=.3+.7*Math.max(0,Math.sin(now/250-i*.8));x.globalAlpha=a;x.beginPath();x.arc(W/2+(i-1)*u*.07,H*.78,u*.022,0,7);x.fill()}x.globalAlpha=1}
  x.shadowBlur=0;
  const showText=m==='talking'&&S.text;
  sayEl.style.opacity=showText?1:0; if(showText)sayEl.textContent=S.text;
  requestAnimationFrame(draw);
}
requestAnimationFrame(draw);
</script></body></html>"""

class Web(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path.startswith("/state"):
            body, ctype = json.dumps(STATE).encode(), "application/json"
        else:
            body, ctype = HTML.encode(), "text/html; charset=utf-8"
        self.send_response(200); self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)

def start():
    threading.Thread(target=lambda: ThreadingHTTPServer(("0.0.0.0", PORT), Web).serve_forever(), daemon=True).start()
    print(f"Robot face ready: open http://<pi-ip>:{PORT} on the Tab")

HOOK = '''
# ---- robot face (added by face.py --install) ----
import face
face.start()
_face_listen, _face_say, _face_ask = listen, say, ask
def listen():
    face.set("listening")
    audio = _face_listen()
    face.set("thinking")
    return audio
def say(text):
    face.set("talking", text)
    try:
        return _face_say(text)
    finally:
        face.set("idle")
def ask(*a, **k):
    face.set("thinking")
    return _face_ask(*a, **k)
if "look" in globals():
    _face_look = look
    def look(*a, **k):
        face.set("looking")
        return _face_look(*a, **k)
# ---- end robot face ----
'''

def install():
    p = os.path.expanduser("~/robot/talk.py"); s = open(p).read()
    if "added by face.py" in s:
        print("The face is already installed in talk.py."); return
    i = s.find('print("Loading ears')
    if i < 0:
        print("Couldn't find where to add the face in talk.py."); return
    open(p + ".before-face", "w").write(s)
    s = s[:i] + HOOK.lstrip("\n") + s[i:]
    s = s.replace('subprocess.run(["fswebcam"', 'subprocess.run(["fswebcam"')  # (no change, keeps camera)
    open(p, "w").write(s)
    print("Face added to talk.py (backup saved as talk.py.before-face).")

if __name__ == "__main__":
    if "--install" in sys.argv: install()
    else:
        start(); print("Demo mode: cycling expressions. Ctrl+C to stop.")
        demo = [("idle", ""), ("listening", ""), ("thinking", ""), ("talking", "Hello! I am Honglim Bot. Do you want to play?"), ("looking", "")]
        while True:
            for m, t in demo: set(m, t); time.sleep(4)
