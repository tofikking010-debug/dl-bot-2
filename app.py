import os
import io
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

app = Flask(__name__)

CERT_DIR = "/tmp/dl_bot_certs"
STATE_FILE = "/tmp/dl_bot_state.json"
QCACHE_FILE = "/tmp/dl_bot_qcache.json"
os.makedirs(CERT_DIR, exist_ok=True)

cert_files = {}
state_lock = threading.Lock()
cache_lock = threading.Lock()
ai_lock = threading.Lock()

global_qcache = {}
provisional_qcache = {}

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
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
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
    "logs": ["ዝግጁ ነው። የሰዎችን Email እና Password (1 ወይም ብዙ ሰው) እና API Key አስገብተህ '▶️ ጀምር' ንካ።"]
}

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

def update_user_status(email, status=None, step=None, error=None, inc_cert=False):
    with state_lock:
        for u in state["users"]:
            if u["email"] == email:
                if status is not None:
                    u["status"] = status
                if step is not None:
                    u["step"] = step
                if error is not None:
                    u["error"] = error
                if inc_cert:
                    u["certs_count"] = sum(
                        1 for c in state["certs"] if c.get("user") == email and c.get("is_pdf")
                    )
                break

def make_session(pool_size=16, verify=False):
    s = requests.Session()
    s.verify = verify
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36",
        "Connection": "keep-alive"
    })
    return s

def keep_alive_loop():
    """Browser ብትዘጋም Render Free Tier እንዳይተኛ በየ3 ደቂቃ ራሱን ይቀሰቅሳል።"""
    while state["running"]:
        for _ in range(180):
            if not state["running"]:
                return
            time.sleep(1)
        base = state.get("base_url") or os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
        if base:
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
<title>Digital Amhara Bot Ultra v5 (ብዙ ሰው በአንድ ጊዜ + ፈጣን)</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, sans-serif; background: #f4f6f9; margin: 0; padding: 12px; color: #222; }
  .card { max-width: 560px; margin: auto; background: #fff; padding: 16px; border-radius: 14px; box-shadow: 0 2px 12px rgba(0,0,0,0.08); }
  h2 { margin: 0 0 8px 0; color: #1a73e8; font-size: 17px; }
  #run-badge { padding: 9px 12px; border-radius: 8px; font-size: 12.5px; font-weight: bold; margin-bottom: 8px; background: #e8f0fe; color: #174ea6; line-height: 1.4; }
  #run-badge.active { background: #e6f4ea; color: #137333; border: 1px solid #34a853; }
  #run-badge.error { background: #fce8e6; color: #c5221f; border: 1px solid #d93025; }
  .meta-bar { display: flex; justify-content: space-between; font-size: 11.5px; color: #444; background: #f8f9fa; padding: 7px 10px; border-radius: 7px; margin-bottom: 8px; border: 1px solid #e5e7eb; }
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
  .check-row { display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 12.5px; font-weight: normal; }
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
  .u-item { background: #fff; padding: 7px 9px; border-radius: 7px; margin-bottom: 5px; border: 1px solid #dbeafe; font-size: 12px; display: flex; justify-content: space-between; align-items: center; gap: 6px; }
  .u-left { word-break: break-word; }
  .u-step { color: #555; font-size: 11px; margin-top: 2px; }
  .u-tag { white-space: nowrap; font-weight: bold; font-size: 11.5px; padding: 3px 7px; border-radius: 99px; background: #e5e7eb; }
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
  <h2>⚡ Digital Amhara Bot Ultra v5 (ብዙ ሰው በአንድ ጊዜ)</h2>
  <div id="run-badge">⚪ ዝግጁ ነው (ብዙ ሰዎችን በአንድ ጊዜ ይሰራል • Browser ቢዘጋም አይቆምም!)</div>
  <div class="meta-bar">
    <span>🧠 የተማሩ መልሶች: <b id="cache-cnt">0</b></span>
    <span>👥 ሰዎች: <b id="user-cnt-top">0</b></span>
    <span>🎓 PDF ሰርተፍኬቶች: <b id="cert-cnt-top">0</b></span>
  </div>
  <button class="btn-test" onclick="testConn()">🔍 ግንኙነት ፈትሽ (Test Connection)</button>

  <label>👥 የሰዎች አካውንቶች (Email እና Password — የፈለግከውን ያህል ጨምር):</label>
  <div class="acc-box">
    <div id="acc-list"></div>
    <div class="acc-tools">
      <button type="button" class="btn-sub btn-add" onclick="addAccountRow()">➕ ሌላ ሰው ጨምር</button>
      <button type="button" class="btn-sub btn-bulk" onclick="toggleBulk()">📋 በብዛት ለጥፍ (Bulk)</button>
    </div>
    <div id="bulk-panel">
      <textarea id="bulk-text" rows="3" placeholder="user1@gmail.com,pass123&#10;user2@gmail.com,pass456&#10;user3@gmail.com,pass789"></textarea>
      <button type="button" class="btn-sub btn-add" style="width:100%;margin-top:6px;" onclick="applyBulk()">✅ ወደ ዝርዝሩ ጨምር</button>
    </div>
  </div>
  <div class="hint">Refresh ብታደርግ ወይም Browser ዘግተህ ብትመለስ የገቡት ሰዎችና API Keys አይጠፉም።</div>

  <label>⚡ በአንድ ጊዜ የሚሰሩ ሰዎች (Parallel Speed):</label>
  <select id="concurrency">
    <option value="1">1 ሰው በተራ</option>
    <option value="2">2 ሰዎች በአንድ ጊዜ</option>
    <option value="3" selected>3 ሰዎች በአንድ ጊዜ (ምርጥ • ፈጣን)</option>
    <option value="4">4 ሰዎች በአንድ ጊዜ (በጣም ፈጣን)</option>
    <option value="5">5 ሰዎች በአንድ ጊዜ (Turbo)</option>
  </select>

  <label>የኮርስ ሊንኮች (ባዶ ከተውከው 3ቱንም ኮርሶች ራሱ ያገኛል):</label>
  <textarea id="courses" rows="2" placeholder="ባዶ ተወው (ወይም አንድ ኮርስ ብቻ ከፈለግክ ሊንኩን አስገባ)"></textarea>

  <label>API Keys — OpenRouter (<code>sk-or-...</code>) / Groq (<code>gsk_...</code>) / Gemini (<code>AIza...</code>):</label>
  <textarea id="keys" rows="3" placeholder="sk-or-...&#10;gsk_...&#10;AIza..."></textarea>

  <label class="check-row">
    <input id="autodl" type="checkbox" checked>
    <span>እያንዳንዱ ኮርስ ሲያልቅ ሰርተፍኬቱን በራሱ አውርድ (Auto-Download)</span>
  </label>

  <div class="row">
    <button id="btn-start" class="main-btn btn-start" onclick="startBot()">▶️ ሁሉንም ጀምር</button>
    <button id="btn-stop" class="main-btn btn-stop" onclick="stopBot()">⏹️ አቁም</button>
  </div>
  <button class="btn-reset" onclick="resetSession()">🔄 አዲስ ዙር (አካውንቶችና ሰርተፍኬቶችን አጽዳ — API Keys እና የተማሩ መልሶች ይቆያሉ)</button>

  <div id="users-box">
    <h3>📊 የእያንዳንዱ ሰው ሁኔታ (Live)</h3>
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
      badge.textContent = `🟢 እየሰራ ነው (${activeCnt} በአንድ ጊዜ • ${doneCnt}/${(data.users || []).length} ተጠናቀዋል) — Browser ብትዘጋም አይቆምም!`;
      startBtn.disabled = true;
    } else if (data.aborted_reason) {
      badge.className = 'error';
      badge.textContent = '🔴 ቦቱ ሳይጨርስ ቆሟል: ' + data.aborted_reason;
      startBtn.disabled = false;
    } else {
      badge.className = '';
      badge.textContent = '⚪ ዝግጁ ነው (ብዙ ሰዎችን አስገብተህ በአንድ ጊዜ ጀምር)';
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
          return `<div class="u-item">
            <div class="u-left">
              <div><b>${u.email}</b> (🎓 ${u.certs_count || 0})</div>
              <div class="u-step">${stepTxt}</div>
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
    clone = BeautifulSoup(str(link_el), "html.parser")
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
    try:
        with open(fpath, "wb") as f:
            f.write(pdf_bytes)
    except Exception:
        fpath = ""
    with state_lock:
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
    update_user_status(username, inc_cert=True)
    save_state_disk()
    log(f"🎓✅ [{username}] PDF ሰርተፍኬት ወርዷል ({course_label})!")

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

def detect_provider(api_key):
    if api_key.startswith("gsk_"):
        return "groq"
    if api_key.startswith("sk-or-"):
        return "openrouter"
    return "gemini"

def build_ai_candidates(keys):
    groq_cands = []
    or_cands = []
    gem_cands = []
    with ai_lock:
        dead_snap = set(dead_pairs)
    for k_idx, key in enumerate(keys, start=1):
        if ("KEY", key) in dead_snap:
            continue
        prov = detect_provider(key)
        if prov == "groq":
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
    return groq_cands + or_cands + gem_cands

def sleep_interruptible(seconds):
    end_t = time.time() + seconds
    while state["running"] and time.time() < end_t:
        time.sleep(min(0.5, max(0.05, end_t - time.time())))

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
            wait_s = max(3.0, min(20.0, earliest - now + 1.0))
            log(f"⏳ የAPI ደቂቃ ገደብ ሞልቷል — {int(wait_s)} ሰከንድ ጠብቆ ራሱ ይቀጥላል...")
            sleep_interruptible(wait_s)
            continue

        ordered = ready[start_off:] + ready[:start_off]

        for prov, k_idx, api_key, model_name in ordered:
            if not state["running"]:
                return None
            try:
                if prov == "groq":
                    r = ai_sess.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json={
                            "model": model_name,
                            "messages": [
                                {"role": "system", "content": "You are a 100%-accurate Digital Literacy, IT, Networking, Cybersecurity, and Python exam expert. Always verify every answer carefully before replying."},
                                {"role": "user", "content": prompt}
                            ],
                            "temperature": temperature,
                            "max_tokens": 512
                        },
                        timeout=15
                    )
                elif prov == "openrouter":
                    r = ai_sess.post(
                        "https://openrouter.ai/api/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                            "HTTP-Referer": "https://digitalamhara.et",
                            "X-Title": "Digital Amhara Study Bot"
                        },
                        json={
                            "model": model_name,
                            "messages": [
                                {"role": "system", "content": "You are a 100%-accurate Digital Literacy, IT, Networking, Cybersecurity, and Python exam expert. Always verify every answer carefully before replying."},
                                {"role": "user", "content": prompt}
                            ],
                            "temperature": temperature,
                            "max_tokens": 512
                        },
                        timeout=18
                    )
                else:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
                    r = ai_sess.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"temperature": temperature, "maxOutputTokens": 512}
                        },
                        timeout=15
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
                    cool = float(retry_after) if (retry_after and retry_after.replace(".", "", 1).isdigit()) else 25.0
                    cool = max(10.0, min(55.0, cool))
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

                if prov in ("groq", "openrouter"):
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
            ar = s.post(ajax_url, json=payload, timeout=20, verify=False)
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
        pages = [
            "https://digitalamhara.et/dl/grade/report/overview/index.php",
            "https://digitalamhara.et/dl/my/courses.php",
            "https://digitalamhara.et/dl/my/"
        ]
        for page_url in pages:
            try:
                r = s.get(page_url, timeout=20, verify=False)
                soup = BeautifulSoup(r.text, "html.parser")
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
        r = s.get(f"https://digitalamhara.et/dl/grade/report/user/index.php?id={cid}", timeout=20, verify=False)
        soup = BeautifulSoup(r.text, "html.parser")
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
        s.post(ajax_url, json=payload, timeout=15, verify=False)
        return True
    except Exception:
        return False

def complete_feedback_activity(s, url):
    try:
        r = s.get(url, timeout=20, verify=False)
        soup = BeautifulSoup(r.text, "html.parser")
        complete_link = soup.find("a", href=re.compile(r"complete\.php"))
        if not complete_link:
            return
        fr = s.get(urljoin(r.url, complete_link["href"]), timeout=20, verify=False)
        fsoup = BeautifulSoup(fr.text, "html.parser")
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
        s.post(urljoin(fr.url, form.get("action") or fr.url), data=data, timeout=20, verify=False)
    except Exception:
        pass

def complete_book_or_page(s, url):
    try:
        r = s.get(url, timeout=16, verify=False)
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
                r = s.get(next_url, timeout=16, verify=False)
    except Exception:
        pass

def claim_course_cert(s, username, course_label, cert_url, silent_if_locked=False):
    if not silent_if_locked:
        log(f"🎓 [{username}] ሰርተፍኬት እየወረደ ነው ({course_label})...")
    try:
        r = s.get(cert_url, timeout=28, verify=False)
        if is_pdf_response(r):
            save_pdf_cert(username, course_label, r.content)
            return True

        soup = BeautifulSoup(r.text, "html.parser")

        if "/mod/customcert/view.php" in cert_url:
            sep = "&" if "?" in cert_url else "?"
            pr = s.get(f"{cert_url}{sep}downloadown=1", timeout=28, verify=False)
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
            pr = s.get(action, params=fdata, timeout=28, verify=False) if method == "get" else s.post(action, data=fdata, timeout=28, verify=False)
            if is_pdf_response(pr):
                save_pdf_cert(username, course_label, pr.content)
                return True

        for a in soup.find_all("a", href=True):
            h = a["href"]
            hl = h.lower()
            if any(k in hl for k in ["downloadown", "downloadissue", "action=get", "pluginfile.php", "tool/certificate/view.php", "issue", ".pdf"]):
                full = urljoin(r.url, h)
                pr = s.get(full, timeout=28, verify=False)
                if is_pdf_response(pr):
                    save_pdf_cert(username, course_label, pr.content)
                    return True

        for tag in soup.find_all(["iframe", "object", "embed"]):
            src = tag.get("src") or tag.get("data")
            if src:
                full = urljoin(r.url, src)
                pr = s.get(full, timeout=28, verify=False)
                if is_pdf_response(pr):
                    save_pdf_cert(username, course_label, pr.content)
                    return True

        if not silent_if_locked:
            log(f"⚠️ [{username}] [{course_label}] ሰርተፍኬቱ ገና አልተከፈተም።")
        return False
    except Exception as e:
        if not silent_if_locked:
            log(f"❌ [{username}] [{course_label}] ሰርተፍኬት ማውረድ ስህተት: {e}")
        return False

def check_my_certificates_page(s, username):
    try:
        r = s.get("https://digitalamhara.et/dl/admin/tool/certificate/my.php", timeout=18, verify=False)
        if r.status_code != 200:
            return
        soup = BeautifulSoup(r.text, "html.parser")
        for idx, a in enumerate(soup.find_all("a", href=True), start=1):
            hl = a["href"].lower()
            if "pluginfile.php" in hl or "view.php?code=" in hl or ".pdf" in hl:
                full = urljoin(r.url, a["href"])
                pr = s.get(full, timeout=28, verify=False)
                if is_pdf_response(pr):
                    save_pdf_cert(username, f"Certificate_{idx}", pr.content)
    except Exception:
        pass

def is_activity_done(act):
    if not act:
        return False
    comp = act.select_one(".activity-information, .completion-info, .automatic-completion-conditions, [data-region='completion-info']")
    if comp:
        ct = comp.get_text(" ", strip=True)
        if re.search(r"\bTo do\b|\bFailed\b", ct, re.I):
            return False
        if re.search(r"\bDone\b", ct):
            return True
    if act.select_one("[data-toggletype='manual:undo']"):
        return True
    return False

def extract_locked_prereqs(soup):
    prereqs = []

    def _pull_from_box(box):
        strongs = box.find_all(["strong", "b"])
        if strongs:
            for st_el in strongs:
                st = st_el.get_text(" ", strip=True)
                if st and len(st) > 3 and not re.match(r"^(?:not available|restricted)", st, re.I):
                    prereqs.append(st)
            return
        items = box.find_all("li") or [box]
        for it in items:
            txt = it.get_text(" ", strip=True)
            for m in re.finditer(r"(?:score in|activity|complete)\s+([A-Za-z0-9][^.,;\n]+)", txt, re.I):
                name = re.sub(r"\s*(?:show more|is marked complete).*$", "", m.group(1), flags=re.I).strip()
                if name and len(name) > 3:
                    prereqs.append(name)

    found_any_act = False
    for act in soup.select("li.activity, .activity-item"):
        found_any_act = True
        avail = act.select_one(".availabilityinfo, .isrestricted")
        if not avail:
            continue
        active_link = act.select_one("a.aalink[href*='/mod/'], .activityname a[href*='/mod/']")
        if active_link and "not available unless" not in avail.get_text(" ", strip=True).lower():
            continue
        if active_link and "dimmed" not in " ".join(act.get("class") or []).lower():
            continue
        _pull_from_box(avail)

    if not found_any_act:
        for box in soup.select(".availabilityinfo, .isrestricted"):
            if "not available unless" in box.get_text(" ", strip=True).lower():
                _pull_from_box(box)

    unique = []
    seen_n = set()
    for p in prereqs:
        pn = norm_name(p)
        if pn and pn not in seen_n:
            seen_n.add(pn)
            unique.append(p)
    return unique

def get_quiz_grade_status(html_text):
    soup = BeautifulSoup(html_text, "html.parser")
    comp = soup.select_one(".activity-information, .automatic-completion-conditions")
    comp_txt = comp.get_text(" ", strip=True) if comp else ""

    if "No more attempts are allowed" in html_text:
        return True, "no_attempts_left", 100.0
    if "Failed:" in comp_txt or "Failed: Receive a passing grade" in html_text:
        return False, "failed_badge", 0.0
    if "Done: Receive a passing grade" in comp_txt or "Done: Receive a passing grade" in html_text:
        return True, "passed_badge", 100.0

    grade_area = soup.select_one("#feedback, .quizgradefeedback, .quizattemptsummary")
    gtxt = grade_area.get_text(" ", strip=True) if grade_area else soup.get_text(" ", strip=True)
    m = re.search(r"(?:Highest|Final|Your final)\s+grade[^0-9]*(\d+(?:\.\d+)?)\s*(?:/|out of)\s*(\d+(?:\.\d+)?)", gtxt, re.I)
    if m:
        got, total = float(m.group(1)), float(m.group(2))
        if total > 0:
            pct = (got / total) * 100.0
            return (pct >= 80.0), f"{pct:.0f}%", pct

    table = soup.select_one("table.quizattemptsummary")
    if table:
        headers = [th.get_text(" ", strip=True) for th in table.select("thead th")]
        max_total = None
        grade_col = None
        for idx, h in enumerate(headers):
            hm = re.search(r"(?:Grade|Marks)\s*/\s*(\d+(?:\.\d+)?)", h, re.I)
            if hm:
                grade_col = idx
                max_total = float(hm.group(1))
                break
        if grade_col is not None and max_total and max_total > 0:
            best_pct = -1.0
            for tr in table.select("tbody tr"):
                tds = tr.find_all(["td", "th"])
                if grade_col < len(tds):
                    gm = re.search(r"(\d+(?:\.\d+)?)", tds[grade_col].get_text(" ", strip=True))
                    if gm:
                        p = (float(gm.group(1)) / max_total) * 100.0
                        if p > best_pct:
                            best_pct = p
            if best_pct >= 0:
                return (best_pct >= 80.0), f"{best_pct:.0f}%", best_pct

    if "To do: Receive a passing grade" in comp_txt or "To do: Receive a grade" in comp_txt:
        return False, "todo_badge", 0.0

    return None, "no_grade_yet", None

def extract_option_label(inp_el):
    row = inp_el.find_parent("div", class_=re.compile(r"\br[01]\b"))
    if row:
        clone = BeautifulSoup(str(row), "html.parser")
        for x in clone.select(".answernumber, .accesshide, .sr-only, i, svg"):
            x.decompose()
        txt = clone.get_text(" ", strip=True)
        if txt:
            return txt
        return row.get_text(" ", strip=True)
    inp_id = inp_el.get("id")
    if inp_id:
        root = inp_el.find_parent("div", class_="answer") or inp_el.parent
        if root:
            lbl = root.find("label", attrs={"for": inp_id})
            if lbl:
                return lbl.get_text(" ", strip=True)
    p = inp_el.find_parent("label") or inp_el.find_parent("div")
    return p.get_text(" ", strip=True) if p else ""

def learn_from_review_html(html_text, quiz_memory):
    if not html_text:
        return
    soup = BeautifulSoup(html_text, "html.parser")
    cache_updated = False
    for q in soup.select(".que"):
        qtext_el = q.select_one(".qtext")
        if not qtext_el:
            continue
        q_key = norm_name(qtext_el.get_text(" ", strip=True))[:180]
        if not q_key:
            continue
        q_classes = set(q.get("class") or [])

        ra_txt = ""
        ra_el = q.select_one(".rightanswer")
        if ra_el:
            ra_txt = ra_el.get_text(" ", strip=True)
            ra_txt = re.sub(r"^The correct answers?\s+(?:is|are)\s*:\s*", "", ra_txt, flags=re.I).strip()

        checked_labels = []
        for inp in q.select(".answer input[type='radio'], .answer input[type='checkbox']"):
            if inp.has_attr("checked"):
                lbl = extract_option_label(inp)
                if lbl:
                    checked_labels.append(lbl)

        with cache_lock:
            entry = quiz_memory.setdefault(q_key, {"correct": [], "wrong": [], "rightanswer": ""})
            g_entry = global_qcache.setdefault(q_key, {"correct": [], "wrong": [], "rightanswer": ""})

            if ra_txt:
                entry["rightanswer"] = ra_txt
                g_entry["rightanswer"] = ra_txt
                cache_updated = True

            if "correct" in q_classes and "incorrect" not in q_classes and "partiallycorrect" not in q_classes:
                if checked_labels:
                    entry["correct"] = checked_labels
                    g_entry["correct"] = checked_labels
                    cache_updated = True
            elif "incorrect" in q_classes or "partiallycorrect" in q_classes:
                provisional_qcache.pop(q_key, None)
                for lbl in checked_labels:
                    if lbl not in entry["wrong"]:
                        entry["wrong"].append(lbl)
                    if lbl not in g_entry["wrong"]:
                        g_entry["wrong"].append(lbl)
                        cache_updated = True

    if cache_updated:
        save_qcache()

def learn_from_quiz_view(s, view_html, base_url, quiz_memory):
    soup = BeautifulSoup(view_html, "html.parser")
    review_links = soup.find_all("a", href=re.compile(r"review\.php\?attempt="))
    if not review_links:
        return
    last_rev = urljoin(base_url, review_links[-1]["href"])
    if "showall=" not in last_rev:
        last_rev += ("&showall=1" if "?" in last_rev else "?showall=1")
    try:
        rr = s.get(last_rev, timeout=18, verify=False)
        learn_from_review_html(rr.text, quiz_memory)
    except Exception:
        pass

def match_saved_option_indices(opt_texts, saved_labels):
    picks = []
    for sl in saved_labels:
        sn = norm_name(sl)
        if not sn:
            continue
        best_i = -1
        best_score = 0.0
        for idx, ot in enumerate(opt_texts):
            on = norm_name(ot)
            if not on:
                continue
            if sn == on or sn in on or on in sn:
                best_i = idx
                best_score = 1.0
                break
            sc = difflib.SequenceMatcher(None, sn, on).ratio()
            if sc > best_score:
                best_score = sc
                best_i = idx
        if best_i >= 0 and best_score >= 0.85 and best_i not in picks:
            picks.append(best_i)
    return picks

def get_merged_memory(q_key, quiz_memory):
    with cache_lock:
        g = global_qcache.get(q_key) or {}
        m = quiz_memory.get(q_key) or {}
        prov = provisional_qcache.get(q_key)
        wrong_list = list(dict.fromkeys((g.get("wrong") or []) + (m.get("wrong") or [])))
        return {
            "correct": list(m.get("correct") or g.get("correct") or []),
            "rightanswer": m.get("rightanswer") or g.get("rightanswer") or "",
            "wrong": wrong_list,
            "provisional": list(prov) if prov else []
        }

def extract_mc_from_soup(soup):
    items = []
    for q in soup.select(".que"):
        qtext_el = q.select_one(".qtext")
        if not qtext_el:
            continue
        qtext = qtext_el.get_text(" ", strip=True)
        inputs = [i for i in q.select(".answer input[type='radio'], .answer input[type='checkbox']") if i.get("value") != "-1"]
        if not inputs:
            continue
        is_multi = inputs[0].get("type") == "checkbox"
        raw_opts = [extract_option_label(inp_el) for inp_el in inputs]
        opts = [f"{idx+1}. {lbl}" for idx, lbl in enumerate(raw_opts)]
        items.append({
            "q_key": norm_name(qtext)[:180],
            "qtext": qtext,
            "inputs": inputs,
            "is_multi": is_multi,
            "raw_opts": raw_opts,
            "opts": opts
        })
    return items

def batch_solve_items_with_ai(ai_sess, keys, key_state, items, tag_label, retry_mode=False):
    result = {}
    if not items:
        return result

    temp = 0.15 if retry_mode else 0.0
    chunk_size = 8

    for b_start in range(0, len(items), chunk_size):
        if not state["running"]:
            return None
        batch = items[b_start:b_start + chunk_size]

        if len(batch) >= 2:
            blocks = []
            for idx, item in enumerate(batch, start=1):
                mode_txt = "MULTIPLE answers (JSON array of numbers)" if item["is_multi"] else "SINGLE best answer number"
                mem = item.get("mem") or {}
                hint_parts = []
                if mem.get("rightanswer"):
                    hint_parts.append(f"Official answer hint: {mem['rightanswer']}")
                if mem.get("wrong"):
                    hint_parts.append(f"ELIMINATED WRONG OPTIONS (NEVER PICK): {'; '.join(mem['wrong'])}")
                hint_line = ("\n" + "\n".join(hint_parts)) if hint_parts else ""
                blocks.append(f"Q{idx} [{mode_txt}]: {item['qtext']}{hint_line}\n" + "\n".join(item["opts"]))

            prompt = (
                "Carefully analyze EVERY question below with 100% precision. "
                "Pay close attention to negation words like NOT, EXCEPT, LEAST, FALSE, and Python code/indexing details. "
                "NEVER select any eliminated wrong option. "
                "Output ONLY a valid JSON object mapping \"Q1\", \"Q2\", ... to the exact 1-based option number "
                "(or JSON array of numbers for multi-select). Example: {\"Q1\": 2, \"Q2\": [1, 3]}\n\n"
                + "\n\n".join(blocks)
            )
            log(f"⚡ {tag_label} {len(batch)} ጥያቄዎች በ1 ጥሪ በጥራት እየተመለሱ ነው...")
            ans = ask_ai(ai_sess, keys, key_state, prompt, temperature=temp)
            if not ans:
                return None

            parsed = None
            try:
                jm = re.search(r"\{[\s\S]*\}", ans)
                if jm:
                    parsed = json.loads(jm.group(0))
            except Exception:
                parsed = None

            if isinstance(parsed, dict) and len(parsed) >= len(batch):
                for idx, item in enumerate(batch, start=1):
                    val = parsed.get(f"Q{idx}", parsed.get(str(idx), 1))
                    nums = [int(n) - 1 for n in re.findall(r"\d+", str(val))] or [0]
                    if not item["is_multi"]:
                        nums = [nums[0]]
                    valid_nums = [p for p in nums if 0 <= p < len(item["raw_opts"])] or [0]
                    chosen_texts = [item["raw_opts"][p] for p in valid_nums]
                    result[item["q_key"]] = {"indices": valid_nums, "texts": chosen_texts}
                    with cache_lock:
                        provisional_qcache[item["q_key"]] = chosen_texts
                continue

        for item in batch:
            if not state["running"]:
                return None
            mem = item.get("mem") or {}
            hint_parts = []
            if mem.get("rightanswer"):
                hint_parts.append(f"Official answer hint: {mem['rightanswer']}")
            if mem.get("wrong"):
                hint_parts.append(f"ELIMINATED WRONG OPTIONS (NEVER PICK): {'; '.join(mem['wrong'])}")
            hint_line = ("\n" + "\n".join(hint_parts)) if hint_parts else ""
            prompt = (
                f"Carefully verify the exact correct option number{'(s) separated by commas' if item['is_multi'] else ''}. "
                f"Pay close attention to NOT/EXCEPT/Python details. NEVER pick eliminated wrong options.{hint_line}\n"
                f"Reply ONLY with the number(s).\n\nQuestion:\n{item['qtext']}\n\nOptions:\n" + "\n".join(item["opts"])
            )
            ans = ask_ai(ai_sess, keys, key_state, prompt, temperature=temp)
            if not ans:
                return None
            nums = [int(n) - 1 for n in re.findall(r"\d+", ans)] or [0]
            if not item["is_multi"]:
                nums = [nums[0]]
            valid_nums = [p for p in nums if 0 <= p < len(item["raw_opts"])] or [0]
            chosen_texts = [item["raw_opts"][p] for p in valid_nums]
            result[item["q_key"]] = {"indices": valid_nums, "texts": chosen_texts}
            with cache_lock:
                provisional_qcache[item["q_key"]] = chosen_texts
    return result

def prefetch_entire_quiz_answers(s, ai_sess, first_resp, first_soup, tag_label, keys, key_state, quiz_memory, retry_mode=False):
    planned = {}
    cur_clean = first_resp.url.split("#")[0]
    page_urls = []
    seen_u = {cur_clean}

    for a in first_soup.select(".qn_buttons a.qnbutton[href*='attempt.php'], #mod_quiz_navblock a[href*='attempt.php'], .othernav a[href*='attempt.php']"):
        h = a.get("href")
        if not h or "summary.php" in h:
            continue
        full = urljoin(first_resp.url, h).split("#")[0]
        if "attempt.php" in full and full not in seen_u:
            seen_u.add(full)
            page_urls.append(full)

    if not page_urls:
        return planned

    all_soups = [first_soup]
    def _get_page(u):
        if not state["running"]:
            return None
        try:
            pr = s.get(u, timeout=16, verify=False)
            if "attempt.php" in pr.url:
                return BeautifulSoup(pr.text, "html.parser")
        except Exception:
            pass
        return None

    with ThreadPoolExecutor(max_workers=6) as ex:
        for sp in ex.map(_get_page, page_urls[:45]):
            if sp is not None:
                all_soups.append(sp)

    all_need_ai = []
    seen_q = set()
    cached_hits = 0

    for sp in all_soups:
        for item in extract_mc_from_soup(sp):
            qk = item["q_key"]
            if not qk or qk in seen_q:
                continue
            seen_q.add(qk)
            mem = get_merged_memory(qk, quiz_memory)
            if mem["correct"] and match_saved_option_indices(item["raw_opts"], mem["correct"]):
                cached_hits += 1
                continue
            if mem["rightanswer"] and not item["is_multi"] and match_saved_option_indices(item["raw_opts"], [mem["rightanswer"]]):
                cached_hits += 1
                continue
            if not retry_mode and mem["provisional"] and not mem["wrong"]:
                if match_saved_option_indices(item["raw_opts"], mem["provisional"]):
                    cached_hits += 1
                    continue
            item["mem"] = mem
            all_need_ai.append(item)

    if cached_hits > 0:
        log(f"🧠 {tag_label} {cached_hits} ጥያቄዎች ከCache በ0 ሰከንድ ተሞሉ!")

    if all_need_ai and state["running"]:
        solved = batch_solve_items_with_ai(ai_sess, keys, key_state, all_need_ai, tag_label, retry_mode=retry_mode)
        if solved is None:
            return None
        planned.update(solved)

    return planned

def solve_quiz(s, ai_sess, username, href, title, course_label, keys, key_state, quiz_memory, force_retry=False, is_blocking=False):
    tag_label = f"[{username.split('@')[0]}|{course_label[:16]}]"
    qr = s.get(href, timeout=22, verify=False)
    qsoup = BeautifulSoup(qr.text, "html.parser")

    if "not available unless" in qr.text.lower() or "sorry, this activity is currently hidden" in qr.text.lower():
        new_pr = extract_locked_prereqs(qsoup)
        log(f"🔒 {tag_label} '{title}' ተቆልፏል! ቅድመ-ሁኔታ: {', '.join(new_pr) if new_pr else 'ያልታወቀ'}")
        return False, None, new_pr

    passed, grade_info, pct = get_quiz_grade_status(qr.text)

    if grade_info == "no_attempts_left":
        return True, pct or 0.0, []
    if pct is not None and pct >= 99.5:
        return True, pct, []
    if passed is True and not force_retry:
        return True, pct or 85.0, []

    if pct is not None:
        learn_from_quiz_view(s, qr.text, qr.url, quiz_memory)

    ar = None
    cont = qsoup.find("a", href=re.compile(r"attempt\.php"))
    if cont:
        ar = s.get(urljoin(qr.url, cont["href"]), timeout=22, verify=False)
    else:
        form = qsoup.find("form", action=re.compile(r"startattempt\.php"))
        if not form:
            return True, pct or 0.0, extract_locked_prereqs(qsoup)
        fdata = build_safe_form_data(form, include_submit=True)
        ar = s.post(urljoin(qr.url, form["action"]), data=fdata, timeout=22, verify=False)

    if ar and "startattempt.php" in ar.url:
        psoup = BeautifulSoup(ar.text, "html.parser")
        pform = psoup.find("form", action=re.compile(r"startattempt\.php"))
        if pform:
            pdata = build_safe_form_data(pform, include_submit=True)
            pdata["preflightcheck"] = "1"
            ar = s.post(urljoin(ar.url, pform["action"]), data=pdata, timeout=22, verify=False)

    if not ar or ("attempt.php" not in ar.url and "summary.php" not in ar.url):
        log(f"⚠️ {tag_label} Quiz መጀመር አልተቻለም ({title})")
        return False, pct or 0.0, []

    planned_answers = {}
    if ar and "attempt.php" in ar.url and state["running"]:
        first_soup = BeautifulSoup(ar.text, "html.parser")
        planned = prefetch_entire_quiz_answers(
            s, ai_sess, ar, first_soup, tag_label, keys, key_state, quiz_memory, retry_mode=force_retry
        )
        if planned is None:
            return False, 0.0, []
        planned_answers = planned

    page_guard = 0
    while state["running"] and ar and "attempt.php" in ar.url and page_guard < 100:
        page_guard += 1
        asoup = BeautifulSoup(ar.text, "html.parser")
        aform = asoup.find("form", id="responseform")
        if not aform:
            break

        post_data = {}
        next_val = "Next page"
        for inp in aform.find_all(["input", "button"]):
            name = inp.get("name")
            if not name:
                continue
            nl = name.lower()
            if "cancel" in nl or "previous" in nl:
                continue
            itype = (inp.get("type") or "").lower()
            if itype == "hidden":
                post_data[name] = inp.get("value", "")
            elif itype == "submit" and name == "next":
                next_val = inp.get("value") or inp.get_text(strip=True) or "Next page"

        page_mc = extract_mc_from_soup(asoup)
        unsolved_mc = []
        for item in page_mc:
            qk = item["q_key"]
            mem = get_merged_memory(qk, quiz_memory)

            if mem["correct"]:
                picks = match_saved_option_indices(item["raw_opts"], mem["correct"])
                if picks:
                    if not item["is_multi"]:
                        picks = [picks[0]]
                    for p in picks:
                        post_data[item["inputs"][p]["name"]] = item["inputs"][p].get("value", "1")
                    continue
            if mem["rightanswer"] and not item["is_multi"]:
                picks = match_saved_option_indices(item["raw_opts"], [mem["rightanswer"]])
                if picks:
                    p = picks[0]
                    post_data[item["inputs"][p]["name"]] = item["inputs"][p].get("value", "1")
                    continue

            if not force_retry and mem["provisional"] and not mem["wrong"]:
                picks = match_saved_option_indices(item["raw_opts"], mem["provisional"])
                if picks:
                    if not item["is_multi"]:
                        picks = [picks[0]]
                    for p in picks:
                        post_data[item["inputs"][p]["name"]] = item["inputs"][p].get("value", "1")
                    continue

            if qk in planned_answers:
                pl = planned_answers[qk]
                picks = match_saved_option_indices(item["raw_opts"], pl.get("texts") or [])
                if not picks:
                    picks = [p for p in (pl.get("indices") or [0]) if 0 <= p < len(item["inputs"])]
                if not picks:
                    picks = [0]
                if not item["is_multi"]:
                    picks = [picks[0]]
                for p in picks:
                    post_data[item["inputs"][p]["name"]] = item["inputs"][p].get("value", "1")
                continue

            item["mem"] = mem
            unsolved_mc.append(item)

        if unsolved_mc:
            solved_now = batch_solve_items_with_ai(ai_sess, keys, key_state, unsolved_mc, tag_label, retry_mode=force_retry)
            if solved_now is None:
                return False, 0.0, []
            for item in unsolved_mc:
                pl = solved_now.get(item["q_key"], {"indices": [0]})
                for p in pl.get("indices", [0]):
                    if 0 <= p < len(item["inputs"]):
                        post_data[item["inputs"][p]["name"]] = item["inputs"][p].get("value", "1")

        for q in asoup.select(".que"):
            if not state["running"]:
                return False, 0.0, []
            qtext_el = q.select_one(".qtext")
            if not qtext_el:
                continue
            qtext = qtext_el.get_text(" ", strip=True)

            selects = q.select(".answer select")
            if selects:
                for sel in selects:
                    row = sel.find_parent("tr")
                    row_txt = row.select_one(".text").get_text(" ", strip=True) if row and row.select_one(".text") else ""
                    opts = [o for o in sel.find_all("option") if o.get("value") and o.get("value") != "0"]
                    opts_str = "\n".join([f"{i+1}. {o.get_text(strip=True)}" for i, o in enumerate(opts)])
                    prompt = f"Match the correct option number. Reply ONLY with the number.\nContext: {qtext}\nItem: {row_txt}\nOptions:\n{opts_str}"
                    ans = ask_ai(ai_sess, keys, key_state, prompt, temperature=0.0)
                    if not ans:
                        return False, 0.0, []
                    m = re.search(r"\d+", ans)
                    pick = int(m.group()) - 1 if m else 0
                    if 0 <= pick < len(opts):
                        post_data[sel["name"]] = opts[pick]["value"]
                continue

            txt_inps = q.select(".answer input[type='text'], .answer textarea")
            for ti in txt_inps:
                if not ti.get("name"):
                    continue
                prompt = f"Give a concise, exact correct answer to this question:\n{qtext}"
                ans = ask_ai(ai_sess, keys, key_state, prompt, temperature=0.0)
                if not ans:
                    return False, 0.0, []
                post_data[ti["name"]] = ans.strip()[:300]

        post_data["next"] = next_val
        ar = s.post(urljoin(ar.url, aform["action"]), data=post_data, timeout=22, verify=False)

    if not state["running"]:
        return False, 0.0, []

    if ar and "summary.php" in ar.url:
        ssoup = BeautifulSoup(ar.text, "html.parser")
        sform = ssoup.find("form", action=re.compile(r"processattempt\.php"))
        if sform:
            sdata = build_safe_form_data(sform, include_submit=False)
            sdata["finishattempt"] = "1"
            sub_r = s.post(urljoin(ar.url, sform["action"]), data=sdata, timeout=22, verify=False)
            if sub_r and "review.php" in sub_r.url:
                learn_from_review_html(sub_r.text, quiz_memory)

    check_r = s.get(href, timeout=22, verify=False)
    passed_after, info_after, pct_after = get_quiz_grade_status(check_r.text)

    learn_from_quiz_view(s, check_r.text, check_r.url, quiz_memory)

    if passed_after is True:
        log(f"✅ {tag_label} '{title}' በትክክል አልፏል ({info_after})!")
        return True, (pct_after if pct_after is not None else 90.0), []
    if not is_blocking and info_after != "failed_badge" and pct_after is not None and pct_after >= 70.0:
        log(f"✅ {tag_label} '{title}' ተጠናቋል ({info_after})!")
        return True, pct_after, []

    log(f"🔁 {tag_label} '{title}' ({info_after}) — የተሳሳተውን ከReview አስተካክሎ ዳግም ይሞክራል...")
    return False, pct_after or 0.0, []

def get_section_title(act):
    if not act:
        return ""
    sec = act.find_parent(["li", "div"], class_=re.compile(r"section"))
    if not sec:
        return ""
    h = sec.select_one("h2, h3, .sectionname")
    return h.get_text(" ", strip=True) if h else ""

def collect_course_pages(s, course_url, inner_workers=4):
    r = s.get(course_url, timeout=22, verify=False)
    soup = BeautifulSoup(r.text, "html.parser")
    sesskey = extract_sesskey(r.text)
    soups = [soup]

    m = re.search(r"id=(\d+)", course_url)
    cid = m.group(1) if m else ""
    if cid:
        sec_urls = []
        seen = {course_url.split("#")[0]}
        for a in soup.find_all("a", href=True):
            href = urljoin(course_url, a["href"]).split("#")[0]
            if re.search(rf"/course/view\.php\?id={cid}&section=\d+", href) or re.search(r"/course/section\.php\?id=\d+", href):
                if href not in seen:
                    seen.add(href)
                    sec_urls.append(href)
        if sec_urls and len(soup.select("a[href*='/mod/quiz/view.php']")) < 3:
            def _fetch_sec(u):
                try:
                    sr = s.get(u, timeout=18, verify=False)
                    return BeautifulSoup(sr.text, "html.parser")
                except Exception:
                    return None
            with ThreadPoolExecutor(max_workers=inner_workers) as ex:
                for ss in ex.map(_fetch_sec, sec_urls[:20]):
                    if ss:
                        soups.append(ss)
    return soups, sesskey

def process_single_course(s, ai_sess, username, course_url, course_num, total_courses, keys, key_state, inner_workers=4):
    course_label = f"Course {course_num}"
    short_u = username.split("@")[0]
    update_user_status(username, step=f"ኮርስ {course_num}/{total_courses} እየከፈተ ነው...")

    grades_map, grade_quizzes = fetch_course_grades_info(s, course_url)

    passed_quizzes = set()
    quiz_tries = {}
    quiz_memories = {}
    visited_urls = set()
    extra_locked_prereqs = []
    c_title_set = False
    cert_downloaded = False

    for _round in range(150):
        if not state["running"]:
            break
        soups, sesskey = collect_course_pages(s, course_url, inner_workers=inner_workers)
        main_soup = soups[0]

        if not c_title_set:
            h1 = main_soup.find("h1")
            if h1 and h1.get_text(strip=True):
                course_label = h1.get_text(" ", strip=True)[:34]
            c_title_set = True
            update_user_status(username, step=f"ኮርስ {course_num}/{total_courses}: {course_label}")

        locked_prereqs = []
        seen_lp = set()
        for sp in soups:
            for lp in extract_locked_prereqs(sp):
                ln = norm_name(lp)
                if ln and ln not in seen_lp:
                    seen_lp.add(ln)
                    locked_prereqs.append(lp)
        for lp in extra_locked_prereqs:
            ln = norm_name(lp)
            if ln and ln not in seen_lp:
                seen_lp.add(ln)
                locked_prereqs.append(lp)

        reading_batch = []
        feedback_batch = []
        quiz_dict = {}
        cert_urls = []
        did_something = False

        for sp in soups:
            for act in sp.select("li.activity, .activity-item"):
                if not state["running"]:
                    break
                if try_manual_mark_done(s, act, sesskey):
                    did_something = True

                link = act.select_one("a.aalink, .activityname a, .activityinstance a, a[href*='/mod/']")
                if not link or not link.get("href"):
                    continue
                href = urljoin(course_url, link["href"]).split("#")[0]
                title = clean_link_title(link)[:65]
                sec_title = get_section_title(act)

                if is_cert_activity(act, href, title, sec_title):
                    if href not in cert_urls:
                        cert_urls.append(href)
                    continue

                if "/mod/quiz/view.php" in href:
                    if href not in quiz_dict:
                        quiz_dict[href] = (title, act)
                    continue

                if "/mod/feedback/" in href and href not in visited_urls and not is_activity_done(act):
                    feedback_batch.append((href, title))
                    continue

                if "/mod/" in href and href not in visited_urls and not is_activity_done(act):
                    reading_batch.append((href, title))

            for a in sp.find_all("a", href=True):
                href = urljoin(course_url, a["href"]).split("#")[0]
                title = clean_link_title(a)[:65]
                if "/mod/quiz/view.php" in href and href not in quiz_dict:
                    quiz_dict[href] = (title, None)
                elif is_cert_url(href) and href not in cert_urls:
                    cert_urls.append(href)

        for g_href, g_title, _g_pct in grade_quizzes:
            if g_href not in quiz_dict:
                quiz_dict[g_href] = (g_title, None)

        unlocked_quizzes = [(h, t, a) for h, (t, a) in quiz_dict.items()]

        if cert_urls and not cert_downloaded and state["running"]:
            for c_idx_u, cu in enumerate(cert_urls):
                lbl = course_label if c_idx_u == 0 else f"{course_label}_{c_idx_u+1}"
                if claim_course_cert(s, username, lbl, cu, silent_if_locked=True):
                    cert_downloaded = True
            if cert_downloaded and not locked_prereqs:
                log(f"⚡ [{short_u}] {course_label} ሰርተፍኬት ቀድሞ ዝግጁ ነበር — ወዲያው ወርዷል!")
                break

        if reading_batch and state["running"]:
            log(f"📚 [{short_u}|{course_label[:16]}] {len(reading_batch)} ትምህርቶችን በፍጥነት እያነበበ ነው...")
            def _read_one(item):
                if not state["running"]:
                    return
                complete_book_or_page(s, item[0])
            with ThreadPoolExecutor(max_workers=inner_workers) as ex:
                list(ex.map(_read_one, reading_batch))
            for u, _t in reading_batch:
                visited_urls.add(u)
            did_something = True

        for f_url, f_title in feedback_batch:
            if not state["running"]:
                break
            complete_feedback_activity(s, f_url)
            visited_urls.add(f_url)
            did_something = True

        blocking_quizzes = []
        normal_quizzes = []
        for q_href, q_title, q_act in unlocked_quizzes:
            is_blocking = any(names_match(q_title, lp) for lp in locked_prereqs)
            if is_blocking:
                if q_href in passed_quizzes and quiz_tries.get(q_href, 0) < 4 and grades_map.get(q_href, 0.0) < 99.5:
                    passed_quizzes.discard(q_href)
                blocking_quizzes.append((q_href, q_title, q_act, True))
            else:
                normal_quizzes.append((q_href, q_title, q_act, False))

        ordered_quizzes = blocking_quizzes + normal_quizzes
        quiz_done_this_round = False

        for q_href, q_title, q_act, is_blocking in ordered_quizzes:
            if not state["running"]:
                break
            if q_href in passed_quizzes:
                continue

            prev_pct = grades_map.get(q_href)
            if not is_blocking and prev_pct is not None and prev_pct >= 80.0:
                passed_quizzes.add(q_href)
                continue
            if not is_blocking and q_act is not None and is_activity_done(q_act):
                passed_quizzes.add(q_href)
                continue
            if is_blocking and prev_pct is not None and prev_pct >= 99.5:
                passed_quizzes.add(q_href)
                continue

            max_tries = 4 if is_blocking else 3
            tries = quiz_tries.get(q_href, 0)
            if tries >= max_tries:
                passed_quizzes.add(q_href)
                continue

            quiz_tries[q_href] = tries + 1
            q_mem = quiz_memories.setdefault(q_href, {})
            tag = "🔓 " if is_blocking else ""
            update_user_status(username, step=f"ኮርስ {course_num}/{total_courses} • {q_title[:24]}")
            log(f"📝 [{short_u}|{course_label[:16]}] {tag}{q_title} (ሙከራ {tries+1}/{max_tries})")

            need_retry_mode = (tries > 0) or (is_blocking and prev_pct is not None and prev_pct < 99.5)
            ok, new_pct, discovered_prereqs = solve_quiz(
                s, ai_sess, username, q_href, q_title, course_label, keys, key_state, q_mem,
                force_retry=need_retry_mode,
                is_blocking=is_blocking
            )
            if not state["running"]:
                break

            if new_pct is not None:
                grades_map[q_href] = max(grades_map.get(q_href, 0.0), new_pct)

            if discovered_prereqs:
                for dp in discovered_prereqs:
                    if dp not in extra_locked_prereqs:
                        extra_locked_prereqs.append(dp)
                did_something = True
                quiz_done_this_round = True
                break

            if ok:
                passed_quizzes.add(q_href)
            quiz_done_this_round = True
            did_something = True

            if is_blocking or "final" in q_title.lower():
                break

        if not state["running"]:
            break

        if cert_urls and not cert_downloaded and state["running"]:
            for c_idx_u, cu in enumerate(cert_urls):
                lbl = course_label if c_idx_u == 0 else f"{course_label}_{c_idx_u+1}"
                if claim_course_cert(s, username, lbl, cu, silent_if_locked=True):
                    cert_downloaded = True
            if cert_downloaded and not locked_prereqs:
                break

        if not did_something and not quiz_done_this_round:
            if not cert_downloaded and locked_prereqs:
                log(f"⚠️ [{short_u}] {course_label} ገና የተቆለፈ ቅድመ-ሁኔታ: {', '.join(locked_prereqs[:3])}")
            break

    if not state["running"]:
        save_state_disk()
        return

    if not cert_downloaded:
        soups, _ = collect_course_pages(s, course_url, inner_workers=inner_workers)
        final_certs = []
        for sp in soups:
            for act in sp.select("li.activity, .activity-item"):
                link = act.select_one("a.aalink, .activityname a, .activityinstance a, a[href*='/mod/']")
                if not link or not link.get("href"):
                    continue
                href = urljoin(course_url, link["href"]).split("#")[0]
                title = clean_link_title(link)
                if is_cert_activity(act, href, title, get_section_title(act)):
                    if href not in final_certs:
                        final_certs.append(href)
            for a in sp.find_all("a", href=True):
                href = urljoin(course_url, a["href"]).split("#")[0]
                if is_cert_url(href) and href not in final_certs:
                    final_certs.append(href)
        for c_idx_u, cu in enumerate(final_certs):
            lbl = course_label if c_idx_u == 0 else f"{course_label}_{c_idx_u+1}"
            if claim_course_cert(s, username, lbl, cu, silent_if_locked=False):
                cert_downloaded = True

    if cert_downloaded:
        log(f"✅ [{short_u}] {course_label} ተጠናቆ PDF ወርዷል!")
    save_state_disk()

def run_single_account(username, password, manual_courses, keys, key_state, inner_workers):
    if not state["running"]:
        return
    update_user_status(username, status="running", step="Login እየተደረገ ነው...", error="")
    login_url = "https://digitalamhara.et/dl/login/index.php"

    try:
        s = make_session(pool_size=max(8, inner_workers + 4), verify=False)
        ai_sess = make_session(pool_size=4, verify=True)

        r = s.get(login_url, timeout=22, verify=False)
        soup = BeautifulSoup(r.text, "html.parser")
        token_el = soup.find("input", {"name": "logintoken"})
        token = token_el["value"] if token_el else ""

        r = s.post(login_url, data={
            "anchor": "",
            "logintoken": token,
            "username": username,
            "password": password
        }, timeout=22, verify=False)

        if "login/index.php" in r.url:
            msg = "Login አልተሳካም (Email/Password ተሳስቷል)"
            log(f"❌ [{username}] {msg}")
            update_user_status(username, status="error", step="", error=msg)
            return

        sesskey = extract_sesskey(r.text)
        log(f"✅ [{username}] Login ተሳክቷል!")
        check_my_certificates_page(s, username)

        courses = find_user_courses(s, manual_courses, sesskey)
        if not courses:
            courses = [
                "https://digitalamhara.et/dl/course/view.php?id=2",
                "https://digitalamhara.et/dl/course/view.php?id=3",
                "https://digitalamhara.et/dl/course/view.php?id=4"
            ]

        log(f"📚 [{username}] {len(courses)} ኮርሶች ተገኝተዋል፤ በፍጥነት ይሰራሉ...")
        for c_idx, c_url in enumerate(courses, start=1):
            if not state["running"]:
                break
            process_single_course(s, ai_sess, username, c_url, c_idx, len(courses), keys, key_state, inner_workers=inner_workers)

        if state["running"]:
            check_my_certificates_page(s, username)
            update_user_status(username, status="done", step="ሁሉም ኮርሶች ተጠናቀዋል!", inc_cert=True)
            log(f"🎉 [{username}] ሁሉም ኮርሶች ተጠናቀዋል!")
        else:
            update_user_status(username, status="error", error=state["aborted_reason"] or "ቆሟል")
    except Exception as e:
        log(f"❌ [{username}] ስህተት: {e}")
        update_user_status(username, status="error", error=str(e)[:80])
    finally:
        save_state_disk()

def run_multi_worker(accounts, manual_courses, keys, concurrency):
    state["running"] = True
    state["aborted_reason"] = ""
    key_state = {"rr": 0}

    threading.Thread(target=keep_alive_loop, daemon=True).start()

    try:
        provs = sorted(set(detect_provider(k) for k in keys))
        workers = max(1, min(5, int(concurrency), len(accounts)))
        inner_workers = max(3, min(8, 12 // workers))
        log(f"🚀 {len(accounts)} ሰዎች በ{workers} ቀጥተኛ መስመር (Parallel) ተጀምረዋል! (AI: {', '.join(provs).upper()} • {len(keys)} Key)")

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = [
                ex.submit(run_single_account, acc["email"], acc["password"], manual_courses, keys, key_state, inner_workers)
                for acc in accounts
            ]
            for fut in futures:
                fut.result()

        if state["running"] and not state["aborted_reason"]:
            log(f"🏆 የሁሉም {len(accounts)} ሰዎች ስራ ተጠናቋል! ጠቅላላ PDF ሰርተፍኬቶች: {len(state['certs'])} (በZIP ወይም በተናጠል አውርድ)።")
        elif state["aborted_reason"]:
            log(f"🛑 ስራው ሳይጨርስ ቆሟል: {state['aborted_reason']}")
    except Exception as e:
        state["aborted_reason"] = str(e)
        log(f"❌ አጠቃላይ ስህተት: {e}")
    finally:
        state["running"] = False
        save_state_disk()

def get_cert_item(cid):
    with state_lock:
        item = cert_files.get(cid)
    if item:
        return item
    try:
        for fname in os.listdir(CERT_DIR):
            if fname.startswith(f"{cid}_"):
                fpath = os.path.join(CERT_DIR, fname)
                with open(fpath, "rb") as f:
                    return {"filename": fname[len(cid)+1:], "data": f.read()}
    except Exception:
        pass
    return None

@app.route("/")
def index():
    if not state.get("base_url") and request.host_url:
        state["base_url"] = request.host_url.rstrip("/")
    return render_template_string(HTML)

@app.route("/ping")
def ping():
    return "ok", 200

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

@app.route("/download_all_zip")
def download_all_zip():
    with state_lock:
        certs_snap = list(state["certs"])
    buf = io.BytesIO()
    added = 0
    used_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for c in certs_snap:
            if not c.get("is_pdf"):
                continue
            item = get_cert_item(c["id"])
            if not item:
                continue
            fname = item["filename"]
            while fname in used_names:
                fname = f"{c['id'][:4]}_{fname}"
            used_names.add(fname)
            zf.writestr(fname, item["data"])
            added += 1
    if added == 0:
        return "ገና የወረደ PDF ሰርተፍኬት የለም።", 404
    buf.seek(0)
    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": 'attachment; filename="All_Certificates.zip"'}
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
    if not state.get("base_url") and request.host_url:
        state["base_url"] = request.host_url.rstrip("/")
    if state["running"]:
        return jsonify({"ok": False, "message": "ቦቱ አሁንም እየሰራ ነው! መጀመሪያ '⏹️ አቁም' ይበሉ።"})
    d = request.json or {}
    accounts = []
    seen_em = set()
    for a in (d.get("accounts") or []):
        em = (a.get("email") or "").strip()
        pw = (a.get("password") or "").strip()
        if em and pw and em not in seen_em:
            seen_em.add(em)
            accounts.append({"email": em, "password": pw})

    if not accounts and d.get("email") and d.get("password"):
        accounts.append({"email": d["email"].strip(), "password": d["password"].strip()})

    keys = [k.strip() for k in re.split(r"[\n,\s]+", d.get("api_keys", "")) if k.strip()]
    if not accounts or not keys:
        return jsonify({"ok": False, "message": "ቢያንስ 1 ሰው Email/Password እና 1 API Key ሙላ!"})

    concurrency = max(1, min(5, int(d.get("concurrency") or 3)))

    with ai_lock:
        for k in keys:
            dead_pairs.discard(("KEY", k))

    with state_lock:
        state["aborted_reason"] = ""
        state["users"] = [
            {"email": a["email"], "status": "queued", "step": "ወረፋ ላይ...", "certs_count": 0, "error": ""}
            for a in accounts
        ]
        new_emails = {a["email"] for a in accounts}
        state["certs"] = [c for c in state["certs"] if c.get("user") in new_emails]
        state["logs"] = [f"🚀 {len(accounts)} አካውንት(ቶች) በአንድ ጊዜ ለመስራት ተዘጋጅተዋል..."]

    save_state_disk()
    threading.Thread(
        target=run_multi_worker,
        args=(accounts, d.get("courses", ""), keys, concurrency),
        daemon=True
    ).start()
    return jsonify({"ok": True, "message": "ተጀምሯል"})

@app.route("/stop", methods=["POST"])
def stop():
    state["running"] = False
    state["aborted_reason"] = "በተጠቃሚ ቆሟል"
    log("⏹️ ቦቱ ቆሟል።")
    save_state_disk()
    return jsonify({"ok": True})

@app.route("/reset", methods=["POST"])
def reset():
    state["running"] = False
    with state_lock:
        state["aborted_reason"] = ""
        state["users"] = []
        state["certs"] = []
        cert_files.clear()
        state["logs"] = ["🔄 ታሪክና የሰርተፍኬት ዝርዝር ጸድቷል። አዳዲስ ሰዎችን አስገብተህ ጀምር (API Keys እና የተማሩ መልሶች አልጠፉም)።"]
    save_state_disk()
    return jsonify({"ok": True})

@app.route("/status")
def status():
    with state_lock:
        with cache_lock:
            cc = len(global_qcache)
        return jsonify({
            "running": state["running"],
            "aborted_reason": state["aborted_reason"],
            "users": state["users"],
            "certs": state["certs"],
            "cache_count": cc,
            "logs": state["logs"][-160:]
        })

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
