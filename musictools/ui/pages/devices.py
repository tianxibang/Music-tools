import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHeaderView, QLabel, QMessageBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ...core.netsync import security, usb
from ...core.netsync.library import describe_report
from ...core.netsync.server import SyncServer, local_addresses
from ...core.util import SETTINGS, plural
from .. import theme
from ..main_window import Page
from ..widgets import Card, LogPanel, Toggle, button, hbox, label, trash_file

STATE_TEXT = {"receiving": "Receiving", "received": "Waiting", "imported": "Added to library",
              "converting": "Converting", "ready": "Ready for phone", "duplicate": "Already in library",
              "failed": "Failed"}
STATE_COLORS = {"ready": theme.OK, "duplicate": theme.MUTED, "failed": theme.ERR}


class _Bridge(QObject):
    """Server callbacks arrive on worker threads; these signals carry them to the UI thread."""
    logged = Signal(str, str)
    changed = Signal(str)


def qr_pixmap(text, size=240):
    import segno
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtGui import QPainter
    svg = segno.make(text, error="m").svg_inline(scale=1, border=2, dark="#000000", light="#ffffff")
    renderer = QSvgRenderer(svg.encode())
    pm = QPixmap(size, size)
    pm.fill(QColor("#ffffff"))
    p = QPainter(pm)
    renderer.render(p)
    p.end()
    return pm


def _table(headers, widths):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().setDefaultSectionSize(30)
    for i, w in enumerate(widths):
        t.setColumnWidth(i, w)
    t.horizontalHeader().setStretchLastSection(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    return t


def _ago(ts):
    if not ts:
        return "never"
    secs = time.time() - ts
    for unit, size in (("day", 86400), ("h", 3600), ("min", 60)):
        if secs >= size:
            n = int(secs // size)
            return f"{n} {unit}{'s' if unit == 'day' and n > 1 else ''} ago"
    return "just now"


class PairDialog(QDialog):
    """Shows the one-time code and a QR code with the certificate fingerprint for the phone to scan."""

    def __init__(self, parent, server):
        super().__init__(parent)
        self.server = server
        self.session = server.start_pairing()
        self.setWindowTitle("Pair a device")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 20)
        lay.setSpacing(12)
        lay.addWidget(label("<b>Phone:</b> open Music Tools, and scan this code or tap this PC and type the code "
                            "below.<br><b>Another computer:</b> Sync → Follows another PC → Pair with the main PC, "
                            "and type the code below.", wrap=True))
        qr = QLabel()
        qr.setPixmap(qr_pixmap(server.pairing_uri()))
        qr.setAlignment(Qt.AlignCenter)
        lay.addWidget(qr)
        lay.addWidget(label("Pairing code:", "muted"))
        code = QLabel(security.format_code(self.session.code))
        code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        code.setAlignment(Qt.AlignCenter)
        f = theme.mono_font()
        f.setPointSizeF(20)
        f.setWeight(QFont.DemiBold)
        code.setFont(f)
        lay.addWidget(code)
        addrs = local_addresses()
        lay.addWidget(label(f"PC address: {', '.join(f'{a}:{server.port}' for a in addrs) or 'unknown'}"
                            f"  ·  certificate {server.identity.fingerprint[:4].upper()}…"
                            f"{server.identity.fingerprint[-4:].upper()}", "hint", wrap=True))
        self.countdown = label("", "hint")
        lay.addWidget(self.countdown)
        close = button("Cancel")
        close.clicked.connect(self.reject)
        lay.addLayout(hbox(None, close))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._tick()

    def _tick(self):
        if self.session.used:
            self.accept()
            return
        left = int(self.session.expires - time.time())
        if not self.session.active:
            self.countdown.setText("This code has expired or was entered wrong too often. Close and try again.")
            self.timer.stop()
            return
        self.countdown.setText(f"Code expires in {left // 60}:{left % 60:02d}")

    def done(self, r):
        self.timer.stop()
        if self.server.pairing is self.session:
            self.server.pairing = None  # a closed dialog shouldn't leave a code usable
        super().done(r)


class DevicesPage(Page):
    title = "Devices"
    subtitle = "Let the Music Tools phone app and your other computers sync with this PC: new music they send " \
               "is added to the library, and the Opus versions go back to them."
    icon = "wifi"

    def __init__(self, win, embedded=False):
        super().__init__(win, embedded)
        self.bridge = _Bridge()
        self.bridge.logged.connect(lambda msg, level: self.log.append(f"{time.strftime('%H:%M')}  {msg}", level))
        self.bridge.changed.connect(self._changed)
        self.server = SyncServer(SETTINGS, log=lambda msg, level="info": self.bridge.logged.emit(msg, level),
                                 on_change=self.bridge.changed.emit)

        card = Card("Sync server", "The phone app and your other computers find this PC on your Wi-Fi (the phone "
                    "also over a USB cable).",
                    icon="wifi")
        self.enabled = Toggle("Turn on the sync server", SETTINGS["net_enabled"])
        self.enabled.toggled.connect(self._toggle_server)
        self.status = label("", "muted", wrap=True)
        card.add(hbox(self.enabled, None))
        card.add(self.status)
        self.secure = Toggle("Require pairing (recommended)", SETTINGS["net_require_pairing"])
        self.secure.toggled.connect(self._toggle_secure)
        card.add(self.secure)
        card.add(label("With pairing, only devices you approved with a code can see or add music. Turn it off "
                       "to let any device on your home network sync without a code; connections are still "
                       "encrypted and outside networks are always refused.", "hint", wrap=True))
        self.usb = Toggle("Also sync over a USB cable (needs USB debugging on the phone)", SETTINGS["net_usb"])
        self.usb.toggled.connect(self._toggle_usb)
        card.add(self.usb)
        self.usb_status = label("", "hint")
        card.add(self.usb_status)
        if sys.platform.startswith("linux"):
            card.add(label(f"Devices can't find this PC? Your firewall may block it: "
                           f"sudo firewall-cmd --add-port={SETTINGS['net_port']}/tcp --add-service=mdns --permanent "
                           f"&& sudo firewall-cmd --reload", "hint", wrap=True))
        self.add(card)

        devs = Card("Paired devices", "Phones and computers that sync with this PC.", icon="phone")
        self.dev_warn = label("", wrap=True)
        self.dev_warn.setStyleSheet(f"color: {theme.WARN};")
        devs.add(self.dev_warn)
        self.dev_table = _table(["Device", "Type", "Last seen", "Address", "Last check"], [220, 70, 110, 130])
        self.dev_table.setMinimumHeight(150)
        devs.add(self.dev_table)
        self.pair_btn = button("Pair a device…", "primary", "plus")
        self.pair_btn.clicked.connect(self.pair)
        remove = button("Remove", "danger", "trash", "Unpair: the device has to pair again to sync")
        remove.clicked.connect(self.remove)
        check = button("Check now", icon="health", tip="Ask the selected device to check every file it has against "
                                                      "this PC's checksums at its next sync, and fix what's damaged "
                                                      "or missing")
        check.clicked.connect(self.request_check)
        devs.add(hbox(self.pair_btn, check, remove, None))
        devs.add(label("After every sync, each device reports whether its copy of your music is complete and "
                       "undamaged. Hover over a result for the files.", "hint", wrap=True))
        self.damage = label("", wrap=True)
        self.damage.setStyleSheet(f"color: {theme.ERR};")
        self.fix_opus = button("Re-create damaged Opus copies", icon="convert",
                               tip="Move the damaged Opus copies to the trash and convert them again")
        self.fix_opus.clicked.connect(self.recreate_damaged)
        verify = self.lock(button("Check this PC's files", icon="health",
                                  tip="Read every file this PC offers again and compare it with its checksum, to "
                                      "find files the disk damaged (a few are re-read every hour anyway)"))
        verify.clicked.connect(self.verify_here)
        devs.add(self.damage)
        devs.add(hbox(verify, self.fix_opus, None))
        self.add(devs)

        self.removals = Card("Removals waiting for your OK", "A computer that follows this one removed these songs. "
                             "Remove them here too (they go to the trash, with their Opus copies, and every device "
                             "follows), or keep them (the computer gets them back).", icon="trash")
        self.removal_table = _table(["Song", "Asked by", "When"], [420, 160])
        self.removal_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.removal_table.setMinimumHeight(120)
        self.removals.add(self.removal_table)
        approve = button("Remove selected", "danger", "trash")
        approve.clicked.connect(lambda: self._decide_removals(True))
        keep = button("Keep selected", icon="undo")
        keep.clicked.connect(lambda: self._decide_removals(False))
        self.removals.add(hbox(approve, keep, None))
        self.add(self.removals)

        from .changes import ChangeLog
        hist = Card("Changes from your devices", "What each computer changed, sent and fetched, and what this PC "
                    "did with it.", icon="clock")
        self.history = ChangeLog(self.server.journal.entries)
        hist.add(self.history.bar)
        hist.add(self.history.table)
        self.add(hist)

        inbox = Card("Sent from your devices", "New music from your phone and other computers is filed into your "
                     "library like an import and converted; a phone then swaps its FLAC for the Opus.", icon="down")
        self.inbox_table = _table(["File", "Status", "In library as"], [280, 150])
        self.inbox_table.setMinimumHeight(150)
        inbox.add(self.inbox_table)
        inbox.add(label("Files stay here until the device that sent them has picked them up again.", "hint"))
        self.add(inbox)

        self.log = LogPanel(self.jobs, 120)
        self.log.view.setMaximumHeight(180)
        self.add(self.log)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self._refresh)
        self.refresh_timer.start(3000)
        self.usb_timer = QTimer(self)
        self.usb_timer.timeout.connect(self._check_usb)
        self.usb_timer.start(5000)
        self._usb_checking = False
        if SETTINGS["net_enabled"]:
            QTimer.singleShot(0, lambda: self._toggle_server(True))
        self._refresh()
        self._refresh_changes()

    def on_show(self):
        self._refresh()
        self._refresh_changes()

    def _refresh_changes(self):
        waiting = sorted(self.server.deletions.waiting(), key=lambda i: i["time"])
        self.removals.setVisible(bool(waiting))
        self.removal_table.setRowCount(len(waiting))
        for r, it in enumerate(waiting):
            song = QTableWidgetItem(it["path"] if it["root"] == "library" else f"Opus export: {it['path']}")
            song.setData(Qt.UserRole, it["id"])
            for c, item in enumerate((song, QTableWidgetItem(it["device_name"]), QTableWidgetItem(_ago(it["time"])))):
                self.removal_table.setItem(r, c, item)
        self.history.refresh()

    def _decide_removals(self, approve):
        rows = sorted({i.row() for i in self.removal_table.selectedIndexes()})
        ids = [self.removal_table.item(r, 0).data(Qt.UserRole) for r in rows]
        if not ids:
            QMessageBox.information(self, "Removals", "Select one or more songs first.")
            return
        if approve and QMessageBox.question(
                self, "Remove songs", f"Move {plural(len(ids), 'song')} to the trash, with their Opus copies? "
                                      f"Every device removes them too.") != QMessageBox.Yes:
            return
        for i in ids:
            self.server.decide_deletion(i, approve)
        if approve:
            self.store.reload()
        self._refresh_changes()

    def shutdown(self):
        if self.server.running:
            self.server.stop()
            if SETTINGS["net_usb"]:
                usb.unlink_usb_phones(self.server.port)

    # --- server

    def _toggle_server(self, on):
        SETTINGS["net_enabled"] = on
        SETTINGS.save()
        try:
            if on and not self.server.running:
                self.server.start()
            elif not on and self.server.running:
                self.server.stop()
        except OSError as e:
            self.log.append(f"Couldn't start the sync server: {e}", "error")
            self.enabled.blockSignals(True)
            self.enabled.setChecked(False)
            self.enabled.blockSignals(False)
            SETTINGS["net_enabled"] = False
            SETTINGS.save()
        self._refresh()

    def _toggle_usb(self, on):
        SETTINGS["net_usb"] = on
        SETTINGS.save()
        if not on and self.server.running:
            port = self.server.port
            self.bg.run(lambda: usb.unlink_usb_phones(port))
        self._check_usb()

    def _check_usb(self):
        """Keep the cable link up for phones plugged in by USB (they may come and go)."""
        if not (self.server.running and SETTINGS["net_usb"]):
            self.usb_status.setText("")
            self.usb_status.hide()
            return
        if self._usb_checking:
            return
        self._usb_checking = True
        port = self.server.port

        def done(res):
            self._usb_checking = False
            phones = res if isinstance(res, list) else []
            self.usb_status.setText(f"Linked by USB: {', '.join(phones)}" if phones else
                                    "No phone plugged in by USB.")
            self.usb_status.show()
        self.bg.run(lambda: usb.link_usb_phones(port), done)

    def _toggle_secure(self, on):
        if not on and QMessageBox.warning(
                self, "Turn off pairing?", "Any device on your home network will be able to download your "
                "Opus library and send music to it, without a code.\n\nOnly do this on a network you trust.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            self.secure.blockSignals(True)
            self.secure.setChecked(True)
            self.secure.blockSignals(False)
            return
        SETTINGS["net_require_pairing"] = on
        SETTINGS.save()
        if self.server.running:  # the announced mode changes; restart the announcement
            self.server.stop()
            self.server.start()
        self._refresh()
        self._check_usb()

    def pair(self):
        if not self.server.running:
            self.enabled.setChecked(True)
            if not self.server.running:
                return
        PairDialog(self, self.server).exec()
        self._refresh()

    def remove(self):
        row = self.dev_table.currentRow()
        if row < 0:
            return
        dev_id = self.dev_table.item(row, 0).data(Qt.UserRole)
        name = self.dev_table.item(row, 0).text()
        if QMessageBox.question(self, "Remove device", f"Unpair “{name}”? It will have to pair again to sync.") \
                == QMessageBox.Yes:
            self.server.registry.remove(dev_id)
            self.server.reports.forget(dev_id)
            self.log.append(f"Removed {name}.", "warn")
            self._refresh()

    def request_check(self):
        row = self.dev_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Check now", "Select a device in the list first.")
            return
        self.server.reports.request(self.dev_table.item(row, 0).data(Qt.UserRole))
        self.log.append(f"{self.dev_table.item(row, 0).text()} will check every file at its next sync.")
        self._refresh()

    def verify_here(self):
        hashes = self.server.hashes
        if not hashes:
            QMessageBox.information(self, "Check this PC's files", "Turn on the sync server first.")
            return

        def job(ctx):
            counts = hashes.verify_all(progress=lambda i, n: ctx.progress(i, n, f"Checking {i} / {n}"))
            ctx.log(f"Checked {counts['ok'] + counts['changed'] + counts['damaged']:,} files: {counts['ok']:,} as "
                    f"they were, {counts['changed']:,} edited since, {counts['damaged']:,} damaged.",
                    "warn" if counts["damaged"] else "ok")

        self.jobs.start("Checking this PC's files", job, log=self.log, on_done=lambda _: self._refresh())

    def recreate_damaged(self):
        hashes = self.server.hashes
        opus_root = Path(SETTINGS.opus).resolve()
        with hashes.lock:
            bad = [Path(p) for p in hashes.damaged if Path(p).is_relative_to(opus_root)]
        if not bad or QMessageBox.question(
                self, "Re-create Opus copies", f"Move {plural(len(bad), 'damaged Opus copy', 'damaged Opus copies')} "
                "to the trash and convert them again?") != QMessageBox.Yes:
            return
        for p in bad:
            hashes.forget_damage(p)
            if p.exists():
                trash_file(p)

        def job(ctx):
            from ...core import pipeline
            pipeline.run(ctx, SETTINGS, ["convert", "art", "loudness"])

        self.jobs.start("Re-creating Opus copies", job, log=self.log, on_done=lambda _: self._refresh())

    def _show_damage(self):
        hashes = self.server.hashes
        damaged = dict(hashes.damaged) if hashes else {}
        opus_root = Path(SETTINGS.opus).resolve()
        opus = [p for p in damaged if Path(p).is_relative_to(opus_root)]
        lib = [p for p in damaged if p not in opus]
        self.fix_opus.setVisible(bool(opus))
        if not damaged:
            self.damage.hide()
            return
        names = ", ".join(Path(p).name for p in list(damaged)[:4]) + (" …" if len(damaged) > 4 else "")
        msg = f"⚠ {plural(len(damaged), 'file')} on this PC got damaged on the disk: {names}. "
        if lib:
            msg += ("Your devices keep their good copies, and a computer that mirrors the library sends its copy back "
                    "at its next sync. If none has it, restore it from a backup. ")
        if opus:
            msg += "Damaged Opus copies can simply be made again from their sources."
        self.damage.setText(msg)
        self.damage.setToolTip("\n".join(f"{p}: {d.get('error', '')}" for p, d in damaged.items()))
        self.damage.show()

    def _changed(self, what):
        if what == "damaged":
            self.log.append("A file on this PC is damaged, or one was restored: see Paired devices.", "warn")
        if what == "inbox":
            self.store.reload()  # new files in the library
        if what in ("library", "log", "deletions"):
            if what == "deletions" and self.server.deletions.waiting():
                self.log.append("A device asks to remove songs: approve or keep them below.", "warn")
            self._refresh_changes()
        self._refresh()

    def _refresh(self):
        s = self.server
        if s.running:
            addrs = ", ".join(f"{a}:{s.port}" for a in local_addresses()) or f"port {s.port}"
            mode = "pairing required" if s.require_pairing else "open to the home network"
            self.status.setText(f"Running on {addrs} as “{s.identity.name}” ({mode}).")
        else:
            self.status.setText("Off: your devices can't connect.")

        self._show_damage()
        warnings = s.warnings()
        self.dev_warn.setText("\n".join(f"⚠ {text}" for _, text in warnings))
        self.dev_warn.setVisible(bool(warnings))
        devices = sorted(s.registry.devices.values(), key=lambda d: d.name.lower())
        self.dev_table.setRowCount(len(devices))
        for r, d in enumerate(devices):
            name = QTableWidgetItem(d.name)
            name.setData(Qt.UserRole, d.id)
            cells = [name, QTableWidgetItem("Phone" if d.kind == "phone" else "PC"),
                     QTableWidgetItem(_ago(d.last_seen)),
                     QTableWidgetItem("USB" if d.last_ip in ("127.0.0.1", "::1") else d.last_ip),
                     self._check_cell(d.id)]
            for c, item in enumerate(cells):
                self.dev_table.setItem(r, c, item)

        items = sorted(s.inbox.list(), key=lambda i: -i.created) if s.inbox else []
        names = {d.id: d.name for d in devices}
        self.inbox_table.setRowCount(len(items))
        for r, i in enumerate(items):
            f = QTableWidgetItem(i.name)
            f.setToolTip(f"From {names.get(i.device, 'unpaired device')}")
            st = QTableWidgetItem(STATE_TEXT.get(i.state, i.state))
            st.setForeground(QColor(STATE_COLORS.get(i.state, theme.TEXT)))
            if i.detail:
                st.setToolTip(i.detail)
            for c, item in enumerate((f, st, QTableWidgetItem(i.library_path))):
                self.inbox_table.setItem(r, c, item)

    def _check_cell(self, device):
        r = self.server.reports.get(device)
        item = QTableWidgetItem(describe_report(r))
        bad = r and (r.get("missing_count") or r.get("damaged_count"))
        item.setForeground(QColor(theme.ERR if bad else theme.OK if r else theme.MUTED))
        tip = []
        if r:
            tip.append(f"Checked {_ago(r['time'])}: {r['ok']:,} of {r['songs']:,} songs OK, {r['new']:,} new this "
                       f"time, {r['checked']:,} files hashed" + (" (every file)" if r.get("full") else ""))
            for key, title in (("missing", "Missing (couldn't download)"), ("damaged", "Damaged, not fixed yet"),
                               ("repaired", "Damaged, downloaded again"),
                               ("restored", "Sent back to repair this PC")):
                if r.get(key):
                    shown = r[key][:15]
                    more = r[key + "_count"] - len(shown)
                    tip.append(f"{title}:\n  " + "\n  ".join(shown) + (f"\n  … and {more} more" if more > 0 else ""))
        if self.server.reports.wants_full(device):
            item.setText("Check requested · at the next sync")
            item.setForeground(QColor(theme.WARN))
            tip.insert(0, "This device checks every file the next time it syncs.")
        item.setToolTip("\n\n".join(tip) or "This device hasn't sent a check yet (it needs Music Tools 4.3).")
        return item
