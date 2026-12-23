"""Advisory session and passive XMP history while the editor is open."""
import subprocess
import threading
import time

from sync_core import packet, sidecar, digest


class Session:
    def __init__(self, engine, notify):
        self.engine = engine
        self.notify = notify
        self.stop = threading.Event()
        self.thread = None
        self.warning = ""

    def claim(self):
        lease = self.engine.lease
        lease.check()
        lease.beat()
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)
        self.thread.start()
        time.sleep(3)
        self.check()

    def check(self):
        if self.warning:
            raise RuntimeError(self.warning)
        self.engine.lease.check()

    def _heartbeat(self):
        while not self.stop.wait(15):
            try:
                self.engine.lease.beat()
                self.engine.lease.check()
            except Exception as e:
                self.warning = f"Session warning: {e}"
                self.notify(self.warning)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()
            self.engine.lease.release()

    def observe(self, known):
        changes = 0
        for row in self.engine.rows:
            try:
                path = sidecar(self.engine.root / row.photo)
                if path is None:
                    if known.get(row.photo):
                        known[row.photo] = None
                        self.notify(f"Sidecar disappeared for {row.photo}. Check before saving.")
                    continue
                key = path.relative_to(self.engine.root).as_posix()
                data = packet(path)
                if known.get(row.photo) != (key, digest(data)):
                    known[row.photo] = (key, self.engine.store.remember(key, data))
                    changes += 1
            except Exception as e:
                self.notify(f"History warning: {e}")
        return changes

    def edit(self, exe, progress):
        self.check()
        self.engine.guard()
        known = {r.photo: (r.side, r.hash) for r in self.engine.rows if r.hash}
        proc = subprocess.Popen([str(exe), "--library", str(self.engine.library)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        progress("LightCraft is running • Watching sidecars")
        total = 0
        while proc.poll() is None:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            changed = self.observe(known)
            total += changed
            if changed:
                progress(f"LightCraft is running • {total} XMP changes archived")
        self.observe(known)
        if proc.returncode:
            raise RuntimeError("LightCraft exited abnormally. Check your library before continuing.")
        return total
