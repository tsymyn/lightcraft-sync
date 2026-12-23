"""Local-only catalog reconciliation. No code path writes an XMP in place."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from contextlib import closing, contextmanager

MAX_XMP = 32 * 1024 * 1024
CATALOG = ("catalog.snap", "catalog.log", "prefs.json", "view.json", "presets.json")
MARKERS = ".lightcraft-sync"
STALE = 120


def digest(data):
    return hashlib.sha256(data).hexdigest()


def signature(photo):
    # Compare catalog values, not volatile edit times or history bookkeeping.
    values = {k: v for k, v in photo.items() if k not in {"history", "edited", "albums", "versions"}}
    return digest(json.dumps(values, sort_keys=True, separators=(",", ":")).encode())


def linked(p):
    return p.is_symlink() or p.is_junction()


def packet(p):
    if linked(p) or not p.is_file() or p.stat().st_size > MAX_XMP:
        raise ValueError(f"Unavailable, linked or oversized XMP: {p.name}")
    with p.open("rb") as f:
        data = f.read(MAX_XMP + 1)
    if not data or len(data) > MAX_XMP:
        raise ValueError(f"Empty or oversized XMP: {p.name}")
    return data


class History:
    def __init__(self, home, library, root):
        self.home = home / digest(json.dumps([str(library), str(root)]).encode())
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS baseline(photo TEXT PRIMARY KEY, side TEXT, hash TEXT, state TEXT);
            CREATE TABLE IF NOT EXISTS blobs(hash TEXT PRIMARY KEY, data BLOB);
            CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, path TEXT, hash TEXT, stamp REAL);
            CREATE INDEX IF NOT EXISTS versions ON history(path, id);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.home / "versions.db", timeout=15)) as db:
            with db:
                yield db

    def remember(self, key, data):
        h = digest(data)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT hash FROM history WHERE path=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
            if last != (h,):
                db.execute("INSERT OR IGNORE INTO blobs VALUES (?,?)", (h, data))
                db.execute("INSERT INTO history(path,hash,stamp) VALUES (?,?,?)", (key, h, time.time()))
        return h

    def versions(self):
        with self.db() as db:
            return db.execute("SELECT path,stamp,hash FROM history ORDER BY id DESC").fetchall()

    def export(self, h, dest):
        with self.db() as db:
            data = db.execute("SELECT data FROM blobs WHERE hash=?", (h,)).fetchone()[0]
        if digest(data) != h:
            raise ValueError("History integrity check failed.")
        with dest.open("xb") as f:
            f.write(data)

    def baseline(self, photo):
        with self.db() as db:
            return db.execute("SELECT side,hash,state FROM baseline WHERE photo=?", (photo,)).fetchone()

    def accept(self, row):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO baseline VALUES (?,?,?,?)",
                       (row.photo, row.side, row.hash, row.after))


class Lease:
    """One marker per launcher. Never delete another machine's marker."""
    def __init__(self, root, device):
        self.folder = root / MARKERS
        self.device = device
        self.path = self.folder / (uuid.uuid4().hex + ".json")

    def check(self):
        if linked(self.folder):
            raise ValueError("Session directory cannot be a link.")
        warnings = []
        if self.folder.exists():
            for p in self.folder.iterdir():
                if p == self.path or p.suffix.lower() != ".json":
                    continue
                try:
                    if linked(p) or p.stat().st_size > 2048:
                        raise ValueError()
                    d = json.loads(p.read_bytes())
                    age = time.time() - int(d["time"])
                    if age < STALE:
                        warnings.append(f"{str(d['device'])[:48]} ({max(0,int(age))}s ago)")
                except (OSError, ValueError, KeyError, TypeError, OverflowError):
                    warnings.append("unreadable session marker")
        if warnings:
            raise RuntimeError("Other session or uncertain lock: " + ", ".join(warnings)
                               + ". Close the other session and wait for sync.")

    def beat(self):
        if linked(self.folder):
            raise ValueError("Linked session folder.")
        self.folder.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as f:
            f.write(json.dumps({"device": self.device, "time": int(time.time())}).encode())
        os.replace(f.name, self.path)

    def release(self):
        if not linked(self.folder):
            self.path.unlink(missing_ok=True)


def cli_run(cli, library, calls):
    script = "".join(json.dumps({"command": cmd, "params": arg}) + "\n" for cmd, arg in calls)
    proc = subprocess.run([str(cli), "run", "--library", str(library), "--script", "-"],
                          input=script, capture_output=True, encoding="utf-8", timeout=180,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    if proc.returncode or len(replies) != len(calls) or any(
        not r.get("ok") or r.get("command") != cmd for r, (cmd, _) in zip(replies, calls)
    ):
        raise RuntimeError((proc.stderr or proc.stdout or "LightCraft CLI failed")[-500:])
    return [r["result"] for r in replies]


def fingerprint(library):
    result = {}
    for name in CATALOG:
        p = library / name
        if linked(p):
            raise ValueError("Linked catalog files are unsupported.")
        if p.exists():
            with p.open("rb") as f:
                result[name] = hashlib.file_digest(f, "sha256").hexdigest()
    if "catalog.snap" not in result:
        raise ValueError("Select an existing LightCraft library with catalog.snap.")
    return result


def sidecar(path):
    candidates = {p for ext in (".xmp", ".XMP") for p in
                  (path.with_suffix(ext), Path(str(path) + ext)) if p.exists()}
    # macOS can resolve both cases to the same file.
    if not candidates:
        return None
    p = sorted(candidates)[0]
    if any(not q.samefile(p) for q in candidates):
        raise ValueError("Multiple possible sidecars")
    if p.stem.casefold() == path.stem.casefold():
        siblings = [q for q in path.parent.iterdir() if q.stem.casefold() == path.stem.casefold()
                    and q.suffix.lower() != ".xmp" and q.is_file()]
        if len(siblings) != 1:
            raise ValueError("Ambiguous shared stem")
    return next(q for q in path.parent.iterdir() if q.name.casefold()==p.name.casefold() and q.samefile(p))


@dataclass
class Row:
    photo: str
    status: str
    id: int = 0
    side: str = ""
    hash: str = ""
    before: str = ""
    after: str = ""
    detail: str = ""


def decide(base, row):
    if row.before == row.after:
        return "Matched"
    if not base:
        return "Review"
    side, h, state = base
    if side != row.side:
        return "Conflict"
    if h == row.hash:
        return "Local edits" if state != row.before else "Review"
    return "Incoming" if state == row.before else "Conflict"


def describe(photo):
    exposure = photo.get("develop", {}).get("light", {}).get("exposure", "?")
    return f"{photo.get('rating', '?')} stars, EV {exposure}"


def differences(old, new):
    fields = []
    def walk(a,b,path):
        if a == b or len(fields) >= 30:
            return
        if isinstance(a,dict) and isinstance(b,dict):
            for k in sorted(a.keys() | b.keys()):
                if not path and k in {"history", "edited", "versions", "albums"}:
                    continue
                walk(a.get(k), b.get(k), f"{path}.{k}" if path else k)
        else:
            fields.append(path)
    walk(old,new,"")
    return ", ".join(fields) or "metadata"


class Sync:
    def __init__(self, cli, library, root, home, device="Computer"):
        self.cli = Path(cli).resolve(strict=True)
        self.library = Path(library).resolve(strict=True)
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir() or self.root.parent == self.root:
            raise ValueError("Choose a photo folder, not a drive.")
        if self.library.is_relative_to(self.root) or self.root.is_relative_to(self.library):
            raise ValueError("Keep the local catalog separate from the shared photo folder.")
        if not (self.library / "catalog.snap").is_file():
            raise ValueError("Choose an existing LightCraft library folder.")
        self.store = History(Path(home), self.library, self.root)
        self.lease = Lease(self.root, device)
        self.rows = []
        self.token = None

    def call(self, lib, *calls):
        return cli_run(self.cli, lib, calls)

    def inspect(self, lib, ids):
        return self.call(lib, *(("photo.inspect", {"id": i}) for i in ids))

    def guard(self):
        self.lease.check()
        if (self.library / "catalog.lock.owner").exists():
            raise RuntimeError("Close LightCraft before reconciling its catalog.")
        if fingerprint(self.library) != self.token:
            raise RuntimeError("Catalog changed. Scan again.")

    def read(self, lib, rows):
        ids = [r.id for r in rows]
        if not ids:
            return
        report, info = self.call(lib, ("photo.readMetadataFromFile", {"ids": ids}), ("library.info", {}))
        expected = {r.id: (self.root / r.side).resolve() for r in rows}
        actual = {x["id"]: Path(x["from"]).resolve() for x in report["read"]}
        if (actual != expected or report["failed"] or report.get("warnings")
                or info["unsavedOps"] or info["unsavedError"]):
            raise RuntimeError("Incomplete or ambiguous reread. Check the catalog and rescan.")

    def verify_files(self, rows):
        for row in rows:
            p = sidecar(self.root / row.photo)
            if not p or p != self.root / row.side or digest(packet(p)) != row.hash:
                raise RuntimeError("Sidecar changed during review. Wait for cloud sync and rescan.")

    def verify_launch(self):
        self.guard()
        self.verify_files([r for r in self.rows if r.hash])
        for r in self.rows:
            if r.status in {"No XMP", "Missing"} and sidecar(self.root / r.photo):
                raise RuntimeError("A new sidecar arrived. Scan again.")

    def scan(self, progress=lambda _: None):
        self.rows = []
        self.token = fingerprint(self.library)
        self.guard()
        with tempfile.TemporaryDirectory(dir=self.store.home) as tmp:
            shadow = Path(tmp)
            for name in self.token:
                shutil.copyfile(self.library / name, shadow / name)
            profiles = self.library / "Profiles"
            if profiles.is_dir():
                shutil.copytree(profiles, shadow / "Profiles", symlinks=True)
            self.guard()
            info, prefs, *_, state = self.call(shadow, ("library.info", {}), ("library.xmpPreferences", {}),
                ("library.source", {"kind": "all"}), ("library.clearFilter", {}),
                ("library.filter", {"virtualCopy": False}), ("library.selectAll", {}), ("library.state", {}))
            if info["load"].get("damaged") or info["load"].get("tornBytes") or info["settingsWarnings"]:
                raise RuntimeError("Catalog recovery or settings warnings. Inspect in LightCraft first.")
            self.auto_write = prefs["autoWrite"]
            ids = state["selection"]["ids"]
            pending = []
            originals = {}
            for start in range(0, len(ids), 40):
                progress(f"Inspecting catalog {start+1} / {len(ids)}")
                for photo in self.inspect(shadow, ids[start:start+40]):
                    src = photo.get("source", {})
                    if src.get("type") != "file" or photo.get("deleted"):
                        continue
                    path = Path(src["path"])
                    if not path.is_relative_to(self.root):
                        continue
                    key = path.relative_to(self.root).as_posix()
                    r = Row(key, "Blocked", photo["id"], before=signature(photo), detail=describe(photo))
                    self.rows.append(r)
                    try:
                        if not path.is_file() or path.resolve() != path:
                            raise ValueError("Missing or linked original")
                        side = sidecar(path)
                        if not side:
                            r.status = "Missing" if self.store.baseline(key) else "No XMP"
                            continue
                        r.side = side.relative_to(self.root).as_posix()
                        r.hash = self.store.remember(r.side, packet(side))
                        base = self.store.baseline(key)
                        if base == (r.side, r.hash, r.before):
                            r.status, r.after = "Matched", r.before
                        else:
                            originals[r.id] = photo
                            pending.append(r)
                    except (ValueError, OSError) as e:
                        r.detail = str(e)
            if not self.rows:
                raise RuntimeError("No catalog originals found under this folder. Import them in LightCraft first.")
            if len({r.photo for r in self.rows}) != len(self.rows):
                raise RuntimeError("Duplicate catalog paths. Review virtual copies.")
            for start in range(0, len(pending), 40):
                group = pending[start:start+40]
                progress(f"Previewing XMP {start+1} / {len(pending)} in a catalog copy")
                self.verify_files(group)
                try:
                    self.read(shadow, group)
                except RuntimeError as e:
                    for r in group:
                        r.detail = str(e)
                    continue
                for r, preview in zip(group, self.inspect(shadow, [r.id for r in group])):
                    r.after = signature(preview)
                    r.status = decide(self.store.baseline(r.photo), r)
                    if r.status != "Matched":
                        r.detail += " → " + describe(preview) + " · " + differences(originals.pop(r.id), preview)
            self.guard()
            matches = [r for r in self.rows if r.status == "Matched"]
            self.verify_files(matches)
            for r in matches:
                self.store.accept(r)
        return self.rows

    def apply(self, rows, reviewed=False):
        allowed = {"Incoming", "Review", "Conflict", "Local edits"} if reviewed else {"Incoming"}
        if not rows or any(r not in self.rows or r.status not in allowed for r in rows):
            raise ValueError("Only verified changes from this scan can be applied.")
        self.guard()
        self.verify_files(rows)
        checkpoint = self.store.home / "checkpoints" / (time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
        checkpoint.mkdir(parents=True)
        for name in self.token:
            shutil.copyfile(self.library / name, checkpoint / name)
        if fingerprint(checkpoint) != self.token:
            raise RuntimeError("Unstable catalog backup. Scan again.")
        self.guard()
        self.verify_files(rows)
        self.token = None
        self.read(self.library, rows)
        self.verify_files(rows)
        for start in range(0, len(rows), 40):
            group = rows[start:start+40]
            result = self.inspect(self.library, [r.id for r in group])
            if any(signature(p) != r.after for p, r in zip(result, group)):
                raise RuntimeError("Catalog verification failed. Review the local checkpoint before continuing.")
        for r in rows:
            self.store.accept(r)
            r.status = "Matched"
