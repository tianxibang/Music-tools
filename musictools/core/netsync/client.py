"""Python client for the sync protocol (used by the tests now, and by PC-to-PC sync later).

The server's certificate is self-signed, so instead of a CA we pin its SHA-256 fingerprint:
learned from the QR code, or checked through the pairing proof when the code was typed by hand.
"""

import hashlib
import hmac
import http.client
import json
import os
import secrets
import ssl
from urllib.parse import quote, urlencode

from .security import cert_fingerprint, client_proof, server_proof



class _Checked:
    """A file being sent that calls check() before every block, so a cancelled job stops mid-upload."""

    def __init__(self, f, check):
        self.f, self.check = f, check

    def read(self, n=-1):
        if self.check:
            self.check()
        return self.f.read(n)

class SyncError(Exception):
    """status: the HTTP status (0 when the problem is on this side). data: the server's answer, e.g. "current",
    the file's checksum on the main PC when a change was refused because it changed there (409)."""

    def __init__(self, status, message, data=None):
        super().__init__(message)
        self.status = status
        self.data = data or {}

    @property
    def stale(self):
        return self.status == 409 and "current" in self.data


class Client:
    def __init__(self, host, port, device_id, name="Device", kind="pc", fingerprint=None, token=None):
        self.host, self.port = host, port
        self.device_id, self.name, self.kind = device_id, name, kind
        self.fingerprint = fingerprint.lower() if fingerprint else None
        self.token = token

    def _connect(self, timeout=60):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # verified below by fingerprint instead
        conn = http.client.HTTPSConnection(self.host, self.port, context=ctx, timeout=timeout)
        conn.connect()
        seen = cert_fingerprint(conn.sock.getpeercert(binary_form=True))
        if self.fingerprint and not hmac.compare_digest(seen, self.fingerprint):
            conn.close()
            raise SyncError(0, "The PC's certificate changed. Someone may be intercepting, or the PC was "
                               "reinstalled: pair again if you trust it.")
        return conn, seen

    def request(self, method, path, body=None, headers=None, raw=False):
        conn, _ = self._connect()
        try:
            h = dict(headers or {})
            if self.token:
                h["Authorization"] = f"Bearer {self.token}"
            h["X-Device-Id"] = self.device_id
            if isinstance(body, dict):
                body = json.dumps(body).encode()
                h["Content-Type"] = "application/json"
            conn.request(method, "/api/v1/" + path, body=body, headers=h)
            resp = conn.getresponse()
            data = resp.read()
            if resp.status >= 400:
                try:
                    body = json.loads(data)
                    msg = body["error"]
                except (ValueError, KeyError, TypeError):
                    body, msg = {}, f"HTTP {resp.status}"
                raise SyncError(resp.status, msg, body if isinstance(body, dict) else {})
            return data if raw else json.loads(data or b"{}")
        finally:
            conn.close()

    def info(self):
        return self.request("GET", "info")

    def pair(self, code):
        """Pair with a code from the PC. Returns the server info; sets token and fingerprint."""
        conn, seen = self._connect()
        conn.close()
        nonce = secrets.token_hex(16)
        res = self.request("POST", "pair", {"device_id": self.device_id, "name": self.name, "kind": self.kind,
                                            "nonce": nonce, "proof": client_proof(code, seen, nonce, self.device_id)})
        if not hmac.compare_digest(res.get("proof", ""), server_proof(code, seen, nonce, self.device_id)):
            raise SyncError(0, "The PC couldn't prove it knows the code; not pairing.")
        self.token, self.fingerprint = res["token"], seen
        return res

    def manifest(self, root="opus"):
        return self.request("GET", f"manifest?{urlencode({'root': root})}")["files"]

    def download(self, rel, dest, size=None, mtime=None, root="opus", progress=None, sha256=None, check=None):
        """Stream a file to dest via a temp file; checks the size and the checksum (the one the PC sends with
        the file, or sha256 from the manifest) and sets the PC's modification time. Returns the SHA-256.
        check() is called after every megabyte: it raises to stop (the partial file is removed)."""
        conn, _ = self._connect(timeout=120)
        tmp = dest.with_name(f".{dest.name}.part")
        try:
            h = {"X-Device-Id": self.device_id}
            if self.token:
                h["Authorization"] = f"Bearer {self.token}"
            conn.request("GET", f"/api/v1/files/{quote(rel)}?{urlencode({'root': root})}", headers=h)
            resp = conn.getresponse()
            if resp.status >= 400:
                try:
                    msg = json.loads(resp.read())["error"]
                except (ValueError, KeyError, TypeError):
                    msg = f"HTTP {resp.status}"
                raise SyncError(resp.status, msg)
            dest.parent.mkdir(parents=True, exist_ok=True)
            expected = (resp.getheader("X-Content-SHA256") or sha256 or "").lower()
            got = 0
            h = hashlib.sha256()
            with open(tmp, "wb") as f:
                while chunk := resp.read(1 << 20):
                    f.write(chunk)
                    h.update(chunk)
                    got += len(chunk)
                    if progress:
                        progress(got)
                    if check:
                        check()
            if size is not None and got != size:
                raise SyncError(0, f"Download of {rel} was incomplete")
            if expected and h.hexdigest() != expected:
                raise SyncError(0, f"Download of {rel} arrived damaged (checksum mismatch); it's tried again "
                                   f"next sync")
            if mtime is not None:
                os.utime(tmp, (mtime, mtime))
            os.replace(tmp, dest)
            return h.hexdigest()
        finally:
            conn.close()
            if tmp.exists():
                tmp.unlink()

    def upload(self, path, check=None):
        """Send a music file to the PC's inbox, streamed from disk (check() as for download)."""
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        q = urlencode({"name": path.name, "sha256": h.hexdigest()})
        with open(path, "rb") as f:
            return self.request("PUT", f"inbox?{q}", body=_Checked(f, check), headers={
                "Content-Type": "application/octet-stream", "Content-Length": str(path.stat().st_size)})

    def edit_tags(self, rel, changes, root="library", force=False):
        """changes: {field: (old, new)}. Returns {"applied": [...], "conflicts": {field: value on the PC}}."""
        return self.request("POST", "library/tags", {
            "path": rel, "root": root, "force": force,
            "changes": {k: {"old": old, "new": new} for k, (old, new) in changes.items()}})

    def check_requested(self, details=False):
        """Whether the main PC asked for every file to be checked (False from PCs that can't ask). details:
        the whole answer instead, {"full": bool, "restore": [{root, path, sha256}]}."""
        try:
            res = self.request("GET", "check")
        except SyncError as e:
            if e.status != 404:
                raise
            res = {}
        return res if details else bool(res.get("full"))

    def head(self, rel, root="opus"):
        """The tag part of a file (see audiofile) and the whole file's SHA-256."""
        conn, _ = self._connect()
        try:
            h = {"X-Device-Id": self.device_id}
            if self.token:
                h["Authorization"] = f"Bearer {self.token}"
            conn.request("GET", f"/api/v1/head/{quote(rel)}?{urlencode({'root': root})}", headers=h)
            resp = conn.getresponse()
            data = resp.read()
            if resp.status >= 400:
                raise SyncError(resp.status, f"HTTP {resp.status}")
            return data, (resp.getheader("X-Content-SHA256") or "").lower()
        finally:
            conn.close()

    def restore(self, root, rel, path):
        """Send a good copy of a file that got damaged on the main PC."""
        q = urlencode({"root": root, "path": rel})
        with open(path, "rb") as f:
            return self.request("PUT", f"restore?{q}", body=f, headers={
                "Content-Type": "application/octet-stream", "Content-Length": str(path.stat().st_size)})

    def send_report(self, report):
        """Tell the main PC what the last check found. Older PCs don't take reports: that's fine."""
        try:
            self.request("POST", "check", report)
        except SyncError as e:
            if e.status != 404:
                raise

    def inbox(self, item_id=None):
        return self.request("GET", "inbox" + (f"/{item_id}" if item_id else ""))

    def acknowledge(self, item_id):
        return self.request("DELETE", f"inbox/{item_id}")

    # --- merging a follower's changes (see incoming): a SyncError with .stale means "changed there, merge first"

    def tags(self, rel, root="library", only_hash=False):
        """{"tags": the song's tags, lyrics and cover checksum, "sha256", "audio"}; only_hash: without tags."""
        q = {"root": root, **({"only": "hash"} if only_hash else {})}
        return self.request("GET", f"tags/{quote(rel)}?{urlencode(q)}")

    def push_head(self, rel, head, expect, root="library"):
        """New tags/cover/lyrics for a file: its new head bytes. Returns {sha256, size, mtime, changed}."""
        q = urlencode({"root": root, "expect": expect})
        return self.request("PUT", f"head/{quote(rel)}?{q}", body=head, headers={
            "Content-Type": "application/octet-stream", "Content-Length": str(len(head))})

    def move(self, src, dst, expect, root="library"):
        return self.request("POST", "move", {"root": root, "from": src, "to": dst, "sha256": expect})

    def put_file(self, rel, path, expect="", root="opus", check=None):
        """A whole file; expect is the version it replaces ("" when it's new). check() as for download."""
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        q = urlencode({"root": root, "expect": expect, "sha256": h.hexdigest()})
        with open(path, "rb") as f:
            return self.request("PUT", f"files/{quote(rel)}?{q}", body=_Checked(f, check), headers={
                "Content-Type": "application/octet-stream", "Content-Length": str(os.path.getsize(path))})

    def request_delete(self, rel, expect, root="library"):
        """Ask the main PC to remove a file; it waits for approval there. Returns the request."""
        return self.request("POST", "delete", {"root": root, "path": rel, "sha256": expect})

    def deletions(self):
        """This device's removal requests: [{id, root, path, state: waiting|approved|refused}]."""
        return self.request("GET", "delete")["items"]

    def log(self, since=0):
        return self.request("GET", f"log?{urlencode({'since': since})}")["entries"]

    def send_log(self, entries):
        return self.request("POST", "log", {"entries": entries})

    def unpair(self):
        return self.request("POST", "unpair")
