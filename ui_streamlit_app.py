# ui_chat_app.py
# Streamlit Chat – Pro ChatGPT‑style UI with multi‑image compose and solid error handling
# This version fixes common runtime issues, prevents duplicate uploads, and avoids
# auto-processing old conversations. It also gracefully handles 422 short‑prompt errors
# from the backend by returning a friendly greeting locally.

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
import mimetypes
from contextlib import closing
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import requests
import streamlit as st

DB_PATH = os.environ.get("CHAT_DB_PATH", "chats.db")
APP_TITLE = "HONEST EGY TRADING"
DEFAULT_API_URL = os.environ.get("API_URL", "http://localhost:8000")
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "uploads")
UPLOADER_KEY = "composer_uploader"  # file_uploader state key so we can clear after send

# -----------------------------
# Helpers
# -----------------------------

def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def save_attachment(conv_id: str, name: str, data: bytes) -> str:
    folder = os.path.join(UPLOAD_DIR, conv_id)
    ensure_dir(folder)
    safe_name = f"{uuid.uuid4()}_{os.path.basename(name)}"
    path = os.path.join(folder, safe_name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def load_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def guess_mime(path: str, fallback: str = "application/octet-stream") -> str:
    mt, _ = mimetypes.guess_type(path)
    return mt or fallback


def is_arabic(text: str) -> bool:
    return bool(re.search(r"[؀-ۿ]", text or ""))


def friendly_greeting(text: str) -> str:
    if is_arabic(text):
        return "أهلاً 👋 أنا Honest EGY Trader. تفضل: (1) نظرة سريعة على الذهب اليوم، (2) قراءة الشارت، أم (3) خطة صفقة (دخول/وقف/أهداف)؟"
    return "Hi 👋 I’m Honest EGY Trader. Want a quick gold outlook, a chart read, or a full trade plan (entry/stop/targets)?"

# -----------------------------
# SQLite persistence
# -----------------------------

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with closing(_connect()) as conn, conn:  # autocommit
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
              id TEXT PRIMARY KEY,
              title TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              conv_id TEXT NOT NULL,
              role TEXT NOT NULL CHECK(role IN ('user','assistant','error')),
              content TEXT NOT NULL,
              data TEXT,
              ts TEXT NOT NULL,
              FOREIGN KEY(conv_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
            """
        )


def list_conversations() -> List[sqlite3.Row]:
    with closing(_connect()) as conn:
        return list(
            conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations ORDER BY datetime(updated_at) DESC"
            )
        )


def create_conversation(title: str = "New Chat") -> str:
    conv_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO conversations(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (conv_id, title, now, now),
        )
    return conv_id


def rename_conversation(conv_id: str, title: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute(
            "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
            (title, datetime.now(timezone.utc).isoformat(), conv_id),
        )


def delete_conversation(conv_id: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM messages WHERE conv_id = ?", (conv_id,))
        conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))


def add_message(conv_id: str, role: str, content: str, data: Optional[dict] = None) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO messages(conv_id, role, content, data, ts) VALUES (?,?,?,?,?)",
            (
                conv_id,
                role,
                content,
                json.dumps(data or {}, ensure_ascii=False),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), conv_id),
        )


def load_messages(conv_id: str) -> List[sqlite3.Row]:
    with closing(_connect()) as conn:
        return list(
            conn.execute(
                "SELECT role, content, data, ts FROM messages WHERE conv_id = ? ORDER BY id ASC",
                (conv_id,),
            )
        )

# -----------------------------
# API helpers
# -----------------------------

def health_check(api_url: str, api_key: str | None) -> Tuple[bool, str]:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        r = requests.get(f"{api_url}/health", headers=headers, timeout=12)
        if r.status_code == 200:
            data = r.json()
            return True, data.get("api_connection", "ok")
        return False, f"HTTP {r.status_code}"
    except requests.exceptions.Timeout:
        return False, "timeout"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def send_text(api_url: str, api_key: str | None, prompt: str, model: str) -> Dict:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    payload = {
        "prompt": prompt,
        "analysis_type": "general",
        "max_tokens": 1500,
        "model": model,
        "store": True,
    }
    try:
        r = requests.post(
            f"{api_url}/trading/text-analysis", json=payload, headers=headers, timeout=90
        )
    except Exception as e:
        return {"success": False, "error": str(e), "response": "Network error", "status_code": None}

    if r.status_code == 200:
        return r.json()

    # bubble up details for caller-side fallback (e.g., 422 short text)
    try:
        body = r.json()
    except Exception:
        body = {"text": r.text}
    return {
        "success": False,
        "error": f"HTTP {r.status_code}",
        "response": body,
        "status_code": r.status_code,
    }


def send_chart(api_url: str, api_key: str | None, prompt: str, model: str, file) -> Dict:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    if isinstance(file, dict):
        name = file.get("name", "chart")
        content_type = file.get("type") or "application/octet-stream"
        blob = file.get("bytes")
        files = {"image": (name, blob, content_type)}
    else:
        name = getattr(file, "name", "chart")
        content_type = getattr(file, "type", "application/octet-stream")
        blob = file.getvalue()
        files = {"image": (name, blob, content_type)}

    data = {"prompt": prompt or "Analyze these charts and provide insights.", "max_tokens": 1500, "model": model, "store": True}
    try:
        r = requests.post(
            f"{api_url}/trading/chart-upload", files=files, data=data, headers=headers, timeout=120
        )
    except Exception as e:
        return {"success": False, "error": str(e), "response": "Network error", "status_code": None}

    if r.status_code == 200:
        return r.json()

    try:
        body = r.json()
    except Exception:
        body = {"text": r.text}
    return {
        "success": False,
        "error": f"HTTP {r.status_code}",
        "response": body,
        "status_code": r.status_code,
    }

# -----------------------------
# Streamlit page setup
# -----------------------------

st.set_page_config(page_title=APP_TITLE, page_icon="💹", layout="wide")

# Compact CSS polish
st.markdown(
    """
    <style>
    .attach-row { margin-top: 0.25rem; }
    .stFileUploader label { display:none; }
    .thumb-grid img { border-radius: 0.75rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.markdown(f"## {APP_TITLE}")
    with st.expander("⚙️ Settings", expanded=False):
        api_url = st.text_input("API URL", value=st.session_state.get("api_url", DEFAULT_API_URL))
        api_key = st.text_input("API Key", value=st.session_state.get("api_key", ""), type="password")
        model = st.selectbox("Model", ["gpt-4o-mini", "gpt-4o", "gpt-4-turbo"], index=0)
        if st.button("🔍 Check API"):
            ok, msg = health_check(api_url, api_key)
            st.session_state["api_status"] = (ok, msg)
        st.session_state["api_url"] = api_url
        st.session_state["api_key"] = api_key
        st.session_state["model"] = model

    status = st.session_state.get("api_status")
    if status is not None:
        ok, msg = status
        st.success(f"API OK · {msg}") if ok else st.error(f"API Offline · {msg}")

    st.divider()

    # Conversations panel
    init_db()
    if st.button("➕ New chat", use_container_width=True):
        st.session_state["conv_id"] = create_conversation()
        st.session_state["pending_reply_for"] = None
        st.rerun()

    convs = list_conversations()
    selected = st.session_state.get("conv_id")
    for conv in convs:
        is_active = conv["id"] == selected
        cols = st.columns([0.75, 0.125, 0.125])
        with cols[0]:
            if st.button(
                ("💬 " if is_active else "") + conv["title"], key=f"open-{conv['id']}", use_container_width=True,
            ):
                st.session_state["conv_id"] = conv["id"]
                st.session_state["pending_reply_for"] = None
                st.rerun()
        with cols[1]:
            if st.button("✏️", key=f"rename-{conv['id']}"):
                new_title = st.text_input(
                    "Rename chat", value=conv["title"], key=f"rename-input-{conv['id']}"
                )
                if new_title and st.button("Save", key=f"save-rename-{conv['id']}"):
                    rename_conversation(conv["id"], new_title.strip())
                    st.rerun()
        with cols[2]:
            if st.button("🗑️", key=f"del-{conv['id']}"):
                delete_conversation(conv["id"])
                if conv["id"] == st.session_state.get("conv_id"):
                    st.session_state["conv_id"] = None
                st.session_state["pending_reply_for"] = None
                st.rerun()

    st.divider()
    if st.button("📦 Export all", use_container_width=True):
        dump = {"conversations": [], "exported_at": datetime.now(timezone.utc).isoformat()}
        for conv in list_conversations():
            msgs = [
                {
                    "role": row["role"],
                    "content": row["content"],
                    "data": json.loads(row["data"]) if row["data"] else {},
                    "ts": row["ts"],
                }
                for row in load_messages(conv["id"])
            ]
            dump["conversations"].append(
                {
                    "id": conv["id"],
                    "title": conv["title"],
                    "created_at": conv["created_at"],
                    "updated_at": conv["updated_at"],
                    "messages": msgs,
                }
            )
        st.download_button(
            label="💾 Download JSON",
            data=json.dumps(dump, ensure_ascii=False, indent=2),
            file_name=f"honest_egy_trading_{int(time.time())}.json",
            mime="application/json",
            use_container_width=True,
        )

    up = st.file_uploader("Import JSON", type=["json"], accept_multiple_files=False)
    if up is not None and st.button("⬆️ Import"):
        try:
            payload = json.loads(up.getvalue())
            for conv in payload.get("conversations", []):
                with closing(_connect()) as conn, conn:
                    exists = conn.execute(
                        "SELECT 1 FROM conversations WHERE id = ?",
                        (conv["id"],),
                    ).fetchone()
                    if not exists:
                        conn.execute(
                            "INSERT INTO conversations(id, title, created_at, updated_at) VALUES (?,?,?,?)",
                            (
                                conv["id"],
                                conv.get("title", "Imported Chat"),
                                conv.get("created_at", datetime.now(timezone.utc).isoformat()),
                                conv.get("updated_at", datetime.now(timezone.utc).isoformat()),
                            ),
                        )
                    for m in conv.get("messages", []):
                        conn.execute(
                            "INSERT INTO messages(conv_id, role, content, data, ts) VALUES (?,?,?,?,?)",
                            (
                                conv["id"],
                                m.get("role", "user"),
                                m.get("content", ""),
                                json.dumps(m.get("data", {}), ensure_ascii=False),
                                m.get("ts", datetime.now(timezone.utc).isoformat()),
                            ),
                        )
            st.success("Imported ✔️")
            st.rerun()
        except Exception as e:
            st.error(f"Import failed: {e}")

# -----------------------------
# Main area
# -----------------------------

st.title(APP_TITLE)

# Ensure conversation & state
if not st.session_state.get("conv_id"):
    st.session_state["conv_id"] = create_conversation()
if "pending_files" not in st.session_state:
    st.session_state["pending_files"] = []  # list of dicts: {name,type,bytes}
if "pending_files_sigs" not in st.session_state:
    st.session_state["pending_files_sigs"] = set()  # {(name, size)}
if "pending_reply_for" not in st.session_state:
    st.session_state["pending_reply_for"] = None  # holds conv_id when we should process

conv_id = st.session_state["conv_id"]

# Render history
for row in load_messages(conv_id):
    role = row["role"]
    data = json.loads(row["data"]) if row["data"] else {}
    with st.chat_message("assistant" if role == "assistant" else "user"):
        st.markdown(row["content"])
        if role == "assistant":
            conf = data.get("confidence_score")
            ideas = data.get("trade_ideas") or []
            if conf is not None:
                st.metric("Confidence", f"{conf}%")
            if ideas:
                st.write("**Trade ideas**")
                st.dataframe(ideas, use_container_width=True)
        else:
            imgs = data.get("images", [])
            if imgs:
                cols = st.columns(min(4, len(imgs)))
                for i, img in enumerate(imgs):
                    with cols[i % len(cols)]:
                        try:
                            st.image(load_bytes(img["path"]), caption=img.get("name", "image"), use_column_width=True)
                        except Exception:
                            st.caption(f"[missing attachment] {img.get('name','image')}")

# Composer: attachments + chat input (ChatGPT-like paper-clip)
st.markdown("<div class='attach-row'>", unsafe_allow_html=True)
new_files = st.file_uploader(
    "Attach images (multi)",
    type=["png", "jpg", "jpeg", "gif", "bmp", "webp"],
    accept_multiple_files=True,
    label_visibility="collapsed",
    key=UPLOADER_KEY,
)
if new_files:
    for f in new_files:
        data = f.getvalue()
        sig = (f.name, len(data))
        # Deduplicate across reruns
        if sig not in st.session_state["pending_files_sigs"]:
            st.session_state["pending_files"].append({
                "name": f.name,
                "type": getattr(f, "type", guess_mime(f.name)),
                "bytes": data,
            })
            st.session_state["pending_files_sigs"].add(sig)

st.markdown("</div>", unsafe_allow_html=True)

# Preview attached images
if st.session_state["pending_files"]:
    st.caption("Attached images:")
    cols = st.columns(min(4, len(st.session_state["pending_files"])))
    for i, item in enumerate(st.session_state["pending_files"]):
        with cols[i % len(cols)]:
            try:
                st.image(item["bytes"], caption=item["name"], use_column_width=True)
            except Exception:
                st.caption(item["name"])

    send_imgs_only = st.button("Send images", key="send_images")
else:
    send_imgs_only = False

prompt = st.chat_input("Type a message…")

# Decide to send
send_trigger = send_imgs_only or (prompt is not None and len((prompt or "").strip()) > 0)

if send_trigger:
    attached_meta: List[dict] = []
    for item in st.session_state["pending_files"]:
        path = save_attachment(conv_id, item["name"], item["bytes"])
        attached_meta.append({"name": item["name"], "path": path, "type": item.get("type")})

    user_text = (prompt or "").strip()
    if not user_text and attached_meta:
        user_text = "📎 Sent image(s)"

    add_message(conv_id, "user", user_text, data={"images": attached_meta})

    # Clear composer and signal that this conv needs processing
    st.session_state["pending_files"] = []
    st.session_state["pending_files_sigs"] = set()
    st.session_state["pending_reply_for"] = conv_id
    st.session_state.pop(UPLOADER_KEY, None)  # clear uploader widget so images are not re-attached on rerun
    st.rerun()

# Process only if this conversation actually triggered a send
if st.session_state.get("pending_reply_for") == conv_id:
    msgs = load_messages(conv_id)
    if msgs and msgs[-1]["role"] == "user":
        last_user = msgs[-1]
        user_text = last_user["content"]
        data = json.loads(last_user["data"]) if last_user["data"] else {}
        attached = data.get("images", [])

        api_url = st.session_state.get("api_url", DEFAULT_API_URL)
        api_key = st.session_state.get("api_key", "") or None
        model = st.session_state.get("model", "gpt-4o-mini")

        assembled_texts: List[str] = []
        combined_ideas: List[dict] = []
        confs: List[float] = []

        with st.spinner("Thinking…"):
            # 1) Text path
            if user_text and user_text != "📎 Sent image(s)":
                r = send_text(api_url, api_key, user_text, model)
                if r.get("success"):
                    assembled_texts.append(r.get("response", ""))
                    combined_ideas.extend(r.get("trade_ideas", []) or [])
                    if r.get("confidence_score") is not None:
                        confs.append(r.get("confidence_score"))
                else:
                    # Friendly fallback for 422 short input
                    if r.get("status_code") == 422:
                        assembled_texts.append(friendly_greeting(user_text))
                    else:
                        assembled_texts.append(f"Text analysis failed: {r.get('error')}")

            # 2) Each image separately
            for idx, img in enumerate(attached):
                file_dict = {
                    "name": os.path.basename(img.get("path", img.get("name", f"image_{idx+1}"))),
                    "type": img.get("type") or guess_mime(img.get("path", "")),
                    "bytes": load_bytes(img["path"]) if os.path.exists(img["path"]) else b"",
                }
                r = send_chart(api_url, api_key, user_text or "Analyze these charts.", model, file_dict)
                if r.get("success"):
                    assembled_texts.append(f"**Image {idx+1} — {img.get('name','chart')}**{r.get('response','')}")
                    combined_ideas.extend(r.get("trade_ideas", []) or [])
                    if r.get("confidence_score") is not None:
                        confs.append(r.get("confidence_score"))
                else:
                    if r.get("status_code") == 422:
                        assembled_texts.append(f"**Image {idx+1}**: {friendly_greeting(user_text)}")
                    else:
                        assembled_texts.append(f"Image {idx+1} analysis failed: {r.get('error')}")

        final_text = "".join(t for t in assembled_texts if t)
        avg_conf = round(sum(confs) / len(confs), 2) if confs else None

        add_message(
            conv_id,
            "assistant",
            final_text or "I couldn't analyze the inputs.",
            data={
                "confidence_score": avg_conf,
                "trade_ideas": combined_ideas,
                "analysis_type": "general",
            },
        )

        # Done processing for this conversation
        st.session_state["pending_reply_for"] = None
        st.rerun()
# End of file