"""Build immutable, individually verifiable conversation backups."""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from sources import agy_text, codex_text, database, latest, path_of, select


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe_root(path):
    path = path.absolute()
    if path.resolve(strict=True) != path or any(linked(p.lstat()) for p in (path, *path.parents)):
        raise ValueError("Linked or non-canonical workspace root")
    return path


def workspace(app, root, row, base):
    if row["group"] != "projectless":
        raise ValueError("Only confirmed projectless conversations can include files")
    if app == "antigravity":
        folder = root / "brain" / row["id"]
        if folder.parent != root / "brain":
            raise ValueError("Unexpected artifact path")
    else:
        base = safe_root(base)
        folder = path_of(row["cwd"])
        if not folder or not folder.is_relative_to(base):
            raise ValueError("External workspace")
        parts = folder.relative_to(base).parts
        if len(parts) != 2 or not re.fullmatch(r"\d{4}-\d\d-\d\d", parts[0]):
            raise ValueError("Expected an isolated date/name workspace")
        with closing(database(latest(root, "state"))) as db:
            owners = db.execute("SELECT source,cwd FROM threads WHERE id<>?", (row["id"],)).fetchall()
        for source, value in owners:
            location = path_of(value)
            if location:
                if location.is_relative_to(folder) or (source != "exec" and folder.is_relative_to(location)):
                    raise ValueError("Overlapping workspaces")
    if not folder.is_dir() or Path.cwd().resolve().is_relative_to(folder):
        raise ValueError("Workspace missing or in use as working directory")
    return safe_root(folder)


def extended(path):
    if os.name != "nt":
        return path
    value = str(path.absolute())
    if value.startswith("\\\\"):
        return "\\\\?\\UNC\\" + value[2:]
    return "\\\\?\\" + value


def snapshot(root):
    pending = [root]
    entries = {}
    while pending:
        parent = pending.pop()
        with os.scandir(extended(parent)) as scan:
            for entry in scan:
                path = parent / entry.name
                info = entry.stat(follow_symlinks=False)
                key = path.relative_to(root).as_posix()
                if linked(info):
                    target = os.readlink(extended(path))
                    entries[key] = ["link", target]
                elif stat.S_ISDIR(info.st_mode):
                    if os.path.ismount(extended(path)):
                        raise ValueError(f"Mount point inside workspace: {key}")
                    entries[key] = ["dir"]
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode):
                    entries[key] = ["file", info.st_size, info.st_mtime_ns]
                else:
                    raise ValueError(f"Unsupported filesystem entry: {key}")
    return entries


def pack(root, output, volume):
    before = snapshot(root)
    archive = output / "workspace.zip"
    links = {}
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=3, strict_timestamps=False) as z:
        z.write(root, root.name + "/")
        for rel, info in sorted(before.items()):
            if info[0] == "link":
                links[rel] = info[1]
            else:
                z.write(extended(root / rel), root.name + "/" + rel)
    if links:
        write_json(output / "links.json", links)
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None:
            raise ValueError("ZIP integrity check failed")
    if before != snapshot(root):
        raise ValueError("Workspace changed during backup")
    total = sum(info[1] for info in before.values() if info[0] == "file")
    result = dict(path=str(root), bytes=total, links=len(links), sha256=digest(archive))
    if archive.stat().st_size > volume:
        with archive.open("rb") as src:
            number = 0
            while chunk := src.read(volume):
                number += 1
                (output / f"workspace.zip.{number:06d}").write_bytes(chunk)
        result["parts"] = number
        archive.unlink()
    return result


def readable_text(app, root, sid):
    source = codex_text if app == "codex" else agy_text
    return "\n\n".join(f"## {role}\n\n{body}" for role, body in source(root, sid))


def create(args):
    row = select(args.app, args.root, args.id, args.current, args.review)
    folder = workspace(args.app, args.root, row, args.base) if args.files else None
    destination = args.out.resolve()
    if folder and destination.is_relative_to(folder):
        raise ValueError("Choose a staging area outside the workspace")
    if destination.exists() or destination.is_relative_to(args.root.resolve()):
        raise ValueError("Choose a new private staging folder outside application data")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        if args.transcript:
            text = args.transcript.read_text(encoding="utf-8-sig")
            method = "provided transcript"
        else:
            text = readable_text(args.app, args.root, args.id)
            method = "visible messages" if args.app == "codex" else "indexed text (may be partial)"
        if not text.strip() and not args.empty:
            raise ValueError("No readable messages; check the source or supply --transcript")
        if not text.strip():
            method = "empty record"
        header = f"# {row['title']}\n\n{args.app} / {args.id} / {row['date']}\n\n{method}\n\n"
        (stage / "chat.md").write_text(header + text + "\n", encoding="utf-8")
        manifest = dict(format=1, app=args.app, conversation=row, summary=args.summary, source=method)
        manifest["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if args.native:
            if args.app != "antigravity":
                raise ValueError("--native is for Antigravity only")
            native = args.root / "conversations" / (args.id + ".db")
            safe_root(native)
            with closing(database(native)) as src, closing(sqlite3.connect(stage / "conversation.db")) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("Native snapshot integrity check failed")
        if folder:
            manifest["workspace"] = pack(folder, stage, args.part_mib * 1024 * 1024)
        now = select(args.app, args.root, args.id, args.current, args.review)
        if row != now:
            raise ValueError("Conversation changed during backup")
        links = " · ".join(f"[{p.name}]({p.name})" for p in sorted(stage.iterdir()))
        info = f"# {row['title']}\n\n{args.summary}\n\n{args.app} / {args.id} / {row['date']}\n\n"
        original = str(folder) if folder else row["cwd"]
        (stage / "index.md").write_text(info + f"Original location: {original}\n\n" + links + "\n", encoding="utf-8")
        manifest["files"] = {p.name: dict(size=p.stat().st_size, sha256=digest(p)) for p in stage.iterdir()}
        write_json(stage / "manifest.json", manifest)
        verify(stage)
        stage.rename(destination)
    print(json.dumps(dict(bundle=str(destination), manifest_sha256=digest(destination / "manifest.json"))))


def verify(folder):
    folder = safe_root(folder)
    path = folder / "manifest.json"
    if linked(path.lstat()):
        raise ValueError("Linked manifest")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["format"] != 1 or not {"chat.md", "index.md"} <= data["files"].keys():
        raise ValueError("Incomplete bundle")
    names = set(data["files"]) | {"manifest.json"}
    if names != {p.name for p in folder.iterdir()}:
        raise ValueError("Unexpected or missing files")
    for name, spec in data["files"].items():
        file = folder / name
        if not re.fullmatch(r"chat\.md|index\.md|links\.json|conversation\.db|workspace\.zip(?:\.\d{6})?", name):
            raise ValueError("Unknown bundle file")
        if linked(file.lstat()) or not file.is_file() or file.stat().st_size != spec["size"] or digest(file) != spec["sha256"]:
            raise ValueError(f"File verification failed: {name}")
    if "workspace" in data:
        with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
            build_zip(folder, data, Path(tmp))
    return data


def build_zip(folder, data, temp):
    spec = data["workspace"]
    source = folder / "workspace.zip"
    if "parts" in spec:
        source = temp / "workspace.zip"
        with source.open("xb") as out:
            for n in range(1, spec["parts"] + 1):
                with (folder / f"workspace.zip.{n:06d}").open("rb") as part:
                    shutil.copyfileobj(part, out, 1024 * 1024)
    if digest(source) != spec["sha256"]:
        raise ValueError("Reassembled ZIP digest mismatch")
    return source


def restore(folder, destination):
    data = verify(folder)
    if "workspace" not in data:
        raise ValueError("This backup contains no workspace")
    if destination.exists() or destination.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Restore to a new location outside the bundle")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        target = Path(tmp) / "restored"
        target.mkdir()
        with zipfile.ZipFile(build_zip(folder, data, Path(tmp))) as z:
            for member in z.infolist():
                components = member.filename.rstrip("/").split("/")
                if any(x in ("", ".", "..") or "\\" in x or ":" in x for x in components):
                    raise ValueError("Unsafe ZIP member")
                path = target.joinpath(*components)
                if member.is_dir():
                    os.makedirs(extended(path), exist_ok=True)
                else:
                    os.makedirs(extended(path.parent), exist_ok=True)
                    with z.open(member) as src, open(extended(path), "xb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
        target.rename(destination)
    print(json.dumps(dict(restored=str(destination), review_links=data["workspace"]["links"])))


def check_workspace(folder, root, base, current):
    """Re-read ownership and compare every source byte before any separate cleanup."""
    data = verify(folder)
    spec = data["workspace"]
    original = data["conversation"]
    app = data["app"]
    row = select(app, root, original["id"], current)
    if row["archived"] is not True:
        raise ValueError("Native archive status is unconfirmed")
    if data["source"] == "provided transcript":
        raise ValueError("Compare the provided transcript with native history before manual cleanup")
    text = readable_text(app, root, row["id"])
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != data["text_sha256"]:
        raise ValueError("Conversation changed after export")
    source = workspace(app, root, row, base)
    if str(source) != spec["path"] or row["cwd"] != original["cwd"]:
        raise ValueError("Source path changed")
    before = snapshot(source)
    expected_links = {k: v[1] for k, v in before.items() if v[0] == "link"}
    saved_links = json.loads((folder / "links.json").read_text(encoding="utf-8")) if spec["links"] else {}
    if expected_links != saved_links:
        raise ValueError("Link set changed")
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        with zipfile.ZipFile(build_zip(folder, data, Path(tmp))) as z:
            expected = {source.name + "/"}
            for key, info in before.items():
                if info[0] == "link":
                    continue
                name = source.name + "/" + key
                if info[0] == "dir":
                    expected.add(name + "/")
                    continue
                expected.add(name)
                with z.open(name) as saved, open(extended(source / key), "rb") as local:
                    if hashlib.file_digest(saved, "sha256").digest() != hashlib.file_digest(local, "sha256").digest():
                        raise ValueError(f"Changed file: {key}")
            if set(z.namelist()) != expected or snapshot(source) != before:
                raise ValueError("Source tree changed")
    print(json.dumps(dict(same_files=True, path=str(source), archived_hint=row["archived"],
                          links=len(expected_links), original_bytes=spec["bytes"])))
