import os
import re
import time
import threading
import requests
import urllib3
from bs4 import BeautifulSoup
from flask import Flask, request, jsonify, render_template_string

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)

state = {
    "running": False,
    "logs": ["ዝግጁ ነው። መጀመሪያ '1. ግንኙነት ፈትሽ' የሚለውን ንካ።"]
}

def log(msg):
    t = time.strftime("%H:%M:%S")
    state["logs"].append(f"[{t}] {msg}")
    if len(state["logs"]) > 200:
        state["logs"] = state["logs"][-200:]

HTML = """
<!DOCTYPE html>
<html lang="am">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Digital Amhara Cloud Bot</title>
<style>
  body { font-family: sans-serif; background: #f4f6f9; margin: 0; padding: 14px; color: #222; }
  .card { max-width: 480px; margin: auto; background: #fff; padding: 18px; border-radius: 14px; box-shadow: 0 4px 16px rgba(0,0,0,0.1); }
  h2 { margin-top: 0; color: #1a73e8; font-size: 19px; }
  label { display: block; font-size: 13px; margin-top: 10px; font-weight: bold; }
  input, textarea { width: 100%; box-sizing: border-box; padding: 10px; margin-top: 4px; border: 1px solid #ccc; border-radius: 8px; font-size: 14px; }
  .row { display: flex; gap: 8px; margin-top: 12px; }
  button { flex: 1; padding: 12px; border: none; border-radius: 8px; font-weight: bold; font-size: 14px; color: #fff; cursor: pointer; }
  .btn-test { background: #1a73e8; width: 100%; margin-bottom: 10px; }
  .btn-start { background: #188038; }
  .btn-stop { background: #d93025; }
  #logs { margin-top: 14px; background: #111; color: #0f0; padding: 12px; border-radius: 8px; font-family: monospace; font-size: 12px; height: 240px; overflow-y: auto; white-space: pre-wrap; }
</style>
</head>
<body>
<div class="card">
  <h2>🤖 Digital Amhara Cloud Bot</h2>
  <button class="btn-test" onclick="testConn()">🔍 1. ግንኙነት ፈትሽ (Test Connection)</button>

  <label>Username / Email:</label>
  <input id="user" placeholder="example@gmail.com">

  <label>Password:</label>
  <input id="pass" type="password" placeholder="••••••••">

  <label>የኮርሱ ሊንክ (Course URL):</label>
  <input id="course" value="https://digitalamhara.et/dl/course/view.php?id=2">

  <label>Gemini API Keys (ብዙ ካለህ በየመስመሩ):</label>
  <textarea id="keys" rows="3" placeholder="AIza..."></textarea>

  <div class="row">
    <button class="btn-start" onclick="startBot()">▶️ ጀምር</button>
    <button class="btn-stop" onclick="stopBot()">⏹️ አቁም</button>
  </div>

  <div id="logs"></div>
</div>

<script>
async function testConn() {
  const res = await fetch('/test');
  const data = await res.json();
  alert(data.message);
  fetchLogs();
}
async function startBot() {
  const body = {
    username: document.getElementById('user').value.trim(),
    password: document.getElementById('pass').value.trim(),
    course_url: document.getElementById('course').value.trim(),
    api_keys: document.getElementById('keys').value.trim()
  };
  const res = await fetch('/start', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  const data = await res.json();
  if (!data.ok) alert(data.message);
  fetchLogs();
}
async function stopBot() {
  await fetch('/stop', { method: 'POST' });
  fetchLogs();
}
async function fetchLogs() {
  try {
    const res = await fetch('/status');
    const data = await res.json();
    const box = document.getElementById('logs');
    box.textContent = data.logs.join('\\n');
    box.scrollTop = box.scrollHeight;
  } catch (e) {}
}
setInterval(fetchLogs, 2500);
fetchLogs();
</script>
</body>
</html>
"""

def ask_gemini(keys, key_state, prompt):
    for _ in range(len(keys)):
        idx = key_state["idx"] % len(keys)
        api_key = keys[idx]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
        for attempt in range(3):
            if not state["running"]:
                return None
            try:
                r = requests.post(url, json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.1}
                }, timeout=25)
                data = r.json()
                if r.status_code == 429:
                    if len(keys) > 1:
                        key_state["idx"] = (idx + 1) % len(keys)
                        log(f"🔄 Key #{idx+1} ሞላ! ወደ Key #{key_state['idx']+1} ተቀየረ...")
                        break
                    log("⏳ Gemini 12 ሰከንድ እረፍት ጠይቋል...")
                    time.sleep(12)
                    continue
                if r.status_code == 503:
                    log("⏳ Google ሰርቨር ተጨናንቋል (10 ሰከንድ)...")
                    time.sleep(10)
                    continue
                if "error" in data:
                    log(f"❌ Gemini ስህተት: {data['error'].get('message')}")
                    break
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
            except Exception as e:
                log(f"⚠️ Gemini ግንኙነት ስህተት: {e}")
                time.sleep(5)
    return None

def run_worker(username, password, course_url, keys):
    state["running"] = True
    key_state = {"idx": 0}
    s = requests.Session()
    s.verify = False
    s.headers.update({"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"})

    try:
        log("🔑 ወደ digitalamhara.et እየገባ ነው (Login)...")
        login_url = "https://digitalamhara.et/dl/login/index.php"
        r = s.get(login_url, timeout=25, verify=False)
        soup = BeautifulSoup(r.text, "html.parser")
        token_el = soup.find("input", {"name": "logintoken"})
        token = token_el["value"] if token_el else ""

        r = s.post(login_url, data={
            "anchor": "",
            "logintoken": token,
            "username": username,
            "password": password
        }, timeout=25, verify=False)

        if "login/index.php" in r.url:
            log("❌ Login አልተሳካም! Username ወይም Password ተሳስቷል።")
            state["running"] = False
            return

        log("✅ Login ተሳክቷል! ኮርሱን እየከፈተ ነው...")
        passed_quizzes = set()
        visited_urls = set()

        while state["running"]:
            r = s.get(course_url, timeout=25, verify=False)
            soup = BeautifulSoup(r.text, "html.parser")
            activities = soup.select("li.activity, .activity-item")
            did_something = False

            for act in activities:
                if not state["running"]:
                    break
                link = act.select_one("a.aalink, .activityname a, .activityinstance a")
                if not link or not link.get("href"):
                    continue
                href = link["href"]
                title = link.get_text(" ", strip=True)[:35]

                if "/mod/quiz/view.php" in href:
                    if href in passed_quizzes:
                        continue
                    log(f"📝 Quiz ተገኘ: {title}")
                    qr = s.get(href, timeout=25, verify=False)
                    if "Receive a passing grade" in qr.text or "Done: Receive" in qr.text:
                        passed_quizzes.add(href)
                        log(f"✅ ቀድሞ ታልፏል: {title}")
                        continue

                    qsoup = BeautifulSoup(qr.text, "html.parser")
                    form = qsoup.find("form", action=re.compile(r"startattempt\.php"))
                    if form:
                        fdata = {i["name"]: i.get("value", "") for i in form.find_all("input") if i.get("name")}
                        ar = s.post(form["action"], data=fdata, timeout=25, verify=False)
                    else:
                        cont = qsoup.find("a", href=re.compile(r"attempt\.php"))
                        if not cont:
                            passed_quizzes.add(href)
                            continue
                        ar = s.get(cont["href"], timeout=25, verify=False)

                    while state["running"] and "attempt.php" in ar.url:
                        asoup = BeautifulSoup(ar.text, "html.parser")
                        aform = asoup.find("form", id="responseform")
                        if not aform:
                            break
                        post_data = {}
                        for inp in aform.find_all("input"):
                            name = inp.get("name")
                            if not name:
                                continue
                            itype = inp.get("type", "")
                            if itype in ("hidden", "submit") and name != "previous":
                                post_data[name] = inp.get("value", "")

                        for q in asoup.select(".que"):
                            qtext_el = q.select_one(".qtext")
                            if not qtext_el:
                                continue
                            qtext = qtext_el.get_text(" ", strip=True)
                            inputs = [i for i in q.select(".answer input[type='radio'], .answer input[type='checkbox']") if i.get("value") != "-1"]
                            if inputs:
                                is_multi = inputs[0].get("type") == "checkbox"
                                opts = []
                                for idx, inp_el in enumerate(inputs):
                                    lbl = inp_el.find_parent("div")
                                    opts.append(f"{idx+1}. {lbl.get_text(' ', strip=True) if lbl else ''}")
                                prompt = (
                                    f"Pick the exact correct option number{'(s) separated by commas' if is_multi else ''}. "
                                    f"Reply ONLY with the number(s).\n\nQuestion:\n{qtext}\n\nOptions:\n" + "\n".join(opts)
                                )
                                log(f"🤖 ጥያቄ እየተመለሰ ነው: {qtext[:35]}...")
                                ans = ask_gemini(keys, key_state, prompt)
                                if not ans:
                                    state["running"] = False
                                    return
                                nums = [int(n) - 1 for n in re.findall(r"\d+", ans)] or [0]
                                for pick in nums:
                                    if 0 <= pick < len(inputs):
                                        post_data[inputs[pick]["name"]] = inputs[pick].get("value", "1")
                                time.sleep(2.5)
                                continue

                            selects = q.select(".answer select")
                            for sel in selects:
                                row = sel.find_parent("tr")
                                row_txt = row.select_one(".text").get_text(" ", strip=True) if row and row.select_one(".text") else ""
                                opts = [o for o in sel.find_all("option") if o.get("value") and o.get("value") != "0"]
                                opts_str = "\n".join([f"{i+1}. {o.get_text(strip=True)}" for i, o in enumerate(opts)])
                                prompt = f"Match the correct option number. Reply ONLY with the number.\nContext: {qtext}\nItem: {row_txt}\nOptions:\n{opts_str}"
                                ans = ask_gemini(keys, key_state, prompt)
                                if not ans:
                                    state["running"] = False
                                    return
                                m = re.search(r"\d+", ans)
                                pick = int(m.group()) - 1 if m else 0
                                if 0 <= pick < len(opts):
                                    post_data[sel["name"]] = opts[pick]["value"]
                                time.sleep(2.5)

                        post_data["next"] = "Next page"
                        ar = s.post(aform["action"], data=post_data, timeout=25, verify=False)

                    if "summary.php" in ar.url:
                        ssoup = BeautifulSoup(ar.text, "html.parser")
                        sform = ssoup.find("form", action=re.compile(r"processattempt\.php"))
                        if sform:
                            sdata = {i["name"]: i.get("value", "") for i in sform.find_all("input") if i.get("name")}
                            sdata["finishattempt"] = "1"
                            s.post(sform["action"], data=sdata, timeout=25, verify=False)
                            log(f"📤 Quiz ተልኳል (Submitted): {title}")
                    passed_quizzes.add(href)
                    did_something = True
                    break

                if href not in visited_urls and "Done" not in act.get_text():
                    log(f"📚 እየተነበበ ነው: {title}")
                    s.get(href, timeout=25, verify=False)
                    visited_urls.add(href)
                    did_something = True
                    time.sleep(0.5)

            if not did_something:
                log("🎉 ሁሉም የተከፈቱ ትምህርቶችና ጥያቄዎች ተጠናቀዋል!")
                break

    except Exception as e:
        log(f"❌ ስህተት ተፈጥሯል: {e}")
    finally:
        state["running"] = False

@app.route("/")
def index():
    return render_template_string(HTML)

@app.route("/test")
def test_conn():
    try:
        t0 = time.time()
        r = requests.get("https://digitalamhara.et/dl/login/index.php", timeout=15, verify=False)
        dt = round(time.time() - t0, 2)
        msg = f"✅ ግንኙነት ተሳክቷል! Status: {r.status_code} ({dt} ሰከንድ)"
        log(msg)
        return jsonify({"ok": True, "message": msg})
    except Exception as e:
        msg = f"❌ Render ሰርቨር ወደ digitalamhara.et መግባት አልቻለም: {e}"
        log(msg)
        return jsonify({"ok": False, "message": msg})

@app.route("/start", methods=["POST"])
def start():
    if state["running"]:
        return jsonify({"ok": False, "message": "ቦቱ አሁንም እየሰራ ነው!"})
    d = request.json or {}
    keys = [k.strip() for k in re.split(r"[\n,\s]+", d.get("api_keys", "")) if k.strip()]
    if not d.get("username") or not d.get("password") or not keys:
        return jsonify({"ok": False, "message": "Username, Password እና Gemini API Key ሙላ!"})
    state["logs"] = ["🚀 ቦቱ ተጀምሯል..."]
    threading.Thread(target=run_worker, args=(d["username"], d["password"], d["course_url"], keys), daemon=True).start()
    return jsonify({"ok": True, "message": "ተጀምሯል"})

@app.route("/stop", methods=["POST"])
def stop():
    state["running"] = False
    log("⏹️ ቦቱ ቆሟል።")
    return jsonify({"ok": True})

@app.route("/status")
def status():
    return jsonify(state)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
        
