import os
import io
import gc
import re
import time
import uuid
import json
import zipfile
import difflib
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin
import requests
from requests.adapters import HTTPAdapter
import urllib3
from bs4 import BeautifulSoup
from flask import Flask, request, jsonify, render_template_string, Response

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

try:
    import lxml  # noqa: F401
    BS_PARSER = "lxml"
except Exception:
    BS_PARSER = "html.parser"

app = Flask(__name__)

CERT_DIR = "/tmp/dl_bot_certs"
STATE_FILE = "/tmp/dl_bot_state.json"
QCACHE_FILE = "/tmp/dl_bot_qcache.json"
os.makedirs(CERT_DIR, exist_ok=True)

state_lock = threading.Lock()
cache_lock = threading.Lock()
ai_lock = threading.Lock()
inflight_lock = threading.Lock()

quiz_sem = threading.Semaphore(18)
note_sem = threading.Semaphore(12)

global_qcache = {}
provisional_qcache = {}
inflight_questions = {}

CEREBRAS_MODELS = [
    "llama-3.3-70b",
    "llama3.1-8b"
]
GROQ_MODELS = [
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "llama-3.1-8b-instant"
]
OPENROUTER_MODELS = [
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemini-2.0-flash-exp:free",
    "qwen/qwen3-32b:free",
    "openrouter/free"
]
GEMINI_MODELS = [
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-3.5-flash-lite"
]

dead_pairs = set()
pair_cooldown = {}

state = {
    "running": False,
    "aborted_reason": "",
    "base_url": os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/"),
    "users": [],
    "certs": [],
    "logs": ["ዝግጁ ነው። Email/Password እና API Key አስገብተህ '▶️ ሁሉንም ጀምር' ንካ (ሁሉም ኖቶች 100% ይታያሉ)።"]
}

def make_soup(html_text):
    return BeautifulSoup(html_text, BS_PARSER)

def load_qcache():
    global global_qcache
    try:
        if os.path.exists(QCACHE_FILE):
            with open(QCACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                global_qcache = data
    except Exception:
        global_qcache = {}

def save_qcache():
    try:
        with cache_lock:
            snap = dict(global_qcache)
        with open(QCACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False)
    except Exception:
        pass

def save_state_disk():
    try:
        with state_lock:
            snap = {
                "users": state["users"],
                "certs": state["certs"],
                "logs": state["logs"][-160:]
            }
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False)
    except Exception:
        pass

def load_state_disk():
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                snap = json.load(f)
            state["users"] = snap.get("users", [])
            state["certs"] = snap.get("certs", [])
            if snap.get("logs"):
                state["logs"] = snap["logs"]
    except Exception:
        pass

load_qcache()
load_state_disk()

def log(msg):
    t = time.strftime("%H:%M:%S")
    with state_lock:
        state["logs"].append(f"[{t}] {msg}")
        if len(state["logs"]) > 350:
            state["logs"] = state["logs"][-350:]

def update_user_status(email, status=None, step=None, error=None, notes=None, quizzes=None, inc_cert=False):
    with state_lock:
        for u in state["users"]:
            if u["email"] == email:
                if status is not None:
                    u["status"] = status
                if step is not None:
                    u["step"] = step
                if error is not None:
                    u["error"] = error
                if notes is not None:
                    u["notes"] = notes
                if quizzes is not None:
                    u["quizzes"] = quizzes
                if inc_cert:
                    u["certs_count"] = sum(
                        1 for c in state["certs"] if c.get("user") == email and c.get("is_pdf")
                    )
                break

def set_external_base_url(req):
    env_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if env_url:
        state["base_url"] = env_url
        return
    try:
        host = (req.host or "").strip()
        if host and "127.0.0.1" not in host and "localhost" not in host:
            scheme = req.headers.get("X-Forwarded-Proto", "https")
            if "onrender.com" in host:
                scheme = "https"
            state["base_url"] = f"{scheme}://{host}".rstrip("/")
    except Exception:
        pass

def make_session(pool_size=16, verify=False):
    s = requests.Session()
    s.verify = verify
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive"
    })
    return s

def keep_alive_loop():
    """Chrome ቢዘጋም Render Free Tier እንዳይተኛ በየ2 ደቂቃ በውጭ HTTPS ራሱን ይቀሰቅሳል።"""
    while state["running"]:
        for _ in range(120):
            if not state["running"]:
                return
            time.sleep(1)
        base = state.get("base_url") or os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
        if base and base.startswith("http"):
            try:
                requests.get(f"{base}/ping", timeout=10, verify=False)
            except Exception:
                pass

HTML = """
<!DOCTYPE html>
<html lang="am">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Digital Amhara Bot TurboJet v7 (100% ኖት + 1-POST ፈጣን)</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, sans-serif; background: #f4f6f9; margin: 0; padding: 12px; color: #222; }
  .card { max-width: 560px; margin: auto; background: #fff; padding: 16px; border-radius: 14px; box-shadow: 0 2px 12px rgba(0,0,0,0.08); }
  h2 { margin: 0 0 8px 0; color: #1a73e8; font-size: 17px; }
  #run-badge { padding: 9px 12px; border-radius: 8px; font-size: 12.5px; font-weight: bold; margin-bottom: 8px; background: #e8f0fe; color: #174ea6; line-height: 1.4; }
  #run-badge.active { background: #e6f4ea; color: #137333; border: 1px solid #34a853; }
  #run-badge.error { background: #fce8e6; color: #c5221f; border: 1px solid #d93025; }
  .note-lock { padding: 7px 10px; border-radius: 7px; font-size: 12px; font-weight: bold; background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; margin-bottom: 8px; }
  .meta-bar { display: flex; justify-content: space-between; font-size: 11.5px; color: #444; background: #f8f9fa; padding: 7px 10px; border-radius: 7px; margin-bottom: 8px; border: 1px solid #e5e7eb; }
  .cache-bar { display: flex; gap: 6px; margin-bottom: 8px; }
  .cache-bar a, .cache-bar label { flex: 1; text-align: center; padding: 7px 8px; border-radius: 7px; font-size: 11.5px; font-weight: bold; cursor: pointer; text-decoration: none; margin: 0; }
  .btn-exp { background: #0f766e; color: #fff; }
  .btn-imp { background: #475569; color: #fff; }
  .hint { font-size: 11.5px; color: #555; margin-top: 3px; line-height: 1.35; }
  label { display: block; font-size: 13px; margin-top: 11px; font-weight: bold; }
  input[type="text"], input[type="password"], textarea, select { width: 100%; padding: 9px 10px; margin-top: 4px; border: 1px solid #ccc; border-radius: 8px; font-size: 13.5px; background: #fff; }
  .acc-box { margin-top: 6px; border: 1px solid #e2e8f0; border-radius: 10px; padding: 8px; background: #fafbfc; }
  .acc-row { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; }
  .acc-row input { margin-top: 0; padding: 8px; font-size: 13px; }
  .acc-row .acc-email { flex: 1.3; }
  .acc-row .acc-pass { flex: 1; }
  .acc-del { flex: 0 0 auto; width: 34px; height: 34px; padding: 0; background: #fee2e2; color: #b91c1c; border: 1px solid #fecaca; border-radius: 7px; font-size: 14px; font-weight: bold; cursor: pointer; }
  .acc-tools { display: flex; gap: 6px; margin-top: 6px; }
  .btn-sub { flex: 1; padding: 8px; border: none; border-radius: 7px; font-size: 12.5px; font-weight: bold; cursor: pointer; color: #fff; }
  .btn-add { background: #1a73e8; }
  .btn-bulk { background: #6366f1; }
  #bulk-panel { display: none; margin-top: 8px; padding: 8px; background: #eef2ff; border-radius: 8px; border: 1px solid #c7d2fe; }
  .check-row { display: flex; align-items: center; gap: 8px; margin-top: 9px; font-size: 12.5px; font-weight: normal; }
  .check-row input { width: auto; margin: 0; }
  .row { display: flex; gap: 8px; margin-top: 12px; }
  button.main-btn { flex: 1; padding: 11px; border: none; border-radius: 8px; font-weight: bold; font-size: 14px; color: #fff; cursor: pointer; }
  button:disabled { opacity: 0.55; cursor: not-allowed; }
  .btn-test { background: #1a73e8; width: 100%; margin-bottom: 6px; padding: 9px; font-size: 13px; border: none; border-radius: 8px; color: #fff; font-weight: bold; cursor: pointer; }
  .btn-start { background: #188038; }
  .btn-stop { background: #d93025; }
  .btn-reset { background: #5f6368; width: 100%; margin-top: 8px; padding: 9px; font-size: 12.5px; border: none; border-radius: 8px; color: #fff; font-weight: bold; cursor: pointer; }
  #users-box { display: none; margin-top: 12px; padding: 10px; background: #eff6ff; border: 1px solid #93c5fd; border-radius: 10px; }
  #users-box h3 { margin: 0 0 7px 0; font-size: 13.5px; color: #1e40af; }
  .u-item { background: #fff; padding: 8px 10px; border-radius: 7px; margin-bottom: 6px; border: 1px solid #dbeafe; font-size: 12px; display: flex; justify-content: space-between; align-items: center; gap: 6px; }
  .u-left { word-break: break-word; flex: 1; }
  .u-step { color: #1d4ed8; font-size: 11.5px; margin-top: 2px; font-weight: 500; }
  .u-stats { color: #475569; font-size: 11px; margin-top: 2px; }
  .u-tag { white-space: nowrap; font-weight: bold; font-size: 11.5px; padding: 3px 8px; border-radius: 99px; background: #e5e7eb; }
  .u-tag.running { background: #dcfce7; color: #166534; }
  .u-tag.done { background: #dbeafe; color: #1e40af; }
  .u-tag.error { background: #fee2e2; color: #991b1b; }
  #certs-box { display: none; margin-top: 12px; padding: 11px; background: #fef3c7; border: 1px solid #f59e0b; border-radius: 10px; }
  .certs-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
  .certs-head h3 { margin: 0; font-size: 14px; color: #92400e; }
  .btn-zip { padding: 6px 10px; background: #b45309; color: #fff; text-decoration: none; border-radius: 6px; font-size: 12px; font-weight: bold; }
  .cert-item { background: #fff; padding: 9px; border-radius: 8px; margin-bottom: 7px; border: 1px solid #fde68a; font-size: 12.5px; }
  .cert-title { margin-bottom: 7px; word-break: break-word; }
  .cert-actions { display: flex; gap: 8px; }
  .cert-actions a { flex: 1; text-align: center; padding: 7px 9px; color: #fff; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 12.5px; }
  .btn-view { background: #1a73e8; }
  .btn-dl { background: #188038; }
  .btn-open { background: #d97706; }
  #logs { margin-top: 12px; background: #111; color: #0f0; padding: 10px; border-radius: 8px; font-family: monospace; font-size: 11.5px; height: 260px; overflow-y: auto; white-space: pre-wrap; word-break: break-word; }
</style>
</head>
<body>
<div class="card">
  <h2>⚡ Digital Amhara Bot TurboJet v7 (100% ኖት + ፈጣን)</h2>
  <div id="run-badge">⚪ ዝግጁ ነው (20 ጥያቄ በ1 POST ይልካል • Chrome ቢዘጋም አይቆምም!)</div>
  <div class="note-lock">📖 ሁሉም ኖቶች በግዴታ 100% ይታያሉ — አንድም ኖት ሳይታይ አይዘለልም!</div>
  <div class="meta-bar">
    <span>🧠 የተማሩ መልሶች: <b id="cache-cnt">0</b></span>
    <span>👥 ሰዎች: <b id="user-cnt-top">0</b></span>
    <span>🎓 PDF ሰርተፍኬቶች: <b id="cert-cnt-top">0</b></span>
  </div>
  <div class="cache-bar">
    <a class="btn-exp" href="/export_cache" download="dl_bot_answers.json">💾 መልሶችን አስቀምጥ (Backup)</a>
    <label class="btn-imp">📂 የተቀመጡ መልሶችን ጫን<input id="imp-file" type="file" accept=".json" style="display:none" onchange="importCacheFile(this)"></label>
  </div>
  <button class="btn-test" onclick="testConn()">🔍 ግንኙነት ፈትሽ (Test Connection)</button>

  <label>👥 የሰዎች አካውንቶች (Email እና Password):</label>
  <div class="acc-box">
    <div id="acc-list"></div>
    <div class="acc-tools">
      <button type="button" class="btn-sub btn-add" onclick="addAccountRow()">➕ ሌላ ሰው ጨምር</button>
      <button type="button" class="btn-sub btn-bulk" onclick="toggleBulk()">📋 በብዛት ለጥፍ (Bulk)</button>
    </div>
    <div id="bulk-panel">
      <textarea id="bulk-text" rows="3" placeholder="user1@gmail.com,pass123&#10;user2@gmail.com,pass456"></textarea>
      <button type="button" class="btn-sub btn-add" style="width:100%;margin-top:6px;" onclick="applyBulk()">✅ ወደ ዝርዝሩ ጨምር</button>
    </div>
  </div>

  <label>⚡ በአንድ ጊዜ የሚሰሩ ሰዎች (ለRender 3 በጣም ፈጣኑ ነው):</label>
  <select id="concurrency">
    <option value="1">1 ሰው በተራ</option>
    <option value="2">2 ሰዎች በአንድ ጊዜ</option>
    <option value="3" selected>3 ሰዎች በአንድ ጊዜ (ምርጥ • ፈጣን)</option>
    <option value="4">4 ሰዎች በአንድ ጊዜ</option>
    <option value="5">5 ሰዎች በአንድ ጊዜ</option>
  </select>

  <label>የኮርስ ሊንኮች (ባዶ ከተውከው 3ቱንም ኮርሶች ራሱ ያገኛል):</label>
  <textarea id="courses" rows="2" placeholder="ባዶ ተወው (ወይም አንድ ኮርስ ብቻ ከፈለግክ ሊንኩን አስገባ)"></textarea>

  <label>API Keys — Cerebras (<code>csk-...</code>) / Groq (<code>gsk_...</code>) / OpenRouter (<code>sk-or-...</code>) / Gemini:</label>
  <textarea id="keys" rows="3" placeholder="csk-... ወይም gsk_... ወይም sk-or-... ወይም AIza..."></textarea>

  <label class="check-row">
    <input id="autodl" type="checkbox" checked>
    <span>⬇️ እያንዳንዱ ኮርስ ሲያልቅ ሰርተፍኬቱን በራሱ አውርድ (Auto-Download)</span>
  </label>

  <div class="row">
    <button id="btn-start" class="main-btn btn-start" onclick="startBot()">▶️ ሁሉንም ጀምር</button>
    <button id="btn-stop" class="main-btn btn-stop" onclick="stopBot()">⏹️ አቁም</button>
  </div>
  <button class="btn-reset" onclick="resetSession()">🔄 አዲስ ዙር (አካውንቶችና ሰርተፍኬቶችን አጽዳ — API Keys እና መልሶች ይቆያሉ)</button>

  <div id="users-box">
    <h3>📊 የእያንዳንዱ ሰው Live ሁኔታ</h3>
    <div id="users-list"></div>
  </div>

  <div id="certs-box">
    <div class="certs-head">
      <h3>🎓 የተገኙ ሰርተፍኬቶች (<span id="cert-count">0</span>)</h3>
      <a class="btn-zip" href="/download_all_zip">📦 ሁሉንም በZIP አውርድ</a>
    </div>
    <div id="certs-list"></div>
  </div>

  <div id="logs"></div>
</div>

<script>
const autoDownloaded = new Set(JSON.parse(localStorage.getItem('dlbot_autodl_ids') || '[]'));

function saveAccountsToLocal() {
  const rows = [];
  document.querySelectorAll('.acc-row').forEach(r => {
    rows.push({
      email: r.querySelector('.acc-email').value,
      password: r.querySelector('.acc-pass').value
    });
  });
  localStorage.setItem('dlbot_accounts_v5', JSON.stringify(rows));
}

function addAccountRow(email = '', password = '') {
  const list = document.getElementById('acc-list');
  const div = document.createElement('div');
  div.className = 'acc-row';
  div.innerHTML = `
    <input type="text" class="acc-email" autocomplete="off" placeholder="Email (user@gmail.com)">
    <input type="password" class="acc-pass" autocomplete="new-password" placeholder="Password">
    <button type="button" class="acc-del" title="አጥፋ">✕</button>
  `;
  const eInp = div.querySelector('.acc-email');
  const pInp = div.querySelector('.acc-pass');
  eInp.value = email;
  pInp.value = password;
  eInp.addEventListener('input', saveAccountsToLocal);
  pInp.addEventListener('input', saveAccountsToLocal);
  div.querySelector('.acc-del').addEventListener('click', () => {
    div.remove();
    if (document.querySelectorAll('.acc-row').length === 0) addAccountRow();
    saveAccountsToLocal();
  });
  list.appendChild(div);
  saveAccountsToLocal();
}

function toggleBulk() {
  const p = document.getElementById('bulk-panel');
  p.style.display = (p.style.display === 'block') ? 'none' : 'block';
}

function applyBulk() {
  const raw = document.getElementById('bulk-text').value.trim();
  if (!raw) return;
  const existing = document.querySelectorAll('.acc-row');
  if (existing.length === 1 && !existing[0].querySelector('.acc-email').value.trim() && !existing[0].querySelector('.acc-pass').value.trim()) {
    existing[0].remove();
  }
  raw.split(/\\r?\\n/).forEach(line => {
    line = line.trim();
    if (!line) return;
    const parts = line.split(/[,:|;\\t]+/);
    if (parts.length >= 2) {
      const em = parts[0].trim();
      const pw = parts.slice(1).join(',').trim();
      if (em && pw) addAccountRow(em, pw);
    }
  });
  document.getElementById('bulk-text').value = '';
  document.getElementById('bulk-panel').style.display = 'none';
}

async function importCacheFile(inp) {
  if (!inp.files || !inp.files[0]) return;
  try {
    const txt = await inp.files[0].text();
    const res = await fetch('/import_cache', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: txt
    });
    const data = await res.json();
    alert(data.message);
    fetchLogs();
  } catch (e) {
    alert('ፋይሉን መጫን አልተቻለም: ' + e);
  }
  inp.value = '';
}

function loadSavedInputs() {
  let savedAccs = [];
  try {
    savedAccs = JSON.parse(localStorage.getItem('dlbot_accounts_v5') || '[]');
  } catch (e) {}

  if (Array.isArray(savedAccs) && savedAccs.length > 0) {
    savedAccs.forEach(a => addAccountRow(a.email || '', a.password || ''));
  } else {
    const oldEmail = localStorage.getItem('dlbot_email') || '';
    const oldPass = localStorage.getItem('dlbot_password') || '';
    addAccountRow(oldEmail, oldPass);
  }

  ['courses', 'keys', 'concurrency'].forEach(id => {
    const val = localStorage.getItem('dlbot_' + id);
    if (val !== null) document.getElementById(id).value = val;
    document.getElementById(id).addEventListener('input', e => {
      localStorage.setItem('dlbot_' + id, e.target.value);
    });
    document.getElementById(id).addEventListener('change', e => {
      localStorage.setItem('dlbot_' + id, e.target.value);
    });
  });

  const v = localStorage.getItem('dlbot_autodl');
  if (v !== null) document.getElementById('autodl').checked = (v === '1');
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
  const accounts = [];
  document.querySelectorAll('.acc-row').forEach(r => {
    const email = r.querySelector('.acc-email').value.trim();
    const password = r.querySelector('.acc-pass').value.trim();
    if (email && password) accounts.push({ email, password });
  });
  if (accounts.length === 0) {
    alert('ቢያንስ 1 ሰው Email እና Password ሙላ!');
    return;
  }
  const body = {
    accounts: accounts,
    concurrency: parseInt(document.getElementById('concurrency').value || '3', 10),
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
  document.getElementById('acc-list').innerHTML = '';
  addAccountRow('', '');
  localStorage.removeItem('dlbot_email');
  localStorage.removeItem('dlbot_password');
  autoDownloaded.clear();
  localStorage.setItem('dlbot_autodl_ids', '[]');
  document.getElementById('users-box').style.display = 'none';
  document.getElementById('certs-box').style.display = 'none';
  document.getElementById('certs-list').innerHTML = '';
  fetchLogs();
}

let lastCertJson = '';
let lastUsersJson = '';
let lastLogText = '';
let polling = false;

async function fetchLogs() {
  if (polling) return;
  polling = true;
  try {
    const res = await fetch('/status');
    const data = await res.json();

    document.getElementById('cache-cnt').textContent = data.cache_count || 0;
    document.getElementById('user-cnt-top').textContent = (data.users || []).length;
    document.getElementById('cert-cnt-top').textContent = (data.certs || []).length;

    const badge = document.getElementById('run-badge');
    const startBtn = document.getElementById('btn-start');
    if (data.running) {
      badge.className = 'active';
      const activeCnt = (data.users || []).filter(u => u.status === 'running').length;
      const doneCnt = (data.users || []).filter(u => u.status === 'done').length;
      badge.textContent = `🟢 እየሰራ ነው (${activeCnt} በአንድ ጊዜ • ${doneCnt}/${(data.users || []).length} ተጠናቀዋል) — Chrome ቢዘጋም አይቆምም!`;
      startBtn.disabled = true;
    } else if (data.aborted_reason) {
      badge.className = 'error';
      badge.textContent = '🔴 ቦቱ ሳይጨርስ ቆሟል: ' + data.aborted_reason;
      startBtn.disabled = false;
    } else {
      badge.className = '';
      badge.textContent = '⚪ ዝግጁ ነው (100% ኖት + 1-POST ፈጣን ሞድ!)';
      startBtn.disabled = false;
    }

    const ubox = document.getElementById('users-box');
    const ulist = document.getElementById('users-list');
    const curUsersJson = JSON.stringify(data.users || []);
    if (curUsersJson !== lastUsersJson) {
      lastUsersJson = curUsersJson;
      if (data.users && data.users.length > 0) {
        ubox.style.display = 'block';
        ulist.innerHTML = data.users.map(u => {
          const stMap = {
            queued: '⏳ ወረፋ ላይ',
            running: '⚡ እየሰራ ነው',
            done: '✅ ተጠናቋል',
            error: '❌ ስህተት'
          };
          const stTxt = stMap[u.status] || u.status;
          const stepTxt = u.error ? u.error : (u.step || '');
          const stats = `📖 ኖት: ${u.notes || '0/0'} • 📝 Quiz: ${u.quizzes || 0} • 🎓 ${u.certs_count || 0}`;
          return `<div class="u-item">
            <div class="u-left">
              <div><b>${u.email}</b></div>
              <div class="u-step">${stepTxt}</div>
              <div class="u-stats">${stats}</div>
            </div>
            <span class="u-tag ${u.status}">${stTxt}</span>
          </div>`;
        }).join('');
      } else {
        ubox.style.display = 'none';
      }
    }

    const logText = (data.logs || []).join('\\n');
    if (logText !== lastLogText) {
      lastLogText = logText;
      const box = document.getElementById('logs');
      const atBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 50;
      box.textContent = logText;
      if (atBottom) box.scrollTop = box.scrollHeight;
    }

    const cbox = document.getElementById('certs-box');
    const clist = document.getElementById('certs-list');
    const curCertJson = JSON.stringify(data.certs || []);
    if (curCertJson !== lastCertJson) {
      lastCertJson = curCertJson;
      if (data.certs && data.certs.length > 0) {
        cbox.style.display = 'block';
        document.getElementById('cert-count').textContent = data.certs.length;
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
  } catch (e) {} finally {
    polling = false;
  }
}

loadSavedInputs();
setInterval(fetchLogs, 2500);
fetchLogs();
</script>
</body>
</html>
"""

def clean_link_title(link_el):
    if not link_el:
        return ""
    clone = make_soup(str(link_el))
    for hidden in clone.select(".accesshide, .sr-only"):
        hidden.decompose()
    return clone.get_text(" ", strip=True)

def norm_name(text):
    t = (text or "").lower()
    t = re.sub(r"\bquiz\b$", "", t).strip()
    t = re.sub(r"[^a-z0-9]+", "", t)
    return t

def names_match(quiz_title, prereq_name):
    a = norm_name(quiz_title)
    b = norm_name(prereq_name)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    nums_a = re.findall(r"\d+", a)
    nums_b = re.findall(r"\d+", b)
    if nums_a and nums_b and nums_a != nums_b:
        return False
    if difflib.SequenceMatcher(None, a, b).ratio() >= 0.78:
        return True
    toks_a = set(re.findall(r"[a-z0-9]+", (quiz_title or "").lower())) - {"quiz", "the", "and", "of"}
    toks_b = set(re.findall(r"[a-z0-9]+", (prereq_name or "").lower())) - {"quiz", "the", "and", "of"}
    if toks_a and toks_b and (toks_a.issubset(toks_b) or toks_b.issubset(toks_a)):
        return True
    return False

def is_cert_url(url):
    u = (url or "").lower()
    return any(k in u for k in [
        "/mod/customcert/",
        "/mod/certificate/",
        "/mod/simplecertificate/",
        "/mod/coursecertificate/",
        "/admin/tool/certificate/"
    ])

def is_cert_activity(act, href, title, section_title=""):
    if is_cert_url(href):
        return True
    cls = " ".join(act.get("class") or []).lower() if act else ""
    if any(k in cls for k in ["modtype_customcert", "modtype_certificate", "modtype_simplecertificate", "modtype_coursecertificate"]):
        return True
    if "/mod/" in (href or "") and "/mod/quiz/" not in (href or ""):
        if re.search(r"certificate|certification|ሰርተፍኬት", title or "", re.I):
            return True
        if re.search(r"certification|certificate|ሰርተፍኬት", section_title or "", re.I):
            return True
    return False

def is_pdf_response(resp):
    if not resp or resp.status_code != 200:
        return False
    ct = (resp.headers.get("Content-Type") or "").lower()
    return ("application/pdf" in ct) or (resp.content[:4] == b"%PDF")

def safe_filename(text):
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "cert")).strip("_")[:42] or "cert"

def save_pdf_cert(username, course_label, pdf_bytes):
    with state_lock:
        for existing in state["certs"]:
            if existing.get("user") == username and existing.get("course") == course_label and existing.get("is_pdf"):
                return
    cid = uuid.uuid4().hex[:10]
    fname = f"{safe_filename(username.split('@')[0])}_{safe_filename(course_label)}.pdf"
    fpath = os.path.join(CERT_DIR, f"{cid}_{fname}")
    with open(fpath, "wb") as f:
        f.write(pdf_bytes)
    with state_lock:
        state["certs"].append({
            "id": cid,
            "user": username,
            "course": course_label,
            "filename": fname,
            "url": f"/download_cert/{cid}",
            "view_url": f"/view_cert/{cid}",
            "is_pdf": True
        })
    update_user_status(username, inc_cert=True)
    save_state_disk()
    log(f"🎓✅ [{username.split('@')[0]}] PDF ሰርተፍኬት ወርዷል ({course_label})!")

def extract_sesskey(html_text):
    m = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html_text or "")
    if m:
        return m.group(1)
    m = re.search(r'sesskey=([a-zA-Z0-9_-]+)', html_text or "")
    return m.group(1) if m else ""

def build_safe_form_data(form, include_submit=True):
    data = {}
    submit_added = False
    for inp in form.find_all(["input", "button"]):
        name = inp.get("name")
        if not name:
            continue
        nl = name.lower()
        if "cancel" in nl or "previous" in nl:
            continue
        itype = (inp.get("type") or "").lower()
        if itype == "hidden":
            data[name] = inp.get("value", "")
        elif itype == "checkbox":
            data[name] = inp.get("value", "1")
        elif itype == "submit" and include_submit and not submit_added:
            data[name] = inp.get("value") or inp.get_text(strip=True) or "1"
            submit_added = True
    return data

def q_get(s, url, timeout=16):
    with quiz_sem:
        return s.get(url, timeout=timeout, verify=False)

def q_post(s, url, data=None, json_data=None, timeout=18):
    with quiz_sem:
        if json_data is not None:
            return s.post(url, json=json_data, timeout=timeout, verify=False)
        return s.post(url, data=data, timeout=timeout, verify=False)

def detect_provider(api_key):
    if api_key.startswith("csk-"):
        return "cerebras"
    if api_key.startswith("gsk_"):
        return "groq"
    if api_key.startswith("sk-or-"):
        return "openrouter"
    return "gemini"

def build_ai_candidates(keys):
    cer_cands, groq_cands, or_cands, gem_cands = [], [], [], []
    with ai_lock:
        dead_snap = set(dead_pairs)
    for k_idx, key in enumerate(keys, start=1):
        if ("KEY", key) in dead_snap:
            continue
        prov = detect_provider(key)
        if prov == "cerebras":
            for m in CEREBRAS_MODELS:
                if (prov, m) not in dead_snap:
                    cer_cands.append((prov, k_idx, key, m))
        elif prov == "groq":
            for m in GROQ_MODELS:
                if (prov, m) not in dead_snap:
                    groq_cands.append((prov, k_idx, key, m))
        elif prov == "openrouter":
            for m in OPENROUTER_MODELS:
                if (prov, m) not in dead_snap:
                    or_cands.append((prov, k_idx, key, m))
        else:
            for m in GEMINI_MODELS:
                if (prov, m) not in dead_snap:
                    gem_cands.append((prov, k_idx, key, m))
    return cer_cands + groq_cands + or_cands + gem_cands

def sleep_interruptible(seconds):
    end_t = time.time() + seconds
    while state["running"] and time.time() < end_t:
        time.sleep(min(0.4, max(0.05, end_t - time.time())))

def ask_ai(ai_sess, keys, key_state, prompt, temperature=0.0):
    for _round in range(12):
        if not state["running"]:
            return None
        cands = build_ai_candidates(keys)
        if not cands:
            state["aborted_reason"] = "የገቡት API Keys ሁሉም አልሰሩም (Invalid Key)!"
            log("❌ " + state["aborted_reason"])
            state["running"] = False
            return None

        now = time.time()
        with ai_lock:
            ready = [c for c in cands if pair_cooldown.get((c[2], c[3]), 0) <= now]
            if ready:
                start_off = key_state.get("rr", 0) % len(ready)
                key_state["rr"] = key_state.get("rr", 0) + 1
            else:
                earliest = min(pair_cooldown.get((c[2], c[3]), now) for c in cands)

        if not ready:
            wait_s = max(3.0, min(18.0, earliest - now + 1.0))
            log(f"⏳ የAPI ደቂቃ ገደብ ሞልቷል — {int(wait_s)} ሰከንድ ጠብቆ ይቀጥላል...")
            sleep_interruptible(wait_s)
            continue

        ordered = ready[start_off:] + ready[:start_off]

        for prov, k_idx, api_key, model_name in ordered:
            if not state["running"]:
                return None
            try:
                if prov in ("cerebras", "groq", "openrouter"):
                    ep_map = {
                        "cerebras": "https://api.cerebras.ai/v1/chat/completions",
                        "groq": "https://api.groq.com/openai/v1/chat/completions",
                        "openrouter": "https://openrouter.ai/api/v1/chat/completions"
                    }
                    hdrs = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
                    if prov == "openrouter":
                        hdrs["HTTP-Referer"] = "https://digitalamhara.et"
                        hdrs["X-Title"] = "Digital Amhara Study Bot"
                    r = ai_sess.post(
                        ep_map[prov],
                        headers=hdrs,
                        json={
                            "model": model_name,
                            "messages": [
                                {"role": "system", "content": "You are a 100%-accurate Digital Literacy, IT, Networking, Cybersecurity, and Python exam expert. Always verify every answer carefully before replying."},
                                {"role": "user", "content": prompt}
                            ],
                            "temperature": temperature,
                            "max_tokens": 350
                        },
                        timeout=14
                    )
                else:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
                    r = ai_sess.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"temperature": temperature, "maxOutputTokens": 350}
                        },
                        timeout=13
                    )

                if r.status_code in (401, 403):
                    with ai_lock:
                        dead_pairs.add(("KEY", api_key))
                    log(f"🚫 Key #{k_idx} ({prov}) ትክክል አይደለም ({r.status_code}) — ተወግዷል።")
                    continue
                if r.status_code == 404:
                    with ai_lock:
                        dead_pairs.add((prov, model_name))
                    continue
                if r.status_code == 429:
                    retry_after = r.headers.get("Retry-After")
                    cool = float(retry_after) if (retry_after and retry_after.replace(".", "", 1).isdigit()) else 22.0
                    cool = max(10.0, min(50.0, cool))
                    with ai_lock:
                        pair_cooldown[(api_key, model_name)] = time.time() + cool
                    continue
                if r.status_code in (500, 502, 503):
                    with ai_lock:
                        pair_cooldown[(api_key, model_name)] = time.time() + 45.0
                    continue

                data = r.json()
                if "error" in data:
                    msg = str(data["error"].get("message", ""))
                    with ai_lock:
                        if "not found" in msg.lower() or "decommissioned" in msg.lower() or "no endpoints" in msg.lower():
                            dead_pairs.add((prov, model_name))
                        elif "api key not valid" in msg.lower() or "invalid api key" in msg.lower():
                            dead_pairs.add(("KEY", api_key))
                        else:
                            pair_cooldown[(api_key, model_name)] = time.time() + 20.0
                    continue

                if prov in ("cerebras", "groq", "openrouter"):
                    choices = data.get("choices") or []
                    if choices:
                        txt = (choices[0].get("message", {}).get("content") or "").strip()
                        if txt:
                            return txt
                else:
                    cands_out = data.get("candidates") or []
                    if cands_out and cands_out[0].get("content", {}).get("parts"):
                        txt = (cands_out[0]["content"]["parts"][0].get("text") or "").strip()
                        if txt:
                            return txt

            except requests.exceptions.Timeout:
                with ai_lock:
                    pair_cooldown[(api_key, model_name)] = time.time() + 35.0
                continue
            except Exception:
                with ai_lock:
                    pair_cooldown[(api_key, model_name)] = time.time() + 15.0
                continue

    state["aborted_reason"] = "ሁሉም API Keys ገደባቸው ሞልቷል (ተጨማሪ Key ጨምርበት)!"
    log("❌ " + state["aborted_reason"])
    state["running"] = False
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
                "args": {"offset": 0, "limit": 24, "classification": "all", "sort": "fullname"}
            }]
            ar = q_post(s, ajax_url, json_data=payload, timeout=16)
            adata = ar.json()
            if isinstance(adata, list) and adata and not adata[0].get("error"):
                for c in adata[0].get("data", {}).get("courses", []):
                    cid = str(c.get("id", ""))
                    if cid and cid != "1" and cid not in seen_ids:
                        seen_ids.add(cid)
                        found.append(f"https://digitalamhara.et/dl/course/view.php?id={cid}")
        except Exception:
            pass

    if not found:
        for page_url in [
            "https://digitalamhara.et/dl/grade/report/overview/index.php",
            "https://digitalamhara.et/dl/my/courses.php",
            "https://digitalamhara.et/dl/my/"
        ]:
            try:
                r = q_get(s, page_url, timeout=16)
                soup = make_soup(r.text)
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    m = (
                        re.search(r"/course/view\.php\?id=(\d+)", href)
                        or re.search(r"/grade/report/user/index\.php\?id=(\d+)", href)
                        or re.search(r"[?&]course=(\d+)", href)
                    )
                    if m:
                        cid = m.group(1)
                        if cid != "1" and cid not in seen_ids:
                            seen_ids.add(cid)
                            found.append(f"https://digitalamhara.et/dl/course/view.php?id={cid}")
                del soup
            except Exception:
                pass

    def _cid_num(u):
        m = re.search(r"id=(\d+)", u)
        return int(m.group(1)) if m else 999
    found.sort(key=_cid_num)
    return found

def fetch_course_grades_info(s, course_url):
    grades_map = {}
    grade_quizzes = []
    m = re.search(r"id=(\d+)", course_url)
    if not m:
        return grades_map, grade_quizzes
    cid = m.group(1)
    try:
        r = q_get(s, f"https://digitalamhara.et/dl/grade/report/user/index.php?id={cid}", timeout=16)
        soup = make_soup(r.text)
        seen = set()
        for tr in soup.select("table.user-grade tr, table tr"):
            link = tr.select_one("a[href*='/mod/quiz/view.php']")
            if not link:
                continue
            href = urljoin(r.url, link["href"]).split("#")[0]
            title = clean_link_title(link)[:65]
            pct = None

            pct_cell = tr.select_one("td.column-percentage")
            if pct_cell:
                pm = re.search(r"(\d+(?:\.\d+)?)\s*%", pct_cell.get_text(" ", strip=True))
                if pm:
                    pct = float(pm.group(1))

            if pct is None:
                g_cell = tr.select_one("td.column-grade")
                r_cell = tr.select_one("td.column-range")
                if g_cell and r_cell:
                    gm = re.search(r"(\d+(?:\.\d+)?)", g_cell.get_text(" ", strip=True))
                    rm = re.findall(r"(\d+(?:\.\d+)?)", r_cell.get_text(" ", strip=True))
                    if gm and rm and float(rm[-1]) > 0:
                        pct = (float(gm.group(1)) / float(rm[-1])) * 100.0

            if pct is not None:
                grades_map[href] = pct
            if href not in seen:
                seen.add(href)
                grade_quizzes.append((href, title, pct))
        del soup
    except Exception:
        pass
    return grades_map, grade_quizzes

def try_manual_mark_done(s, act, sesskey):
    btn = act.select_one("button[data-action='toggle-manual-completion']")
    if not btn or not sesskey:
        return False
    if "undo" in (btn.get("data-toggletype") or "").lower():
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
        q_post(s, ajax_url, json_data=payload, timeout=12)
        return True
    except Exception:
        return False

def complete_feedback_activity(s, url):
    try:
        r = q_get(s, url, timeout=16)
        soup = make_soup(r.text)
        complete_link = soup.find("a", href=re.compile(r"complete\.php"))
        if not complete_link:
            return
        fr = q_get(s, urljoin(r.url, complete_link["href"]), timeout=16)
        fsoup = make_soup(fr.text)
        form = fsoup.find("form", action=re.compile(r"complete\.php"))
        if not form:
            return
        data = build_safe_form_data(form, include_submit=True)
        for inp in form.find_all("input"):
            name = inp.get("name")
            if not name or "cancel" in name.lower():
                continue
            itype = (inp.get("type") or "").lower()
            if itype == "radio":
                data[name] = inp.get("value", "1")
            elif itype == "text":
                data[name] = "Very good course"
        for ta in form.find_all("textarea"):
            if ta.get("name"):
                data[ta["name"]] = "Very helpful and informative course."
        for sel in form.find_all("select"):
            if sel.get("name"):
                opts = [o.get("value") for o in sel.find_all("option") if o.get("value") and o.get("value") != "0"]
                if opts:
                    data[sel["name"]] = opts[-1]
        q_post(s, urljoin(fr.url, form.get("action") or fr.url), data=data, timeout=16)
    except Exception:
        pass

def view_note_guaranteed(s, url):
    """እያንዳንዱን ኖት 100% በMoodle ላይ 'Viewed/Done' እስኪሆን ድረስ (ከRetry ጋር) በትክክል ያየዋል!"""
    for _try in range(2):
        if not state["running"]:
            return False
        try:
            if "/mod/book/" in url:
                with note_sem:
                    r = s.get(url, timeout=12, verify=False)
                if r.status_code >= 400:
                    continue
                visited = {r.url}
                for _ in range(30):
                    if not state["running"]:
                        break
                    soup = make_soup(r.text)
                    nxt = soup.select_one("a.booknext, a[title*='Next']")
                    href = nxt.get("href") if nxt else None
                    del soup
                    if not href:
                        break
                    next_url = urljoin(r.url, href)
                    if next_url in visited:
                        break
                    visited.add(next_url)
                    with note_sem:
                        r = s.get(next_url, timeout=12, verify=False)
                return True

            with note_sem:
                with s.get(url, timeout=12, verify=False, stream=True) as r:
                    if r.status_code >= 400:
                        continue
                    ct = (r.headers.get("Content-Type") or "").lower()
                    if "text/html" in ct:
                        _ = r.content
                    else:
                        for _chunk in r.iter_content(chunk_size=2048):
                            break
                    return True
        except Exception:
            time.sleep(0.4)
    return False

def claim_course_cert(s, username, course_label, cert_url, silent_if_locked=False):
    if not silent_if_locked:
        log(f"🎓 [{username.split('@')[0]}] ሰርተፍኬት እየወረደ ነው ({course_label})...")
    try:
        r = q_get(s, cert_url, timeout=25)
        if is_pdf_response(r):
            save_pdf_cert(username, course_label, r.content)
            return True

        soup = make_soup(r.text)

        if "/mod/customcert/view.php" in cert_url:
            sep = "&" if "?" in cert_url else "?"
            pr = q_get(s, f"{cert_url}{sep}downloadown=1", timeout=25)
            if is_pdf_response(pr):
                save_pdf_cert(username, course_label, pr.content)
                return True

        for form in soup.find_all("form"):
            action = urljoin(r.url, form.get("action") or r.url)
            if any(bad in action.lower() for bad in ["logout", "search", "login"]):
                continue
            method = (form.get("method") or "post").lower()
            fdata = build_safe_form_data(form, include_submit=True)
            if not fdata:
                continue
            if method == "get":
                with quiz_sem:
                    pr = s.get(action, params=fdata, timeout=25, verify=False)
            else:
                pr = q_post(s, action, data=fdata, timeout=25)
            if is_pdf_response(pr):
                save_pdf_cert(username, course_label, pr.content)
                return True

        for a in soup.find_all("a", href=True):
            h = a["href"]
            hl = h.lower()
            if any(k in hl for k in ["downloadown", "downloadissue", "action=get", "pluginfile.php", "tool/certificate/view.php", "issue", ".pdf"]):
                full = urljoin(r.url, h)
                pr = q_get(s, full, timeout=25)
                if is_pdf_response(pr):
                    save_pdf_cert(username, course_label, pr.content)
                    return True

        for tag in soup.find_all(["iframe", "object", "embed"]):
            src = tag.get("src") or tag.get("data")
            if src:
                full = urljoin(r.url, src)
                pr = q_get(s, full, timeout=25
