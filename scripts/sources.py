"""Read user-facing records only. No application database writes."""
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit


def database(path):
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)


def latest(root, prefix):
    matches = [p for p in root.glob(prefix + "_*.sqlite")
               if p.stem.split("_")[-1].isdigit()]
    if not matches:
        raise FileNotFoundError(f"Missing {prefix} database in {root}")
    return max(matches, key=lambda p: int(p.stem.split("_")[-1]))


def rows(db, sql, args=()):
    db.row_factory = sqlite3.Row
    for row in db.execute(sql, args):
        yield dict(row)


def path_of(value):
    if not value:
        return None
    if value.startswith("file:"):
        uri = urlsplit(value)
        if uri.netloc not in ("", "localhost"):
            return None
        value = unquote(uri.path)
        if os.name == "nt":
            value = value.lstrip("/")
    return Path(value.removeprefix("\\\\?\\")).absolute()


def root_for(app, override=None):
    if override:
        return Path(override).expanduser().absolute()
    if app == "codex":
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").absolute()
    return Path.home() / ".gemini" / "antigravity"


def codex_inventory(root):
    settings = root / ".codex-global-state.sqlite"
    marks, assignments, projects = set(), {}, []
    if settings.is_file():
        with closing(database(settings)) as db:
            query = ("SELECT key,value FROM settings WHERE scope='global' AND key IN "
                     "('projectless-thread-ids','thread-project-assignments','local-projects')")
            state = {key: json.loads(value) for key, value in db.execute(query)}
        marks.update(state.get("projectless-thread-ids", []))
        assignments = state.get("thread-project-assignments", {})
        for project in state.get("local-projects", {}).values():
            projects.extend(project.get("rootPaths", []))
    with closing(database(latest(root, "state"))) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='project_roots'").fetchone():
            projects.extend(row[0] for row in db.execute("SELECT path FROM project_roots"))
        roots = [path_of(p) for p in projects if p]
        for row in rows(db, "SELECT * FROM threads ORDER BY created_at DESC"):
            if row.get("source") not in ("cli", "vscode", "appServer", "desktop"):
                continue
            if row.get("attached_thread_parent_id") or row.get("agent_role"):
                continue
            sid = row["id"]
            cwd = path_of(row.get("cwd"))
            project = row.get("project_id") or assignments.get(sid)
            if cwd and any(cwd.is_relative_to(p) or p.is_relative_to(cwd) for p in roots if p):
                project = True
            if project:
                group = "project"
            elif sid in marks:
                group = "projectless"
            else:
                group = "review"
            yield dict(id=sid, title=(row.get("name") or row.get("title") or sid)[:120],
                       date=datetime.fromtimestamp(row["created_at"]).date().isoformat(),
                       group=group, archived=bool(row["archived"]), busy=None,
                       cwd=str(cwd) if cwd else "", version=row.get("updated_at_ms") or row.get("updated_at"))


def agy_inventory(root):
    dbfile = root / "conversation_summaries.db"
    seen = set()
    if dbfile.exists():
        with closing(database(dbfile)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
            archived = {}
            if "conversations_fts" in tables:
                archived = dict(db.execute(
                    "SELECT conversation_id,archived FROM conversations_fts WHERE chunk_index=-1"))
            for row in rows(db, "SELECT * FROM conversation_summaries ORDER BY last_modified_time DESC"):
                sid = row["conversation_id"]
                seen.add(sid)
                if row.get("parent_conversation_id") or row.get("nesting_depth", 0):
                    continue
                project = row.get("project_id")
                uris = json.loads(row.get("workspace_uris") or "[]")
                if project == "outside-of-project" and not uris:
                    group = "projectless"
                elif project and project != "outside-of-project":
                    group = "project"
                else:
                    group = "review"
                flag = archived.get(sid)
                yield dict(id=sid, title=(row.get("title") or sid)[:120],
                           date=str(row["last_modified_time"])[:10], group=group,
                           archived=None if flag is None else bool(int(flag)),
                           busy=bool(row.get("not_fully_idle")) or row.get("status") != "CASCADE_RUN_STATUS_IDLE",
                           cwd=" | ".join(uris), version=str(row["last_modified_time"]))
    for file in (root / "conversations").glob("*"):
        if file.suffix in (".db", ".pb") and file.stem not in seen:
            seen.add(file.stem)
            yield dict(id=file.stem, title=file.stem, date="", group="review",
                       archived=None, busy=None, cwd="", version=None)


def inventory(app, root):
    if not root.is_dir():
        raise FileNotFoundError(root)
    source = codex_inventory if app == "codex" else agy_inventory
    return list(source(root))


def codex_text(root, sid):
    with closing(database(latest(root, "thread_history"))) as db:
        sql = ("SELECT item_json FROM thread_items WHERE thread_id=? "
               "AND item_type IN ('userMessage','agentMessage') ORDER BY rollout_ordinal")
        for (raw,) in db.execute(sql, (sid,)):
            message = json.loads(raw)
            if message["type"] == "agentMessage":
                yield "Assistant", message.get("text", "")
            else:
                parts = []
                for item in message["content"]:
                    if item["type"] == "text":
                        parts.append(item["text"])
                    else:
                        parts.append("[Attachment] " + (item.get("path") or item.get("name") or item["type"]))
                yield "User", "\n\n".join(parts)


def agy_text(root, sid):
    """Reconstruct searchable text by step number. Offsets count UTF-8 bytes."""
    with closing(database(root / "conversation_summaries.db")) as db:
        sql = ("SELECT * FROM conversations_fts WHERE conversation_id=? "
               "AND chunk_index>=0 ORDER BY chunk_index")
        for chunk in rows(db, sql, (sid,)):
            ordered = []
            for role in ("user", "agent"):
                body = (chunk[role + "_body"] or "").encode("utf-8")
                offsets = json.loads(chunk[role + "_step_byte_offsets"] or "[]")
                if body.strip() and not offsets:
                    raise ValueError("Unmapped Antigravity text; use a native export")
                for i, (step, start) in enumerate(offsets):
                    end = offsets[i+1][1] if i+1 < len(offsets) else len(body)
                    if not 0 <= start <= end <= len(body):
                        raise ValueError("Invalid Antigravity text offsets")
                    text = body[start:end].decode("utf-8").strip("\n")
                    if text.strip():
                        ordered.append((step, role, text))
            for _, role, text in sorted(ordered, key=lambda item: item[0]):
                yield "User" if role == "user" else "Assistant", text


def select(app, root, sid, current, review=False):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", sid):
        raise ValueError("Invalid conversation ID")
    if not current or sid in {current, os.getenv("CODEX_THREAD_ID"), os.getenv("ANTIGRAVITY_CONVERSATION_ID")}:
        raise ValueError("Current conversation is protected")
    records = inventory(app, root)
    row = next((item for item in records if item["id"] == sid), None)
    if not row or row["busy"] or row["group"] == "project":
        raise ValueError("Unknown, running or project conversation")
    if row["group"] == "review" and not review:
        raise ValueError("Unclassified conversation requires individual review")
    return row
