import os
import re
import time
import uuid
import json
import threading
from urllib.parse import urljoin
import requests
import urllib3
from bs4 import BeautifulSoup
from flask import Flask, request, jsonify, render_template_string, Response

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)

CERT_DIR = "/tmp/dl_bot_certs"
os.makedirs(CERT_DIR, exist_ok=True)

cert_files = {}

state = {
    "running": False,
    "current_user": "",
    "last_user_sig": "",
    "certs": [],
    "logs": ["ዝግጁ ነው። Email፣ Password እና Gemini API Key አስገብተህ '▶️ ጀምር' ንካ።"]
}

def log(msg):
    t = time.strftime("%H:%M:%S")
    state["logs"].append(f"[{t}] {msg}")
    if len(state["logs"]) > 400:
        state["logs"] = state["logs"][-400:]

HTML = """
<!DOCTYPE html>
<html lang="am">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Digital Amhara Bot (3 ኮርስ + ቀጥታ PDF)</title>
<style>
  body { font-family: sans-serif; background: #f4f6f9; margin: 0; padding: 14px; color: #222; }
  .card { max-width: 520px; margin: auto; background: #fff; padding: 18px; border-radius: 14px; box-shadow: 0 4px 16px rgba(0,0,0,0.1); }
  h2 { margin: 0 0 10px 0; color: #1a73e8; font-size: 18px; }
  #run-badge { padding: 9px 12px; border-radius: 8px; font-size: 13px; font-weight: bold; margin-bottom: 10px; background: #e8f0fe; color: #174ea6; }
  #run-badge.active { background: #e6f4ea; color: #137333; border: 1px solid #34a853; }
  .hint { font-size: 12px; color: #555; margin-top: 3px; line-height: 1.4; }
  label { display: block; font-size: 13px; margin-top: 12px; font-weight: bold; }
  input[type="text"], input[type="password"], textarea { width: 100%; box-sizing: border-box; padding: 10px; margin-top: 4px; border: 1px solid #ccc; border-radius: 8px; font-size: 13.5px; }
  .check-row { display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 13px; }
  .check-row input { width: auto; margin: 0; }
  .row { display: flex; gap: 8px; margin-top: 14px; }
  button { flex: 1; padding: 12px; border: none; border-radius: 8px; font-weight: bold; font-size: 14px; color: #fff; cursor: pointer; }
  button:disabled { opacity: 0.55; cursor: not-allowed; }
  .btn-test { background: #1a73e8; width: 100%; margin-bottom: 8px; }
  .btn-start { background: #188038; }
  .btn-stop { background: #d93025; }
  .btn-reset { background: #5f6368; width: 100%; margin-top: 8px; padding: 9px; font-size: 13px; }
  #certs-box { display: none; margin-top: 14px; padding: 12px; background: #fef3c7; border: 1px solid #f59e0b; border-radius: 10px; }
  #certs-box h3 { margin: 0 0 8px 0; font-size: 14.5px; color: #92400e; }
  .cert-item { background: #fff; padding: 10px; border-radius: 8px; margin-bottom: 8px; border: 1px solid #fde68a; font-size: 13px; }
  .cert-title { margin-bottom: 8px; word-break: break-word; }
  .cert-actions { display: flex; gap: 8px; }
  .cert-actions a { flex: 1; text-align: center; padding: 8px 10px; color: #fff; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 12.5px; }
  .btn-view { background: #1a73e8; }
  .btn-dl { background: #188038; }
  .btn-open { background: #d97706; }
  #logs { margin-top: 14px; background: #111; color: #0f0; padding: 12px; border-radius: 8px; font-family: monospace; font-size: 12px; height: 260px; overflow-y: auto; white-space: pre-wrap; }
</style>
</head>
<body>
<div class="card">
  <h2>🤖 Digital Amhara Bot (3 ኮርስ + ቀጥታ PDF)</h2>
  <div id="run-badge">⚪ ዝግጁ ነው (Refresh ብታደርግም መረጃህ አይጠፋም)</div>
  <button class="btn-test" onclick="testConn()">🔍 ግንኙነት ፈትሽ (Test Connection)</button>

  <label>Email / Username:</label>
  <input id="email" type="text" autocomplete="off" placeholder="motta_sec91_@gmail.com">

  <label>Password:</label>
  <input id="password" type="password" autocomplete="new-password" placeholder="••••••••">
  <div class="hint">Refresh ብታደርግ የጻፍከው አይጠፋም። የሌላ ሰው Email/Password ስትቀይር ራሱ ለአዲሱ ሰው ይጀምራል።</div>

  <label>የኮርስ ሊንኮች (ባዶ ከተውከው 3ቱንም ኮርሶች ራሱ ያገኛል):</label>
  <textarea id="courses" rows="2" placeholder="ባዶ ተወው (ወይም የኮርስ ሊንኮችን በየመስመሩ አስገባ)"></textarea>

  <label>Gemini API Keys (ብዙ ካለህ በየመስመሩ - Refresh ስታደርግ አይጠፋም):</label>
  <textarea id="keys" rows="3" placeholder="AIza... ወይም AQ..."></textarea>

  <label class="check-row">
    <input id="autodl" type="checkbox" checked>
    <span>እያንዳንዱ ኮርስ ሲያልቅ ሰርተፍኬቱን በራሱ አውርድ (Auto-Download)</span>
  </label>

  <div class="row">
    <button id="btn-start" class="btn-start" onclick="startBot()">▶️ ጀምር</button>
    <button id="btn-stop" class="btn-stop" onclick="stopBot()">⏹️ አቁም</button>
  </div>
  <button class="btn-reset" onclick="resetSession()">🔄 አዲስ ሰው (Email/Pass እና ሰርተፍኬት አጽዳ — API Keys ይቆያሉ)</button>

  <div id="certs-box">
    <h3>🎓 የተገኙ ሰርተፍኬቶች (እይ / አውርድ)</h3>
    <div id="certs-list"></div>
  </div>

  <div id="logs"></div>
</div>

<script>
const FIELDS = ['email', 'password', 'courses', 'keys'];
const autoDownloaded = new Set(JSON.parse(localStorage.getItem('dlbot_autodl_ids') || '[]'));

function loadSavedInputs() {
  FIELDS.forEach(id => {
    const val = localStorage.getItem('dlbot_' + id);
    if (val !== null) document.getElementById(id).value = val;
    document.getElementById(id).addEventListener('input', e => {
      localStorage.setItem('dlbot_' + id, e.target.value);
    });
  });
  const ad = localStorage.getItem('dlbot_autodl');
  if (ad !== null) document.getElementById('autodl').checked = (ad === '1');
  document.getElementById('autodl').addEventListener('change', e => {
    localStorage.setItem('dlbot_autodl', e.target.checked ? '1' : '0');
  });
}

function triggerDownload(url, filename) {
  const a = document.createElement('a');
  a.href = url;
  a.download = filename || 'certificate.pdf';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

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
  document.getElementById('email').value = '';
  document.getElementById('password').value = '';
  localStorage.removeItem('dlbot_email');
  localStorage.removeItem('dlbot_password');
  autoDownloaded.clear();
  localStorage.setItem('dlbot_autodl_ids', '[]');
  document.getElementById('certs-box').style.display = 'none';
  document.getElementById('certs-list').innerHTML = '';
  fetchLogs();
}

let lastCertJson = '';
async function fetchLogs() {
  try {
    const res = await fetch('/status');
    const data = await res.json();

    const badge = document.getElementById('run-badge');
    const startBtn = document.getElementById('btn-start');
    if (data.running) {
      badge.className = 'active';
      badge.textContent = '🟢 ቦቱ አሁን እየሰራ ነው (' + (data.current_user || '') + ') — Refresh ብታደርግም አይቆምም!';
      startBtn.disabled = true;
    } else {
      badge.className = '';
      badge.textContent = '⚪ ዝግጁ ነው (መረጃህ ተቀምጧል)';
      startBtn.disabled = false;
    }

    const box = document.getElementById('logs');
    const atBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 40;
    box.textContent = data.logs.join('\\n');
    if (atBottom) box.scrollTop = box.scrollHeight;

    const cbox = document.getElementById('certs-box');
    const clist = document.getElementById('certs-list');
    const curCertJson = JSON.stringify(data.certs || []);
    if (curCertJson !== lastCertJson) {
      lastCertJson = curCertJson;
      if (data.certs && data.certs.length > 0) {
        cbox.style.display = 'block';
        clist.innerHTML = data.certs.map(c => {
          if (c.is_pdf) {
            return `<div class="cert-item">
              <div class="cert-title"><b>${c.user}</b> — ${c.course}</div>
              <div class="cert-actions">
                <a class="btn-view" href="${c.view_url}" target="_blank">👁️ እይ (View)</a>
                <a class="btn-dl" href="${c.url}" download="${c.filename || 'cert.pdf'}">⬇️ PDF አውርድ</a>
              </div>
            </div>`;
          }
          return `<div class="cert-item">
            <div class="cert-title"><b>${c.user}</b> — ${c.course}</div>
            <div class="cert-actions">
              <a class="btn-open" href="${c.url}" target="_blank">🔗 ገጹን ክፈት</a>
            </div>
          </div>`;
        }).join('');

        if (document.getElementById('autodl').checked) {
          data.certs.forEach(c => {
            if (c.is_pdf && c.id && !autoDownloaded.has(c.id)) {
              autoDownloaded.add(c.id);
              localStorage.setItem('dlbot_autodl_ids', JSON.stringify(Array.from(autoDownloaded)));
              triggerDownload(c.url, c.filename);
            }
          });
        }
      } else {
        cbox.style.display = 'none';
        clist.innerHTML = '';
      }
    }
  } catch (e) {}
}

loadSavedInputs();
setInterval(fetchLogs, 2500);
fetchLogs();
</script>
</body>
</html>
"""

def is_cert_url(url):
    u = (url or "").lower()
    return any(k in u for k in [
        "/mod/customcert/",
        "/mod/certificate/",
        "/mod/simplecertificate/",
        "/mod/coursecertificate/"
    ])

def is_pdf_response(resp):
    if not resp or resp.status_code != 200:
        return False
    ct = (resp.headers.get("Content-Type") or "").lower()
    return ("application/pdf" in ct) or (resp.content[:4] == b"%PDF")

def safe_filename(text):
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "cert")).strip("_")[:40] or "cert"

def save_pdf_cert(username, course_label, pdf_bytes):
    for existing in state["certs"]:
        if existing.get("user") == username and existing.get("course") == course_label and existing.get("is_pdf"):
            return
    cid = uuid.uuid4().hex[:10]
    fname = f"{safe_filename(username.split('@')[0])}_{safe_filename(course_label)}.pdf"
    fpath = os.path.join(CERT_DIR, f"{cid}_{fname}")
    try:
        with open(fpath, "wb") as f:
            f.write(pdf_bytes)
    except Exception:
        fpath = ""
    cert_files[cid] = {"filename": fname, "data": pdf_bytes, "path": fpath}
    state["certs"].append({
        "id": cid,
        "user": username,
        "course": course_label,
        "filename": fname,
        "url": f"/download_cert/{cid}",
        "view_url": f"/view_cert/{cid}",
        "is_pdf": True
    })
    log(f"✅ PDF ሰርተፍኬት ወርዷል ({course_label})! ከላይ ቢጫው ሳጥን ላይ '👁️ እይ' ወይም '⬇️ PDF አውርድ' ንካ።")

def extract_sesskey(html_text):
    m = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html_text or "")
    if m:
        return m.group(1)
    m = re.search(r'sesskey=([a-zA-Z0-9_-]+)', html_text or "")
    return m.group(1) if m else ""

def ask_gemini(keys, key_state, prompt):
    models = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-2.0-flash"]
    for _ in range(len(keys)):
        idx = key_state["idx"] % len(keys)
        api_key = keys[idx]
        model_idx = key_state.get("model_idx", 0) % len(models)
        model_name = models[model_idx]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        for _ in range(3):
            if not state["running"]:
                return None
            try:
                r = requests.post(url, json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.1}
                }, timeout=25)
                data = r.json()
                if r.status_code == 404:
                    key_state["model_idx"] = (model_idx + 1) % len(models)
                    model_name = models[key_state["model_idx"]]
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
                    continue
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
                    log(f"❌ Gemini ስህተት (Key #{idx+1}): {data['error'].get('message')}")
                    if len(keys) > 1:
                        key_state["idx"] = (idx + 1) % len(keys)
                    break
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
            except Exception as e:
                log(f"⚠️ Gemini ግንኙነት ስህተት: {e}")
                time.sleep(5)
    return None

def find_user_courses(s, manual_courses, sesskey=""):
    if manual_courses:
        return [c.strip() for c in re.split(r"[\n,\s]+", manual_courses) if c.strip()]

    found = []
    seen_ids = set()

    if sesskey:
        try:
            ajax_url = f"https://digitalamhara.et/dl/lib/ajax/service.php?sesskey={sesskey}&info=core_course_get_enrolled_courses_by_timeline_classification"
            payload = [{
                "index": 0,
                "methodname": "core_course_get_enrolled_courses_by_timeline_classification",
                "args": {
                    "offset": 0,
                    "limit": 24,
                    "classification": "all",
                    "sort": "fullname"
                }
            }]
            ar = s.post(ajax_url, json=payload, timeout=25, verify=False)
            adata = ar.json()
            if isinstance(adata, list) and adata and not adata[0].get("error"):
                courses_arr = adata[0].get("data", {}).get("courses", [])
                for c in courses_arr:
                    cid = str(c.get("id", ""))
                    if cid and cid != "1" and cid not in seen_ids:
                        seen_ids.add(cid)
                        found.append(f"https://digitalamhara.et/dl/course/view.php?id={cid}")
        except Exception:
            pass

    pages = [
        "https://digitalamhara.et/dl/grade/report/overview/index.php",
        "https://digitalamhara.et/dl/user/profile.php",
        "https://digitalamhara.et/dl/my/courses.php",
        "https://digitalamhara.et/dl/my/"
    ]
    for page_url in pages:
        try:
            r = s.get(page_url, timeout=25, verify=False)
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                m = re.search(r"/course/view\.php\?id=(\d+)", href)
                if not m:
                    m = re.search(r"/grade/report/user/index\.php\?id=(\d+)", href)
                if not m:
                    m = re.search(r"[?&]course=(\d+)", href)
                if m:
                    cid = m.group(1)
                    if cid != "1" and cid not in seen_ids:
                        seen_ids.add(cid)
                        found.append(f"https://digitalamhara.et/dl/course/view.php?id={cid}")
        except Exception:
            pass
    return found

def try_manual_mark_done(s, act, sesskey):
    btn = act.select_one("button[data-action='toggle-manual-completion']")
    if not btn or not sesskey:
        return False
    toggled = btn.get("data-toggletype", "")
    if "undo" in toggled.lower():
        return False
    cmid = btn.get("data-cmid")
    if not cmid:
        return False
    try:
        ajax_url = f"https://digitalamhara.et/dl/lib/ajax/service.php?sesskey={sesskey}&info=core_completion_update_activity_completion_status_manually"
        payload = [{
            "index": 0,
            "methodname": "core_completion_update_activity_completion_status_manually",
            "args": {"cmid": int(cmid), "completed": True}
        }]
        s.post(ajax_url, json=payload, timeout=20, verify=False)
        return True
    except Exception:
        return False

def complete_feedback_activity(s, url):
    try:
        r = s.get(url, timeout=25, verify=False)
        soup = BeautifulSoup(r.text, "html.parser")
        complete_link = soup.find("a", href=re.compile(r"complete\.php"))
        if not complete_link:
            return
        fr = s.get(urljoin(r.url, complete_link["href"]), timeout=25, verify=False)
        fsoup = BeautifulSoup(fr.text, "html.parser")
        form = fsoup.find("form", action=re.compile(r"complete\.php"))
        if not form:
            return
        data = {}
        for inp in form.find_all("input"):
            name = inp.get("name")
            if not name:
                continue
            itype = (inp.get("type") or "").lower()
            if itype == "hidden":
                data[name] = inp.get("value", "")
            elif itype == "radio":
                data[name] = inp.get("value", "1")
            elif itype == "checkbox":
                data[name] = inp.get("value", "1")
            elif itype == "text":
                data[name] = "Very good course"
            elif itype == "submit" and "cancel" not in name.lower():
                data[name] = inp.get("value", "Submit")
        for ta in form.find_all("textarea"):
            if ta.get("name"):
                data[ta["name"]] = "Very helpful and informative course."
        for sel in form.find_all("select"):
            if sel.get("name"):
                opts = [o.get("value") for o in sel.find_all("option") if o.get("value") and o.get("value") != "0"]
                if opts:
                    data[sel["name"]] = opts[-1]
        s.post(urljoin(fr.url, form.get("action") or fr.url), data=data, timeout=25, verify=False)
    except Exception:
        pass

def complete_book_or_lesson(s, url):
    try:
        r = s.get(url, timeout=25, verify=False)
        if "/mod/book/" in url:
            visited = {r.url}
            for _ in range(25):
                if not state["running"]:
                    break
                soup = BeautifulSoup(r.text, "html.parser")
                nxt = soup.select_one("a.booknext, a[title*='Next']")
                if not nxt or not nxt.get("href"):
                    break
                next_url = urljoin(r.url, nxt["href"])
                if next_url in visited:
                    break
                visited.add(next_url)
                r = s.get(next_url, timeout=25, verify=False)
                time.sleep(0.2)
    except Exception:
        pass

def claim_course_cert(s, username, course_label, cert_url):
    log(f"🎓 ሰርተፍኬት እየወረደ ነው ({course_label})...")
    try:
        r = s.get(cert_url, timeout=30, verify=False)
        if is_pdf_response(r):
            save_pdf_cert(username, course_label, r.content)
            return

        soup = BeautifulSoup(r.text, "html.parser")

        if "/mod/customcert/view.php" in cert_url:
            sep = "&" if "?" in cert_url else "?"
            pr = s.get(f"{cert_url}{sep}downloadown=1", timeout=30, verify=False)
            if is_pdf_response(pr):
                save_pdf_cert(username, course_label, pr.content)
                return

        for form in soup.find_all("form"):
            action = urljoin(r.url, form.get("action") or r.url)
            if any(bad in action.lower() for bad in ["logout", "search", "login"]):
                continue
            method = (form.get("method") or "post").lower()
            fdata = {}
            for inp in form.find_all(["input", "button"]):
                name = inp.get("name")
                if name:
                    fdata[name] = inp.get("value", "")
            if not fdata:
                continue
            pr = s.get(action, params=fdata, timeout=30, verify=False) if method == "get" else s.post(action, data=fdata, timeout=30, verify=False)
            if is_pdf_response(pr):
                save_pdf_cert(username, course_label, pr.content)
                return

        for a in soup.find_all("a", href=True):
            h = a["href"]
            hl = h.lower()
            if any(k in hl for k in ["downloadown", "downloadissue", "action=get", "pluginfile.php", "tool/certificate/view.php", "issue", ".pdf"]):
                full = urljoin(r.url, h)
                pr = s.get(full, timeout=30, verify=False)
                if is_pdf_response(pr):
                    save_pdf_cert(username, course_label, pr.content)
                    return

        for tag in soup.find_all(["iframe", "object", "embed"]):
            src = tag.get("src") or tag.get("data")
            if src:
                full = urljoin(r.url, src)
                pr = s.get(full, timeout=30, verify=False)
                if is_pdf_response(pr):
                    save_pdf_cert(username, course_label, pr.content)
                    return

        log(f"⚠️ [{course_label}] PDF በቀጥታ አልወረደም (ምናልባት የኮርሱ ቅድመ-ሁኔታ ወይም የማለፊያ ነጥብ ገና አልተሟላም)።")
        state["certs"].append({
            "id": uuid.uuid4().hex[:8],
            "user": username,
            "course": f"{course_label} (ገጽ)",
            "url": r.url,
            "is_pdf": False
        })
    except Exception as e:
        log(f"❌ [{course_label}] ሰርተፍኬት ማውረድ ስህተት: {e}")

def check_my_certificates_page(s, username):
    try:
        r = s.get("https://digitalamhara.et/dl/admin/tool/certificate/my.php", timeout=25, verify=False)
        if r.status_code != 200:
            return
        soup = BeautifulSoup(r.text, "html.parser")
        for idx, a in enumerate(soup.find_all("a", href=True), start=1):
            hl = a["href"].lower()
            if "pluginfile.php" in hl or "view.php?code=" in hl or ".pdf" in hl:
                full = urljoin(r.url, a["href"])
                pr = s.get(full, timeout=30, verify=False)
                if is_pdf_response(pr):
                    save_pdf_cert(username, f"Certificate_{idx}", pr.content)
    except Exception:
        pass

def is_activity_done(act):
    txt = act.get_text(" ", strip=True)
    if re.search(r"\bTo do\b|\bFailed\b", txt, re.I):
        return False
    if re.search(r"\bDone\b", txt):
        return True
    if act.select_one(".badge-success, .alert-success, [data-toggletype='manual:undo']"):
        return True
    return False

def solve_quiz(s, href, title, course_label, keys, key_state):
    qr = s.get(href, timeout=25, verify=False)
    qtxt_page = qr.text
    if "Done: Receive a passing grade" in qtxt_page or "No more attempts are allowed" in qtxt_page:
        log(f"✅ ቀድሞ ታልፏል: {title}")
        return True

    qsoup = BeautifulSoup(qtxt_page, "html.parser")
    ar = None

    cont = qsoup.find("a", href=re.compile(r"attempt\.php"))
    if cont:
        ar = s.get(urljoin(qr.url, cont["href"]), timeout=25, verify=False)
    else:
        form = qsoup.find("form", action=re.compile(r"startattempt\.php"))
        if not form:
            return True
        fdata = {i["name"]: i.get("value", "") for i in form.find_all("input") if i.get("name")}
        ar = s.post(urljoin(qr.url, form["action"]), data=fdata, timeout=25, verify=False)

    if ar and "startattempt.php" in ar.url:
        psoup = BeautifulSoup(ar.text, "html.parser")
        pform = psoup.find("form", action=re.compile(r"startattempt\.php"))
        if pform:
            pdata = {i["name"]: i.get("value", "") for i in pform.find_all("input") if i.get("name")}
            pdata["preflightcheck"] = "1"
            ar = s.post(urljoin(ar.url, pform["action"]), data=pdata, timeout=25, verify=False)

    page_guard = 0
    while state["running"] and ar and "attempt.php" in ar.url and page_guard < 60:
        page_guard += 1
        asoup = BeautifulSoup(ar.text, "html.parser")
        aform = asoup.find("form", id="responseform")
        if not aform:
            break

        post_data = {}
        next_val = "Next page"
        for inp in aform.find_all("input"):
            name = inp.get("name")
            if not name:
                continue
            itype = (inp.get("type") or "").lower()
            if itype == "hidden":
                post_data[name] = inp.get("value", "")
            elif itype == "submit" and name == "next":
                next_val = inp.get("value", "Next page")

        for q in asoup.select(".que"):
            if not state["running"]:
                return False
            qtext_el = q.select_one(".qtext")
            if not qtext_el:
                continue
            qtext = qtext_el.get_text(" ", strip=True)

            inputs = [i for i in q.select(".answer input[type='radio'], .answer input[type='checkbox']") if i.get("value") != "-1"]
            if inputs:
                is_multi = inputs[0].get("type") == "checkbox"
                opts = []
                for idx, inp_el in enumerate(inputs):
                    lbl = inp_el.find_parent("div") or inp_el.find_parent("label")
                    opts.append(f"{idx+1}. {lbl.get_text(' ', strip=True) if lbl else ''}")
                prompt = (
                    f"You are an expert tutor. Pick the exact correct option number{'(s) separated by commas' if is_multi else ''}. "
                    f"Reply ONLY with the number(s).\n\nQuestion:\n{qtext}\n\nOptions:\n" + "\n".join(opts)
                )
                log(f"🤖 [{course_label}] ጥያቄ እየተመለሰ ነው: {qtext[:38]}...")
                ans = ask_gemini(keys, key_state, prompt)
                if not ans:
                    state["running"] = False
                    return False
                nums = [int(n) - 1 for n in re.findall(r"\d+", ans)] or [0]
                if not is_multi:
                    nums = [nums[0]]
                for pick in nums:
                    if 0 <= pick < len(inputs):
                        post_data[inputs[pick]["name"]] = inputs[pick].get("value", "1")
                time.sleep(2.2)
                continue

            selects = q.select(".answer select")
            if selects:
                for sel in selects:
                    row = sel.find_parent("tr")
                    row_txt = row.select_one(".text").get_text(" ", strip=True) if row and row.select_one(".text") else ""
                    opts = [o for o in sel.find_all("option") if o.get("value") and o.get("value") != "0"]
                    opts_str = "\n".join([f"{i+1}. {o.get_text(strip=True)}" for i, o in enumerate(opts)])
                    prompt = f"Match the correct option number. Reply ONLY with the number.\nContext: {qtext}\nItem: {row_txt}\nOptions:\n{opts_str}"
                    log(f"🤖 [{course_label}] Matching ጥያቄ እየተመለሰ ነው...")
                    ans = ask_gemini(keys, key_state, prompt)
                    if not ans:
                        state["running"] = False
                        return False
                    m = re.search(r"\d+", ans)
                    pick = int(m.group()) - 1 if m else 0
                    if 0 <= pick < len(opts):
                        post_data[sel["name"]] = opts[pick]["value"]
                    time.sleep(2.2)
                continue

            txt_inps = q.select(".answer input[type='text'], .answer textarea")
            for ti in txt_inps:
                if not ti.get("name"):
                    continue
                prompt = f"Give a concise, exact correct answer to this question:\n{qtext}"
                log(f"🤖 [{course_label}] የጽሁፍ ጥያቄ እየተመለሰ ነው...")
                ans = ask_gemini(keys, key_state, prompt)
                if not ans:
                    state["running"] = False
                    return False
                post_data[ti["name"]] = ans.strip()[:300]
                time.sleep(2.2)

        post_data["next"] = next_val
        ar = s.post(urljoin(ar.url, aform["action"]), data=post_data, timeout=25, verify=False)

    if ar and "summary.php" in ar.url:
        ssoup = BeautifulSoup(ar.text, "html.parser")
        sform = ssoup.find("form", action=re.compile(r"processattempt\.php"))
        if sform:
            sdata = {i["name"]: i.get("value", "") for i in sform.find_all("input") if i.get("name")}
            sdata["finishattempt"] = "1"
            s.post(urljoin(ar.url, sform["action"]), data=sdata, timeout=25, verify=False)
            log(f"📤 [{course_label}] Quiz ተልኳል (Submitted): {title}")

    check_r = s.get(href, timeout=25, verify=False)
    if "Failed: Receive a passing grade" in check_r.text or "To do: Receive a passing grade" in check_r.text:
        log(f"⚠️ [{course_label}] '{title}' የማለፊያ ነጥብ አልሞላም፤ ዳግም ይሞከራል...")
        return False
    log(f"✅ [{course_label}] '{title}' ተጠናቋል!")
    return True

def process_single_course(s, username, course_url, course_num, keys, key_state):
    course_label = f"Course {course_num}"
    log(f"📘 [{username}] {course_label} እየተከፈተ ነው...")
    passed_quizzes = set()
    quiz_tries = {}
    visited_urls = set()
    cert_urls = []
    c_title_set = False

    for _round in range(25):
        if not state["running"]:
            break
        r = s.get(course_url, timeout=25, verify=False)
        sesskey = extract_sesskey(r.text)
        soup = BeautifulSoup(r.text, "html.parser")
        if not c_title_set:
            h1 = soup.find("h1")
            if h1 and h1.get_text(strip=True):
                course_label = h1.get_text(" ", strip=True)[:30]
            c_title_set = True

        activities = soup.select("li.activity, .activity-item")
        did_something = False

        for act in activities:
            if not state["running"]:
                break
            if try_manual_mark_done(s, act, sesskey):
                did_something = True

            link = act.select_one("a.aalink, .activityname a, .activityinstance a")
            if not link or not link.get("href"):
                continue
            href = urljoin(course_url, link["href"])
            title = link.get_text(" ", strip=True)[:38]

            if is_cert_url(href) or ("/mod/" in href and re.search(r"certificate|ሰርተፍኬት", title, re.I)):
                if href not in cert_urls:
                    cert_urls.append(href)
                continue

            if "/mod/quiz/view.php" in href:
                if href in passed_quizzes:
                    continue
                if is_activity_done(act):
                    passed_quizzes.add(href)
                    continue
                tries = quiz_tries.get(href, 0)
                if tries >= 3:
                    passed_quizzes.add(href)
                    continue
                quiz_tries[href] = tries + 1
                log(f"📝 [{course_label}] Quiz #{tries+1}: {title}")
                ok = solve_quiz(s, href, title, course_label, keys, key_state)
                if ok:
                    passed_quizzes.add(href)
                did_something = True
                break

            if "/mod/feedback/" in href and href not in visited_urls and not is_activity_done(act):
                log(f"📋 [{course_label}] Feedback እየተሞላ ነው: {title}")
                complete_feedback_activity(s, href)
                visited_urls.add(href)
                did_something = True
                time.sleep(0.4)
                continue

            if href not in visited_urls and not is_activity_done(act):
                log(f"📚 [{course_label}] እየተነበበ ነው: {title}")
                complete_book_or_lesson(s, href)
                visited_urls.add(href)
                did_something = True
                time.sleep(0.4)

        if not did_something:
            break

    if state["running"]:
        r = s.get(course_url, timeout=25, verify=False)
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = urljoin(course_url, a["href"])
            txt = a.get_text(" ", strip=True)
            if is_cert_url(href) or ("/mod/" in href and re.search(r"certificate|ሰርተፍኬት", txt, re.I)):
                if href not in cert_urls:
                    cert_urls.append(href)

        if cert_urls:
            for c_idx_u, cu in enumerate(cert_urls):
                lbl = course_label if c_idx_u == 0 else f"{course_label}_{c_idx_u+1}"
                claim_course_cert(s, username, lbl, cu)
        else:
            log(f"ℹ️ [{course_label}] የሰርተፍኬት ሊንክ በዚህ ኮርስ ገጽ ላይ አልተገኘም።")
        log(f"✅ [{username}] {course_label} ሙሉ በሙሉ ተጠናቋል!")

def run_worker(username, password, manual_courses, keys):
    state["running"] = True
    state["current_user"] = username
    login_url = "https://digitalamhara.et/dl/login/index.php"
    key_state = {"idx": 0, "model_idx": 0}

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

        sesskey = extract_sesskey(r.text)
        log(f"✅ [{username}] Login ተሳክቷል!")
        courses = find_user_courses(s, manual_courses, sesskey)
        if not courses:
            courses = [
                "https://digitalamhara.et/dl/course/view.php?id=2",
                "https://digitalamhara.et/dl/course/view.php?id=3",
                "https://digitalamhara.et/dl/course/view.php?id=4"
            ]

        log(f"📚 [{username}] {len(courses)} ኮርስ(ሶች) ተገኝተዋል፤ ሁሉም በተራ ይሰራሉ።")
        for c_idx, c_url in enumerate(courses, start=1):
            if not state["running"]:
                break
            process_single_course(s, username, c_url, c_idx, keys, key_state)

        if state["running"] and not any(c.get("is_pdf") for c in state["certs"]):
            check_my_certificates_page(s, username)

        log(f"🎉 [{username}] ሁሉም ኮርሶች ተጠናቀዋል! ከላይ ቢጫው ሳጥን ውስጥ ሰርተፍኬቶቹን ይመልከቱ።")
    except Exception as e:
        log(f"❌ ስህተት ተፈጥሯል: {e}")
    finally:
        state["running"] = False

def get_cert_item(cid):
    item = cert_files.get(cid)
    if item:
        return item
    for fname in os.listdir(CERT_DIR):
        if fname.startswith(f"{cid}_"):
            fpath = os.path.join(CERT_DIR, fname)
            with open(fpath, "rb") as f:
                return {"filename": fname[len(cid)+1:], "data": f.read()}
    return None

@app.route("/")
def index():
    return render_template_string(HTML)

@app.route("/download_cert/<cid>")
def download_cert(cid):
    item = get_cert_item(cid)
    if not item:
        return "ሰርተፍኬቱ አልተገኘም (እባክዎ ቦቱን እንደገና ያስጀምሩ)።", 404
    return Response(
        item["data"],
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{item["filename"]}"'}
    )

@app.route("/view_cert/<cid>")
def view_cert(cid):
    item = get_cert_item(cid)
    if not item:
        return "ሰርተፍኬቱ አልተገኘም።", 404
    return Response(
        item["data"],
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{item["filename"]}"'}
    )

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
        cert_files.clear()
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
    state["current_user"] = ""
    state["last_user_sig"] = ""
    state["certs"] = []
    cert_files.clear()
    state["logs"] = ["🔄 ታሪክና የሰርተፍኬት ዝርዝር ጸድቷል። አዲስ Email እና Password አስገብተህ ጀምር (API Keys አልጠፉም)።"]
    return jsonify({"ok": True})

@app.route("/status")
def status():
    return jsonify(state)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
