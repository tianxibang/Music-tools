"""The sync server: HTTPS on the local network, used by the phone app.

Routes (JSON unless noted, everything under /api/v1):
  GET    /info                  no auth: name, id, fingerprint, whether pairing is required
  POST   /pair                  pairing with a one-time code, returns a token
  POST   /unpair                a device removes itself
  GET    /manifest?root=        files of the Opus export (or root=library: the FLAC library):
                                 [{path, size, mtime, sha256 (once hashed)}]
  GET    /files/<path>?root=    download one file (binary, supports Range; a whole file comes with its SHA-256
                                 in X-Content-SHA256)
  PUT    /inbox?name=&sha256=   upload a FLAC for the library (binary body)
  GET    /inbox                 this device's inbox items
  GET    /inbox/<id>            one item: state, opus_path when ready
  DELETE /inbox/<id>            acknowledge (the phone has the Opus)
  GET    /library               every Opus track with tags, plus library totals
  GET    /playlists             playlists with their tracks as Opus export paths
  PUT    /playlists/<name>      save a playlist: {"tracks": [opus paths]}
  DELETE /playlists/<name>      delete a playlist
  GET    /pipeline?since=N      pipeline steps, whether it runs, log lines from N on
  POST   /pipeline              start it: {"steps": [...]}; POST /pipeline/cancel stops it
  POST   /library/tags          tag edits from a follower: {path, root, changes: {field: {old, new}}, force}
  GET    /head/<path>?root=     the tag part of a FLAC or Opus file (tags, cover, lyrics: see audiofile), for
                                 tag-only sync; X-Content-SHA256 is the whole file's
  PUT    /restore?root=&path=   a device's good copy of a file that got damaged on this PC (binary body; taken
                                 only when it matches the checksum the file had)
  GET    /check                 {"full": true} when this PC asked the device to check every file, and
                                 "restore": [{root, path, sha256}] files damaged here that it may have
  POST   /check                 a device's check report: {full, songs, ok, new, checked, repaired, damaged, missing}
                                 (lists of paths, with *_count when they were cut short)

Changes from follower computers (see incoming; each names the version it was made on, expect=<sha256>, and
is refused with 409 {"error", "current"} when the file here changed since: the device merges first):
  GET    /tags/<path>?root=     the song's tags, lyrics and cover checksum, for a 3-way merge, with its sha256
                                 and audio fingerprint (only=hash: just those two)
  PUT    /head/<path>?root=&expect=          new tags, cover and lyrics: the file's new head (binary body)
  POST   /move                  {root, from, to, sha256}: move or rename a file
  PUT    /files/<path>?root=&expect=&sha256= a whole file: an Opus copy, .lrc, playlist, or replaced song
  POST   /delete                {root, path, sha256}: ask for a removal; it waits for approval on this PC
  GET    /delete                this device's removal requests and their state (waiting, approved, refused)
  GET    /log?since=            this PC's change log
  POST   /log                   {"entries": [...]}: a device's change log entries, kept here with its name
"""

import ipaddress
import json
import re
import socket
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from ..util import APP_VERSION
from . import PORT, PROTOCOL
from . import incoming
from .library import HashCache, Inbox, Reports, manifest, safe_join
from .merge import Journal, song_tags
from .security import Identity, PairingSession, Registry, server_proof, state_dir
from .tools import (RemotePipeline, TrackIndex, apply_tag_edits, delete_playlist, library_file, list_playlists,
                    save_playlist, summary)

MAX_JSON = 512 * 1024  # a tag edit can carry word-synced lyrics
DEVICE_ID = re.compile(r"^[0-9a-f]{16,64}$")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def is_local(ip):
    """Private, loopback or link-local address (what a home network uses)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_private or addr.is_loopback or addr.is_link_local


def local_addresses():
    """IPv4 addresses of this machine on private networks, best guess first."""
    found = []
    try:  # the address used for outgoing traffic is almost always the right one
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        import ifaddr
        for adapter in ifaddr.get_adapters():
            for ip in adapter.ips:
                if isinstance(ip.ip, str) and not ip.ip.startswith("127.") and is_local(ip.ip):
                    found.append(ip.ip)
    except Exception:
        pass
    found = list(dict.fromkeys(ip for ip in found if is_local(ip) and not ip.startswith("127.")))
    # 169.254.x.x comes from adapters with no real network (virtual ones, unplugged cables): last, so nobody
    # tries it first. sorted() is stable, so the outgoing address stays ahead of the others.
    return sorted(found, key=lambda ip: ipaddress.ip_address(ip).is_link_local)


def best_address(addrs):
    """The address most likely to reach a PC that announced several: one on our own network, else any but
    link-local (169.254.x.x)."""
    ours = {".".join(ip.split(".")[:3]) for ip in local_addresses()}
    def rank(ip):
        try:
            link_local = ipaddress.ip_address(ip).is_link_local
        except ValueError:
            link_local = True
        return (".".join(ip.split(".")[:3]) not in ours, link_local)
    return min(addrs, key=rank)


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, sync):
        self.sync = sync
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = super().get_request()
        # TLS handshake happens in the handler thread, so a slow client can't block accept()
        return self.sync.ssl.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr


class SyncServer:
    def __init__(self, settings, log=None, on_change=None, port=None, trash=None):
        self.settings = settings
        self.trash = trash  # how replaced files are thrown away (default: the system trash)
        self.log = log or (lambda msg, level="info": print(msg, flush=True))
        self.on_change = on_change or (lambda what: None)
        self.port = port if port is not None else settings.get("net_port", PORT)
        self.identity = Identity()
        self.ssl = self.identity.ssl_context()
        self.registry = Registry()
        self.inbox = None
        self.tracks = TrackIndex()
        self.pipeline = RemotePipeline(settings, self.log)
        self.pairing = None
        self.httpd = None
        self.discovery = None
        self.hashes = None
        self.stopping = threading.Event()
        self.reports = Reports()
        self.journal = Journal(state_dir() / "changes.jsonl", device=self.identity.name)
        self.deletions = incoming.Deletions(trash=trash)
        self.changing = threading.Lock()     # one change from a device at a time

    def warnings(self):
        """What the main PC should point out about its devices: problems a device reported but couldn't fix,
        and devices that haven't synced for a while (the device_stale_days setting). [(device id, text)]"""
        from .library import describe_report
        out = []
        days = self.settings.get("device_stale_days", 7)
        for d in sorted(self.registry.devices.values(), key=lambda d: d.name.lower()):
            r = self.reports.get(d.id)
            if r and (r.get("missing_count") or r.get("damaged_count")):
                out.append((d.id, f"{d.name}: {describe_report(r)}"))
            if days and d.last_seen and time.time() - d.last_seen > days * 86400:
                out.append((d.id, f"{d.name} hasn't synced for {int((time.time() - d.last_seen) // 86400)} days"))
        return out

    def decide_deletion(self, item_id, approve):
        """Approve or refuse a device's removal request. Returns the request, or None."""
        s = self.settings
        with self.changing:
            it = self.deletions.decide(item_id, approve, s.library, s.opus)
        if it:
            self.journal.add("delete", it["path"], "done" if approve else "refused",
                             detail=f"asked by {it['device_name']}")
            self.log(f"{'Removed' if approve else 'Kept'} {it['path']} ({it['device_name']} asked to remove it).",
                     "warn" if approve else "info")
            self.on_change("deletions")
            self.on_change("library")
        return it

    def restore_list(self):
        """Files damaged on this PC, as devices know them: [{root, path, sha256}]."""
        if not self.hashes:
            return []
        out = []
        with self.hashes.lock:
            damaged = dict(self.hashes.damaged)
        for full, d in damaged.items():
            for root, base in (("library", self.settings.library), ("opus", self.settings.opus)):
                try:
                    rel = Path(full).relative_to(Path(base).resolve())
                except ValueError:
                    continue
                out.append({"root": root, "path": rel.as_posix(), "sha256": d["sha256"]})
                break
        return out

    def hash_roots(self):
        """What devices download: the Opus export, and the library too once a computer follows this one."""
        roots = [self.settings.opus]
        if any(d.kind == "pc" for d in self.registry.devices.values()):
            roots.append(self.settings.library)
        return roots

    @property
    def require_pairing(self):
        return self.settings.get("net_require_pairing", True)

    @property
    def running(self):
        return self.httpd is not None

    def start(self):
        if self.httpd:
            return
        self.inbox = Inbox(self.settings, self.log, trash=self.trash)
        self.stopping.clear()
        self.hashes = HashCache(on_change=self.on_change)
        self.hashes.fill(self.hash_roots(), self.stopping)
        self.httpd = _HTTPServer(("0.0.0.0", self.port), _Handler, self)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.log(f"Sync server running on port {self.port} "
                 f"({'pairing required' if self.require_pairing else 'open: any device on this network'})", "ok")
        try:
            from .discovery import Advertiser
            self.discovery = Advertiser(self)
            self.discovery.start()
        except Exception as e:  # discovery is a convenience; connecting by address still works
            self.discovery = None
            self.log(f"Network discovery unavailable ({e}); connect by IP address instead.", "warn")
        self.on_change("server")

    def stop(self):
        if self.discovery:
            self.discovery.stop()
            self.discovery = None
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.inbox:
            self.inbox.stop()
            self.inbox = None
        self.stopping.set()
        if self.hashes:
            self.hashes.save()
        self.pairing = None
        self.log("Sync server stopped.")
        self.on_change("server")

    def start_pairing(self):
        self.pairing = PairingSession()
        return self.pairing

    def pairing_uri(self):
        """What the QR code holds: everything the phone needs, including the certificate to pin."""
        hosts = ",".join(local_addresses()) or "127.0.0.1"
        return (f"musictools://pair?v={PROTOCOL}&h={hosts}&p={self.port}&fp={self.identity.fingerprint}"
                f"&c={self.pairing.code}&id={self.identity.id}")

    def info(self):
        return {"app": "music-tools", "version": APP_VERSION, "protocol": PROTOCOL, "id": self.identity.id,
                "name": self.identity.name, "fingerprint": self.identity.fingerprint,
                "pairing": "required" if self.require_pairing else "open"}


class _Handler(BaseHTTPRequestHandler):
    server_version = "MusicTools"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    @property
    def sync(self):
        return self.server.sync

    def log_message(self, fmt, *args):  # quiet: the app log shows what matters
        pass

    def handle(self):
        try:
            self.connection.do_handshake()
            super().handle()
        except (OSError, ValueError):  # failed handshake, dropped or timed-out connection
            pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # --- plumbing

    def _dispatch(self, method):
        try:
            if not is_local(self.client_address[0]):
                raise ApiError(403, "Only devices on the local network can connect")
            url = urlsplit(self.path)
            path = unquote(url.path)
            if not path.startswith("/api/v1/"):
                raise ApiError(404, "Not found")
            parts = path[len("/api/v1/"):].split("/", 1)
            route, rest = parts[0], parts[1] if len(parts) > 1 else ""
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if (method, route) == ("GET", "info"):
                return self._json(self.sync.info())
            if (method, route) == ("POST", "pair"):
                return self._pair()
            device = self._auth()
            handler = {("POST", "unpair"): self._unpair, ("GET", "manifest"): self._manifest,
                       ("GET", "files"): self._file, ("PUT", "inbox"): self._upload,
                       ("GET", "inbox"): self._inbox_get, ("DELETE", "inbox"): self._inbox_ack,
                       ("GET", "library"): self._library, ("POST", "library"): self._library_tags,
                       ("GET", "playlists"): self._playlists,
                       ("PUT", "playlists"): self._playlist_save, ("DELETE", "playlists"): self._playlist_delete,
                       ("GET", "pipeline"): self._pipeline_status, ("POST", "pipeline"): self._pipeline_start,
                       ("GET", "check"): self._check_get, ("POST", "check"): self._check_report,
                       ("GET", "head"): self._head, ("PUT", "restore"): self._restore,
                       ("GET", "tags"): self._tags, ("PUT", "head"): self._head_put,
                       ("POST", "move"): self._move, ("PUT", "files"): self._file_put,
                       ("POST", "delete"): self._delete_request, ("GET", "delete"): self._delete_list,
                       ("GET", "log"): self._log_get, ("POST", "log"): self._log_post,
                       }.get((method, route))
            if not handler:
                raise ApiError(404, "Not found")
            handler(device, rest, query)
        except ApiError as e:
            self._json({"error": str(e)}, e.status)
        except incoming.Stale as e:
            self._json({"error": str(e), "current": e.current}, 409)
        except incoming.Refused as e:
            self._json({"error": str(e)}, 400)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as e:
            self.sync.log(f"Sync server error: {e}", "error")
            try:
                self._json({"error": "Internal error"}, 500)
            except OSError:
                self.close_connection = True

    def _json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _length(self):
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise ApiError(411, "Content-Length required") from None
        if n < 0:
            raise ApiError(400, "Bad Content-Length")
        return n

    def _body(self):
        n = self._length()
        if n > MAX_JSON:
            raise ApiError(413, "Request too large")
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise ApiError(400, "Invalid JSON") from None
        if not isinstance(data, dict):
            raise ApiError(400, "Invalid JSON")
        return data

    def _auth(self):
        """The calling device's id. Paired devices use their token; open mode accepts a declared id."""
        header = self.headers.get("Authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        dev = self.sync.registry.authenticate(token)
        if dev:
            self.sync.registry.seen(dev, self.client_address[0])
            return dev.id
        if self.sync.require_pairing:
            raise ApiError(401, "Not paired with this PC")
        device_id = self.headers.get("X-Device-Id", "").lower()
        if not DEVICE_ID.match(device_id):
            raise ApiError(400, "X-Device-Id header required")
        return device_id

    # --- routes

    def _pair(self):
        data = self._body()
        session = self.sync.pairing
        device_id = str(data.get("device_id", "")).lower()
        nonce = str(data.get("nonce", ""))
        if not DEVICE_ID.match(device_id) or not re.fullmatch(r"[0-9a-f]{32,64}", nonce):
            raise ApiError(400, "Bad pairing request")
        if not session or not session.active:
            raise ApiError(403, "No pairing in progress. Click “Pair a device” on the PC first.")
        fp = self.sync.identity.fingerprint
        if not session.check(str(data.get("proof", "")), fp, nonce, device_id):
            time.sleep(1)  # slow down guessing on top of the attempt limit
            left = max(0, 5 - session.attempts)
            raise ApiError(403, f"Wrong code ({left} tries left)" if left else "Too many wrong codes; start again")
        name = str(data.get("name", "")).strip() or "Device"
        token = self.sync.registry.add(device_id, name, str(data.get("kind", "phone")))
        self.sync.registry.seen(self.sync.registry.devices[device_id], self.client_address[0])
        self.sync.registry.save()
        self.sync.pairing = None
        self.sync.log(f"Paired with {name}.", "ok")
        self.sync.on_change("devices")
        self._json({"token": token, "proof": server_proof(session.code, fp, nonce, device_id),
                    **self.sync.info()})

    def _check_get(self, device, rest, query):
        self._json({"full": self.sync.reports.wants_full(device), "restore": self.sync.restore_list()})

    def _head(self, device, rest, query):
        from .audiofile import read_head
        path = safe_join(self._root(query), rest)
        if not path or not path.is_file():
            raise ApiError(404, "No such file")
        hashes = self.sync.hashes
        if hashes and hashes.is_damaged(path):
            raise ApiError(409, "This file is damaged on the PC")
        head = read_head(path)
        if head is None:
            raise ApiError(404, "This file has no separate tag part")
        sha = hashes.get(path) if hashes else ""
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(head)))
        if sha:
            self.send_header("X-Content-SHA256", sha)
        self.end_headers()
        self.wfile.write(head)

    def _restore(self, device, rest, query):
        path = safe_join(self._root(query), query.get("path", ""))
        n = self._length()
        if not path or not self.sync.hashes or not self.sync.hashes.is_damaged(path):
            raise ApiError(404, "Nothing to restore there")
        if not self.sync.hashes.restore(path, self.rfile, n):
            raise ApiError(409, "That copy doesn't match the file as it was")
        self.sync.log(f"Restored {path.name} from {self._device_name(device)}.", "ok")
        self._json({"ok": True})

    def _check_report(self, device, rest, query):
        report = self.sync.reports.add(device, self._body())
        self.sync.on_change("devices")
        self._json({"ok": True, "full": report["full"]})

    def _unpair(self, device, rest, query):
        self.sync.registry.remove(device)
        self.sync.deletions.forget(device)
        self.sync.reports.forget(device)
        self.sync.on_change("devices")
        self._json({"ok": True})

    def _root(self, query):
        """The folder a request is about: the Opus export (default) or the library itself."""
        s = self.sync.settings
        return s.library if query.get("root") == "library" else s.opus

    def _manifest(self, device, rest, query):
        hashes = self.sync.hashes
        self._json({"files": manifest(self._root(query), hashes), "generated": int(time.time())})
        if hashes:
            hashes.fill(self.sync.hash_roots(), self.sync.stopping)    # new or changed files, for next time

    def _file(self, device, rest, query):
        root = self._root(query)
        path = safe_join(root, rest)
        if not path or not path.is_file():
            raise ApiError(404, "No such file")
        if self.sync.hashes and self.sync.hashes.is_damaged(path):
            raise ApiError(409, "This file is damaged on the PC: it's restored from one of your devices")
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", rng.strip())
        if m:
            start = int(m.group(1))
            end = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        sha = self.sync.hashes.get(path) if self.sync.hashes and not m else ""
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", "application/octet-stream")
        if sha:
            self.send_header("X-Content-SHA256", sha)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(1 << 20, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _upload(self, device, rest, query):
        if rest:
            raise ApiError(404, "Not found")
        n = self._length()
        try:
            item = self.sync.inbox.receive(device, query.get("name", ""), query.get("sha256", ""), n, self.rfile)
        except ValueError as e:
            self.close_connection = True  # the body may be half-read
            raise ApiError(400, str(e)) from None
        self.sync.on_change("inbox")
        self._json(_item(item))

    def _inbox_get(self, device, rest, query):
        if not rest:
            return self._json({"items": [_item(i) for i in self.sync.inbox.list(device)]})
        item = self.sync.inbox.get(rest, device)
        if not item:
            raise ApiError(404, "No such item")
        self._json(_item(item))

    def _inbox_ack(self, device, rest, query):
        if not self.sync.inbox.acknowledge(rest, device):
            raise ApiError(404, "No such item")
        self.sync.on_change("inbox")
        self._json({"ok": True})

    def _library(self, device, rest, query):
        s = self.sync.settings
        self._json({"tracks": self.sync.tracks.tracks(s.opus, s.library), "summary": summary(s.library, s.opus)})

    def _library_tags(self, device, rest, query):
        if rest != "tags":
            raise ApiError(404, "Not found")
        data = self._body()
        changes = data.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise ApiError(400, "changes required")
        try:
            changes = {str(k): (str(v["old"]), str(v["new"])) for k, v in changes.items()}
        except (KeyError, TypeError):
            raise ApiError(400, "Bad changes") from None
        s = self.sync.settings
        path = library_file(s.library, s.opus, str(data.get("path", "")), str(data.get("root", "library")))
        if path is None:
            raise ApiError(404, "No such song in the library")
        res = apply_tag_edits(s.library, s.opus, path, changes, bool(data.get("force")),
                              s.get("lyrics_save", "embed"))
        if res["applied"]:
            self.sync.log(f"Tags of {path.name} changed from {self._device_name(device)}.")
            self._changed(device, "edit", str(data.get("path", "")), ", ".join(res["applied"]))
        self._json(res)

    def _playlists(self, device, rest, query):
        if rest:
            raise ApiError(404, "Not found")
        s = self.sync.settings
        self._json({"playlists": list_playlists(s.library, s.opus)})

    def _playlist_save(self, device, rest, query):
        data = self._body()
        tracks = data.get("tracks")
        if not rest or not isinstance(tracks, list) or len(tracks) > 20000:
            raise ApiError(400, "Bad playlist")
        s = self.sync.settings
        try:
            save_playlist(s.library, s.opus, rest, tracks)
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        self.sync.log(f"Playlist “{rest}” saved from {self._device_name(device)}.")
        self.sync.on_change("playlists")
        self._json({"ok": True})

    def _playlist_delete(self, device, rest, query):
        s = self.sync.settings
        if not delete_playlist(s.library, s.opus, rest):
            raise ApiError(404, "No such playlist")
        self.sync.log(f"Playlist “{rest}” deleted from {self._device_name(device)}.", "warn")
        self.sync.on_change("playlists")
        self._json({"ok": True})

    def _pipeline_status(self, device, rest, query):
        try:
            since = max(0, int(query.get("since", 0)))
        except ValueError:
            since = 0
        self._json(self.sync.pipeline.status(since))

    def _pipeline_start(self, device, rest, query):
        if rest == "cancel":
            self.sync.pipeline.cancel()
            return self._json({"ok": True})
        if rest:
            raise ApiError(404, "Not found")
        steps = self._body().get("steps")
        if not isinstance(steps, list):
            raise ApiError(400, "steps required")
        try:
            started = self.sync.pipeline.start([str(s) for s in steps], self._device_name(device))
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        if not started:
            raise ApiError(409, "The PC is busy with another job. Try again when it's done.")
        self.sync.on_change("pipeline")
        self._json({"ok": True})

    # --- changes from follower computers (see incoming)

    def _changed(self, device, kind, path, detail="", to=""):
        self.sync.journal.add(kind, path, "done", to=to, detail=detail, device=self._device_name(device))
        self.sync.on_change("library")

    def _tags(self, device, rest, query):
        path = safe_join(self._root(query), rest)
        if not path or not path.is_file():
            raise ApiError(404, "No such file")
        hashes = self.sync.hashes
        sha = hashes.get(path) if hashes else ""
        res = {"sha256": sha, "audio": hashes.known_audio(path) if hashes else ""}
        if query.get("only") != "hash":
            res["tags"] = song_tags(path)
        self._json(res)

    def _head_put(self, device, rest, query):
        s = self.sync.settings
        root = "library" if query.get("root") == "library" else "opus"
        with self.sync.changing:
            res = incoming.apply_head(root, rest, self.rfile, self._length(), query.get("expect", ""),
                                      s.library, s.opus, self.sync.hashes, s.get("lyrics_save", "embed"))
        if res["changed"]:
            self.sync.log(f"{', '.join(res['changed']).capitalize()} of {Path(rest).name} changed from "
                          f"{self._device_name(device)}.")
            self._changed(device, "edit", rest, ", ".join(res["changed"]))
        self._json(res)

    def _move(self, device, rest, query):
        s = self.sync.settings
        data = self._body()
        root = "library" if data.get("root") == "library" else "opus"
        src, dst = str(data.get("from", "")), str(data.get("to", ""))
        with self.sync.changing:
            res = incoming.apply_move(root, src, dst, str(data.get("sha256", "")), s.library, s.opus,
                                      self.sync.hashes)
        if not res.get("already"):
            self.sync.log(f"{Path(src).name} moved to {dst} from {self._device_name(device)}.")
            self._changed(device, "move", src, to=dst)
        self._json(res)

    def _file_put(self, device, rest, query):
        s = self.sync.settings
        root = "library" if query.get("root") == "library" else "opus"
        expect = query.get("expect", "")
        with self.sync.changing:
            res = incoming.receive_file(root, rest, self.rfile, self._length(), query.get("sha256", ""), expect,
                                        s.library, s.opus, self.sync.hashes, self.sync.trash)
        self.sync.log(f"{Path(rest).name} {'replaced' if expect else 'received'} from {self._device_name(device)}.")
        self._changed(device, "replace" if expect else "add", rest)
        self._json(res)

    def _delete_request(self, device, rest, query):
        s = self.sync.settings
        data = self._body()
        root = "library" if data.get("root") == "library" else "opus"
        rel = str(data.get("path", ""))
        path = safe_join(self._root({"root": root}), rel)
        if not path:
            raise ApiError(400, "Bad path")
        if not path.is_file():
            return self._json({"state": "approved", "already": True})
        hashes = self.sync.hashes
        cur = hashes.get(path) if hashes else ""
        if data.get("sha256") and cur and cur != data["sha256"]:
            raise incoming.Stale(cur)
        it, new = self.sync.deletions.request(device, self._device_name(device), root, rel, cur)
        if new:
            self.sync.log(f"{self._device_name(device)} asks to remove {rel}: waiting for your OK.", "warn")
            self.sync.journal.add("delete", rel, "waiting", device=self._device_name(device))
            self.sync.on_change("deletions")
        self._json(it)

    def _delete_list(self, device, rest, query):
        self._json({"items": self.sync.deletions.for_device(device)})

    def _log_get(self, device, rest, query):
        try:
            since = float(query.get("since", 0))
        except ValueError:
            since = 0
        self._json({"entries": self.sync.journal.entries(since, limit=5000)})

    def _log_post(self, device, rest, query):
        entries = self._body().get("entries")
        if not isinstance(entries, list) or len(entries) > 5000:
            raise ApiError(400, "entries required")
        name = self._device_name(device)
        for e in entries:
            if isinstance(e, dict) and isinstance(e.get("path"), str) and isinstance(e.get("kind"), str):
                self.sync.journal.add(e["kind"][:20], e["path"][:1000], str(e.get("state", ""))[:20],
                                      to=str(e.get("to", ""))[:1000], detail=str(e.get("detail", ""))[:500],
                                      device=name, t=e.get("time") if isinstance(e.get("time"), (int, float)) else None)
        self.sync.on_change("log")
        self._json({"ok": True})

    def _device_name(self, device):
        dev = self.sync.registry.devices.get(device)
        return dev.name if dev else "a device"


def _item(item):
    return {"id": item.id, "name": item.name, "state": item.state, "detail": item.detail,
            "library_path": item.library_path, "opus_path": item.opus_path}

