"""Offline inventory, packaging, rclone transport and restore. Python 3.11+."""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from bundles import check_workspace, create, digest, restore, verify
from sources import inventory, root_for


def service(method, body):
    """Use the local API injected into Antigravity's agent shell."""
    address = urlsplit("http://" + os.environ["ANTIGRAVITY_LS_ADDRESS"])
    if address.hostname not in {"127.0.0.1", "localhost", "::1"} or not address.port:
        raise ValueError("Expected a loopback Antigravity service")
    conn = http.client.HTTPConnection(address.hostname, address.port, timeout=20)
    try:
        headers = {"Content-Type": "application/json", "Connect-Protocol-Version": "1",
                   "x-antigravity-csrf-token": os.environ["ANTIGRAVITY_CSRF_TOKEN"]}
        conn.request("POST", "/product.v1.ConversationService/" + method, json.dumps(body), headers)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"{method} returned HTTP {response.status}")
        return json.loads(response.read())
    finally:
        conn.close()


def agy_archive(sid, current, undo=False):
    if not current or sid in (current, os.environ.get("ANTIGRAVITY_CONVERSATION_ID")):
        raise ValueError("Current conversation is protected")
    request = {"conversationId": sid}
    before = service("GetConversation", request)
    meta = before["metadata"]
    if before["id"] != sid or meta.get("projectId") != "outside-of-project" or meta.get("parentConversationId"):
        raise ValueError("Expected a top-level, non-project conversation")
    if before["state"].get("runState") != "RUN_STATE_IDLE":
        raise ValueError("Conversation is not idle")
    if bool(before.get("annotations", {}).get("archived")) != (not undo):
        service("UpdateConversation", {**request, "annotations": {"archived": not undo}})
    after = service("GetConversation", request)
    if after["id"] != sid or bool(after.get("annotations", {}).get("archived")) != (not undo):
        raise RuntimeError("Archive state could not be confirmed")
    print(json.dumps({"id": sid, "archived": not undo}))


def transfer(folder, remote, upload):
    """Copy only the verified bundle into a deterministic private destination."""
    data = verify(folder)
    if not re.fullmatch(r"\w[\w-]+:(?:[a-zA-Z]:/)?[^:\r\n]+", remote) or ".." in remote.replace("\\", "/").split("/"):
        raise ValueError("Use a configured rclone destination such as drive:Private/Chats")
    sid = data["conversation"]["id"]
    app = data["app"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", sid) or app not in ("codex", "antigravity"):
        raise ValueError("Invalid archive identity")
    fingerprint = digest(folder / "manifest.json")
    destination = f"{remote.rstrip('/')}/{app}/{sid}/{fingerprint}"
    if upload:
        subprocess.run(["rclone", "copy", str(folder.resolve()), destination, "--immutable",
                        "--checksum", "--retries", "3"], check=True)
    subprocess.run(["rclone", "check", str(folder.resolve()), destination, "--download"], check=True)
    if verify(folder) != data or digest(folder / "manifest.json") != fingerprint:
        raise ValueError("Local snapshot changed during transfer")
    print(json.dumps(dict(verified=True, destination=destination, manifest_sha256=fingerprint)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "export"):
        cmd = commands.add_parser(name)
        cmd.add_argument("app", choices=["codex", "antigravity"])
        cmd.add_argument("--root", type=Path, help="Application data root")
        cmd.add_argument("--current", help="ID to protect", required=name == "export")
        if name == "export":
            cmd.add_argument("--id", required=True)
            cmd.add_argument("--out", type=Path, required=True)
            cmd.add_argument("--summary", required=True)
            cmd.add_argument("--review", action="store_true", help="Individually approved unclassified record")
            cmd.add_argument("--transcript", type=Path, help="User-approved UTF-8 transcript for this ID")
            cmd.add_argument("--empty", action="store_true", help="Allow a confirmed empty session")
            cmd.add_argument("--native", action="store_true", help="Include private Antigravity DB snapshot")
            cmd.add_argument("--files", action="store_true", help="Include eligible directory")
            cmd.add_argument("--base", type=Path, default=Path.home() / "Documents" / "Codex")
            cmd.add_argument("--part-mib", type=int, default=96, metavar="1..512")
    for name in ("verify", "restore", "upload", "check-remote", "check-workspace"):
        cmd = commands.add_parser(name)
        cmd.add_argument("folder", type=Path)
        if name == "restore":
            cmd.add_argument("--to", required=True, type=Path)
        if name in ("upload", "check-remote"):
            cmd.add_argument("--remote", required=True)
        if name == "check-workspace":
            cmd.add_argument("--current", required=True)
            cmd.add_argument("--root", type=Path)
            cmd.add_argument("--base", type=Path, default=Path.home() / "Documents" / "Codex")
    cmd = commands.add_parser("agy-archive")
    cmd.add_argument("--id", required=True)
    cmd.add_argument("--current", default=os.getenv("ANTIGRAVITY_CONVERSATION_ID"))
    cmd.add_argument("--undo", action="store_true")
    args = parser.parse_args()
    if args.command in ("list", "export"):
        args.root = root_for(args.app, args.root)
    if args.command == "list":
        current = args.current or os.environ.get(
            "CODEX_THREAD_ID" if args.app == "codex" else "ANTIGRAVITY_CONVERSATION_ID")
        for row in inventory(args.app, args.root):
            print(json.dumps({**row, "current": row["id"] == current}))
    elif args.command == "export":
        if not 1 <= args.part_mib <= 512:
            parser.error("--part-mib must be between 1 and 512")
        create(args)
    elif args.command == "verify":
        data = verify(args.folder)
        print(json.dumps(dict(verified=True, id=data["conversation"]["id"],
                              manifest_sha256=digest(args.folder / "manifest.json"))))
    elif args.command == "restore":
        restore(args.folder, args.to)
    elif args.command == "check-workspace":
        data = verify(args.folder)
        check_workspace(args.folder, root_for(data["app"], args.root), args.base, args.current)
    elif args.command == "agy-archive":
        agy_archive(args.id, args.current, args.undo)
    else:
        transfer(args.folder, args.remote, args.command == "upload")


if __name__ == "__main__":
    main()
