# ui_chat_app.py
# A polished ChatGPT‑style Streamlit UI that talks to your FastAPI trading backend
# Features
# - Clean chat interface using st.chat_message / st.chat_input
# - Persistent conversations in SQLite (sidebar list, rename, delete, export/import)
# - Health check + API key support
# - Optional chart upload -> /trading/chart-upload, otherwise /trading/text-analysis
# - Renders confidence & trade ideas nicely
# - Defensive error handling and timeouts

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import requests
import streamlit as st

DB_PATH = os.environ.get("CHAT_DB_PATH", "chats.db")
APP_TITLE = "HONEST EGY TRADING"
DEFAULT_API_URL = os.environ.get("API_URL", "http://localhost:8000")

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
    now = datetime.utcnow().isoformat()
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
            (title, datetime.utcnow().isoformat(), conv_id),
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
                datetime.utcnow().isoformat(),
            ),
        )
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (datetime.utcnow().isoformat(), conv_id),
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
    r = requests.post(
        f"{api_url}/trading/text-analysis", json=payload, headers=headers, timeout=90
    )
    if r.status_code == 200:
        return r.json()
    return {
        "success": False,
        "error": f"HTTP {r.status_code}",
        "response": r.text[:500],
    }


def send_chart(api_url: str, api_key: str | None, prompt: str, model: str, file) -> Dict:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    files = {"image": (file.name, file.getvalue(), file.type)}
    data = {"prompt": prompt, "max_tokens": 1500, "model": model, "store": True}
    r = requests.post(
        f"{api_url}/trading/chart-upload", files=files, data=data, headers=headers, timeout=120
    )
    if r.status_code == 200:
        return r.json()
    return {
        "success": False,
        "error": f"HTTP {r.status_code}",
        "response": r.text[:500],
    }


# -----------------------------
# Streamlit page setup
# -----------------------------

st.set_page_config(page_title=APP_TITLE, page_icon="💹", layout="wide")

with st.sidebar:
    st.markdown(f"## {APP_TITLE}")
    # Settings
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
        st.experimental_rerun()

    # List existing conversations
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
                st.experimental_rerun()
        with cols[1]:
            if st.button("✏️", key=f"rename-{conv['id']}"):
                new_title = st.text_input(
                    "Rename chat", value=conv["title"], key=f"rename-input-{conv['id']}"
                )
                if new_title and st.button("Save", key=f"save-rename-{conv['id']}"):
                    rename_conversation(conv["id"], new_title.strip())
                    st.experimental_rerun()
        with cols[2]:
            if st.button("🗑️", key=f"del-{conv['id']}"):
                delete_conversation(conv["id"])
                if conv["id"] == st.session_state.get("conv_id"):
                    st.session_state["conv_id"] = None
                st.experimental_rerun()

    # Export / Import
    st.divider()
    if st.button("📦 Export all", use_container_width=True):
        # Build portable JSON dump
        dump = {"conversations": [], "exported_at": datetime.utcnow().isoformat()}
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
                # create if not exists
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
                                conv.get("created_at", datetime.utcnow().isoformat()),
                                conv.get("updated_at", datetime.utcnow().isoformat()),
                            ),
                        )
                    # messages
                    for m in conv.get("messages", []):
                        conn.execute(
                            "INSERT INTO messages(conv_id, role, content, data, ts) VALUES (?,?,?,?,?)",
                            (
                                conv["id"],
                                m.get("role", "user"),
                                m.get("content", ""),
                                json.dumps(m.get("data", {}), ensure_ascii=False),
                                m.get("ts", datetime.utcnow().isoformat()),
                            ),
                        )
            st.success("Imported ✔️")
            st.experimental_rerun()
        except Exception as e:
            st.error(f"Import failed: {e}")

# -----------------------------
# Main area
# -----------------------------

st.title(APP_TITLE)

# Ensure we have a conversation selected
if not st.session_state.get("conv_id"):
    st.session_state["conv_id"] = create_conversation()

conv_id = st.session_state["conv_id"]
for row in load_messages(conv_id):
    role = row["role"]
    data = json.loads(row["data"]) if row["data"] else {}
    with st.chat_message("assistant" if role == "assistant" else "user"):
        st.markdown(row["content"])
        # extra rendering for assistant
        if role == "assistant":
            conf = data.get("confidence_score")
            ideas = data.get("trade_ideas") or []
            if conf is not None:
                st.metric("Confidence", f"{conf}%")
            if ideas:
                st.write("**Trade ideas**")
                st.dataframe(ideas, use_container_width=True)

# Compose input row: optional chart upload + chat_input
up_col, _ = st.columns([1, 2])
with up_col:
    chart_file = st.file_uploader("Attach chart (optional)", type=["png", "jpg", "jpeg", "gif", "bmp"], label_visibility="collapsed")

prompt = st.chat_input("Type a message…")

if prompt:
    # append user msg immediately
    add_message(conv_id, "user", prompt)
    st.experimental_rerun()

# Send after rerun (so we can show user msg instantly)
if len(load_messages(conv_id)) and load_messages(conv_id)[-1]["role"] == "user":
    last_user = load_messages(conv_id)[-1]["content"]
    api_url = st.session_state.get("api_url", DEFAULT_API_URL)
    api_key = st.session_state.get("api_key", "") or None
    model = st.session_state.get("model", "gpt-4o-mini")

    with st.spinner("Thinking…"):
        try:
            if chart_file is not None:
                result = send_chart(api_url, api_key, last_user, model, chart_file)
            else:
                result = send_text(api_url, api_key, last_user, model)
        except Exception as e:
            result = {"success": False, "response": "Network error", "error": str(e)}

    if result.get("success"):
        add_message(
            conv_id,
            "assistant",
            result.get("response", ""),
            data={
                "confidence_score": result.get("confidence_score"),
                "trade_ideas": result.get("trade_ideas", []),
                "analysis_type": result.get("analysis_type", "general"),
            },
        )
    else:
        add_message(
            conv_id,
            "error",
            result.get("response", "Unknown error"),
            data={"error": result.get("error")},
        )

    st.experimental_rerun()
