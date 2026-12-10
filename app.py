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
    "last_user_sig": "",
    "certs": [],
    "logs": ["ዝግጁ ነው። የሰውን Email፣ Password እና Gemini API Key አስገብተህ '▶️ ጀምር' ንካ።"]
}

def log(msg):
    t = time.strftime("%H:%M:%S")
    state["logs"].append(f"[{t}] {msg}")
    if len(state["logs"]) > 300:
        state["logs"] = state["logs"][-300:]

HTML = """
<!DOCTYPE html>
<html lang="am">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Digital Amhara Bot (Multi-Course & Per-User)</title>
<style>
  body { font-family: sans-serif; background: #f4f6f9; margin: 0; padding: 14px; color: #222; }
  .card { max-width: 520px; margin: auto; background: #fff; padding: 18px; border-radius: 14px; box-shadow: 0 4px 16px rgba(0,0,0,0.1); }
  h2 { margin-top: 0; color: #1a73e8; font-size: 18px; }
  .hint { font-size: 12px; color: #555; margin-top: 3px; line-height: 1.4; }
  label { display: block; font-size: 13px; margin-top: 12px; font-weight: bold; }
  input, textarea { width: 100%; box-sizing: border-box; padding: 10px; margin-top: 4px; border: 1px solid #ccc; border-radius: 8px; font-size: 13.5px; }
  .row { display: flex; gap: 8px; margin-top: 14px; }
  button { flex: 1; padding: 12px; border: none; border-radius: 8px; font-weight: bold; font-size: 14px; color: #fff; cursor: pointer; }
  .btn-test { background: #1a73e8; width: 100%; margin-bottom: 8px; }
  .btn-start { background: #188038; }
  .btn-stop { background: #d93025; }
  .btn-reset { background: #5f6368; width: 100%; margin-top: 8px; padding: 9px; font-size: 13px; }
  #certs-box { display: none; margin-top: 14px; padding: 12px; background: #fef3c7; border: 1px solid #f59e0b; border-radius: 10px; }
  #certs-box h3 { margin: 0 0 8px 0; font-size: 14.5px; color: #92400e; }
  .cert-item { display: flex; justify-content: space-between; align-items: center; background: #fff; padding: 8px 10px; border-radius: 7px; margin-bottom: 6px; border: 1px solid #fde68a; font-size: 13px; }
  .cert-item a { padding: 6px 12px; background: #d97706; color: #fff; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 12px; }
  #logs { margin-top: 14px; background: #111; color: #0f0; padding: 12px; border-radius: 8px; font-family: monospace; font-size: 12px; height: 250px; overflow-y: auto; white-space: pre-wrap; }
</style>
</head>
<body>
<div class="card">
  <h2>🤖 Digital Amhara Bot (3 ኮርስ + የሰው መቀያየሪያ)</h2>
  <button class="btn-test" onclick="testConn()">🔍 ግንኙነት ፈትሽ (Test Connection)</button>

  <label>Email / Username:</label>
  <input id="email" type="text" autocomplete="off" placeholder="user@gmail.com">

  <label>Password:</label>
  <input id="password" type="password" autocomplete="new-password" placeholder="••••••••">
  <div class="hint">የሌላ ሰው Email እና Password ቀይረህ ስታስገባ ራሱ ለአዲሱ ሰው አዲስ ይጀምራል።</div>

  <label>የኮርስ ሊንኮች (ባዶ ከተውከው የተመዘገበባቸውን 3 ኮርሶች ራሱ ያገኛል):</label>
  <textarea id="courses" rows="2" placeholder="ባዶ ከተውከው 3ቱንም ኮርሶች ራሱ ይፈልጋል"></textarea>

  <label>Gemini API Keys (ብዙ ካለህ በየመስመሩ):</label>
  <textarea id="keys" rows="3" placeholder="AIza..."></textarea>

  <div class="row">
    <button class="btn-start" onclick="startBot()">▶️ ጀምር</button>
    <button class="btn-stop" onclick="stopBot()">⏹️ አቁም</button>
  </div>
  <button class="btn-reset" onclick="resetSession()">🔄 አዲስ ሰው / ሰርተፍኬት ዝርዝር አጽዳ</button>

  <div id="certs-box">
    <h3>🎓 የተገኙ ሰርተፍኬቶች</h3>
    <div id="certs-list"></div>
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
    email: document.getElementById('email').value.trim(),
    password: document.getElementById('password').value.trim(),
    courses: document.getElementById('courses').value.trim(),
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
async function resetSession() {
  await fetch('/reset', { method: 'POST' });
  document.getElementById('certs-box').style.display = 'none';
  document.getElementById('certs-list').innerHTML = '';
  fetchLogs();
}
async function fetchLogs() {
  try {
    const res = await fetch('/status');
    const data = await res.json();
    const box = document.getElementById('logs');
    box.textContent = data.logs.join('\\n');
    box.scrollTop = box.scrollHeight;

    const cbox = document.getElementById('certs-box');
    const clist = document.getElementById('certs-list');
    if (data.certs && data.certs.length > 0) {
      cbox.style.display = 'block';
      clist.innerHTML = data.certs.map(c =>
        `<div class="cert-item"><span><b>${c.user}</b> — ${c.course}</span><a href="${c.url}" target="_blank">⬇️ አውርድ</a></div>`
      ).join('');
    } else {
      cbox.style.display = 'none';
      clist.innerHTML = '';
    }
  } catch (e) {}
}
setInterval(fetchLogs, 2500);
fetchLogs();
</script>
</body>
</html>
"""

def is_cert_url(url):
    u = (url or "").lower()
    return any(k in u for k in ["/mod/customcert/", "/mod/certificate/", "/mod/simplecertificate/", "/mod/coursecertificate/"])

def ask_gemini(keys, key_state, prompt):
    for _ in range(len(keys)):
        idx = key_state["idx"] % len(keys)
        api_key = keys[idx]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
        for _ in range(3):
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

def find_user_courses(s, manual_courses):
    if manual_courses:
        return [c.strip() for c in re.split(r"[\n,\s]+", manual_courses) if c.strip()]

    found = []
    seen = set()
    for page_url in ["https://digitalamhara.et/dl/my/courses.php", "https://digitalamhara.et/dl/my/"]:
        try:
            r = s.get(page_url, timeout=25, verify=False)
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if re.search(r"/course/view\.php\?id=\d+", href):
                    clean = href.split("#")[0]
                    if clean not in seen:
                        seen.add(clean)
                        found.append(clean)
        except Exception:
            pass
    return found

def claim_course_cert(s, username, course_label, cert_url):
    log(f"🎓 ሰርተፍኬት እየተዘጋጀ ነው ({course_label})...")
    r = s.get(cert_url, timeout=25, verify=False)
    soup = BeautifulSoup(r.text, "html.parser")
    dl_url = r.url

    for form in soup.find_all("form"):
        action = form.get("action") or cert_url
        if not action.startswith("http"):
            action = requests.compat.urljoin(cert_url, action)
        fdata = {i["name"]: i.get("value", "") for i in form.find_all("input") if i.get("name")}
        if fdata:
            pr = s.post(action, data=fdata, timeout=25, verify=False)
            if "pdf" in pr.headers.get("Content-Type", "").lower() or pr.content[:4] == b"%PDF":
                dl_url = pr.url
                break

    if dl_url == r.url:
        for a in soup.find_all("a", href=True):
            h = a["href"]
            if any(k in h.lower() for k in ["downloadissue", "action=get", "pluginfile.php", "certificate"]):
                dl_url = h if h.startswith("http") else requests.compat.urljoin(cert_url, h)
                break

    state["certs"].append({
        "user": username,
        "course": course_label,
        "url": dl_url
    })
    log(f"✅ ሰርተፍኬት ተገኝቷል ({course_label})!")

def process_single_course(s, username, course_url, course_num, keys, key_state):
    course_label = f"Course {course_num}"
    log(f"📘 [{username}] {course_label} እየተከፈተ ነው...")
    passed_quizzes = set()
    visited_urls = set()
    cert_url = None
    c_title_set = False

    while state["running"]:
        r = s.get(course_url, timeout=25, verify=False)
        soup = BeautifulSoup(r.text, "html.parser")
        if not c_title_set:
            h1 = soup.find("h1")
            if h1 and h1.get_text(strip=True):
                course_label = h1.get_text(" ", strip=True)[:28]
            c_title_set = True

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

            if is_cert_url(href) or ("/mod/" in href and re.search(r"certificate|ሰርተፍኬት", title, re.I)):
                cert_url = href
                continue

            if "/mod/quiz/view.php" in href:
                if href in passed_quizzes:
                    continue
                log(f"📝 [{course_label}] Quiz: {title}")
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
                        log(f"📤 Quiz ተልኳል: {title}")
                passed_quizzes.add(href)
                did_something = True
                break

            if href not in visited_urls and "Done" not in act.get_text():
                log(f"📚 [{course_label}] እየተነበበ ነው: {title}")
                s.get(href, timeout=25, verify=False)
                visited_urls.add(href)
                did_something = True
                time.sleep(0.4)

        if not did_something:
            if cert_url:
                claim_course_cert(s, username, course_label, cert_url)
            log(f"✅ [{username}] {course_label} ተጠናቋል!")
            break

def run_worker(username, password, manual_courses, keys):
    state["running"] = True
    login_url = "https://digitalamhara.et/dl/login/index.php"
    key_state = {"idx": 0}

    try:
        s = requests.Session()
        s.verify = False
        s.headers.update({"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"})

        log(f"🔑 [{username}] Login እየተደረገ ነው...")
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
            log(f"❌ [{username}] Login አልተሳካም! Email ወይም Password ያረጋግጡ።")
            state["running"] = False
            return

        log(f"✅ [{username}] Login ተሳክቷል!")
        courses = find_user_courses(s, manual_courses)
        if not courses:
            courses = [
                "https://digitalamhara.et/dl/course/view.php?id=2",
                "https://digitalamhara.et/dl/course/view.php?id=3",
                "https://digitalamhara.et/dl/course/view.php?id=4"
            ]

        log(f"📚 [{username}] {len(courses)} ኮርስ(ሶች) ተገኝተዋል፤ በተራ ይሰራሉ።")
        for c_idx, c_url in enumerate(courses, start=1):
            if not state["running"]:
                break
            process_single_course(s, username, c_url, c_idx, keys, key_state)

        log(f"🎉 [{username}] ስራ ተጠናቋል! ከላይ ያለውን የሰርተፍኬት ሳጥን ይመልከቱ።")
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
        msg = f"❌ መግባት አልተቻለም: {e}"
        log(msg)
        return jsonify({"ok": False, "message": msg})

@app.route("/start", methods=["POST"])
def start():
    if state["running"]:
        return jsonify({"ok": False, "message": "ቦቱ አሁንም እየሰራ ነው! መጀመሪያ '⏹️ አቁም' ይበሉ።"})
    d = request.json or {}
    email = (d.get("email") or d.get("username") or "").strip()
    password = (d.get("password") or "").strip()
    keys = [k.strip() for k in re.split(r"[\n,\s]+", d.get("api_keys", "")) if k.strip()]
    if not email or not password or not keys:
        return jsonify({"ok": False, "message": "Email፣ Password እና Gemini API Key ሙላ!"})

    sig = f"{email}:{password}"
    if sig != state["last_user_sig"]:
        state["last_user_sig"] = sig
        state["certs"] = []
        state["logs"] = [f"🆕 አዲስ ሰው ተቀይሯል ({email})፤ ቦቱ ተጀምሯል..."]
    else:
        state["logs"] = [f"🚀 [{email}] ቦቱ ተጀምሯል..."]

    threading.Thread(target=run_worker, args=(email, password, d.get("courses", ""), keys), daemon=True).start()
    return jsonify({"ok": True, "message": "ተጀምሯል"})

@app.route("/stop", methods=["POST"])
def stop():
    state["running"] = False
    log("⏹️ ቦቱ ቆሟል።")
    return jsonify({"ok": True})

@app.route("/reset", methods=["POST"])
def reset():
    state["running"] = False
    state["last_user_sig"] = ""
    state["certs"] = []
    state["logs"] = ["🔄 ታሪክና የሰርተፍኬት ዝርዝር ጸድቷል። አዲስ Email እና Password አስገብተህ ጀምር።"]
    return jsonify({"ok": True})

@app.route("/status")
def status():
    return jsonify(state)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
