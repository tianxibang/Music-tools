import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFrame, QGridLayout, QHeaderView, QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core.netsync import usb
from ...core.netsync.server import SyncServer, local_addresses
from ...core.util import SETTINGS, plural
from .. import theme
from ..main_window import Page
from ..widgets import Card, LogPanel, Toggle, button, hbox, label, trash_file
from .device_cards import DeviceCard, EmptyCard, settle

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


class DevicesPage(Page):
    """The sync server's side of the Devices page: a card for each paired device, what they sent and changed,
    and (for the Connection section) the server's switches and log."""
    title = "Devices"
    subtitle = "Your phone and your other computers sync with this PC."
    icon = "wifi"

    def __init__(self, win, embedded=False):
        super().__init__(win, embedded)
        self.bridge = _Bridge()
        self.bridge.logged.connect(lambda msg, level: self.log.append(f"{time.strftime('%H:%M')}  {msg}", level))
        self.bridge.changed.connect(self._changed)
        self.server = SyncServer(SETTINGS, log=lambda msg, level="info": self.bridge.logged.emit(msg, level),
                                 on_change=self.bridge.changed.emit)
        self.on_add = None              # set by the Devices page: opens Add a device

        # --- Connection (shown in the Devices page's Connection section)
        card = Card("Sync server", "Your devices find this PC on your Wi-Fi (a phone also over a USB cable).",
                    icon="wifi")
        self.enabled = Toggle("Turn on the sync server", SETTINGS["net_enabled"])
        self.enabled.toggled.connect(self._toggle_server)
        self.status = label("", "muted", wrap=True)
        card.add(hbox(self.enabled, None))
        card.add(self.status)
        self.secure = Toggle("Require pairing (recommended)", SETTINGS["net_require_pairing"])
        self.secure.toggled.connect(self._toggle_secure)
        card.add(self.secure)
        card.add(label("With pairing, only devices you added with a code can see or add music. Turn it off "
                       "to let any device on your home network sync without a code; connections are still "
                       "encrypted and outside networks are always refused.", "hint", wrap=True))
        self.usb = Toggle("Also sync over a USB cable (needs USB debugging on the phone)", SETTINGS["net_usb"])
        self.usb.toggled.connect(self._toggle_usb)
        card.add(self.usb)
        self.usb_status = label("", "hint")
        card.add(self.usb_status)
        if sys.platform.startswith("linux"):
            fw = label("Devices can't find this PC? Your firewall may block it.", "hint")
            fw.setToolTip(f"sudo firewall-cmd --add-port={SETTINGS['net_port']}/tcp --add-service=mdns "
                          f"--permanent && sudo firewall-cmd --reload")
            copy = button("Copy the command", "link")
            copy.clicked.connect(lambda: QApplication.clipboard().setText(fw.toolTip()))
            card.add(hbox(fw, copy, None))
        verify = self.lock(button("Check this PC's files", icon="health",
                                  tip="Read every file this PC offers again and compare it with its checksum, to "
                                      "find files the disk damaged (a few are re-read every hour anyway)"))
        verify.clicked.connect(self.verify_here)
        card.add(hbox(verify, None))
        self.server_card = card
        self.log = LogPanel(self.jobs, 120)
        self.log.view.setMaximumHeight(180)

        # --- this PC's own files got damaged
        self.damage_card = QFrame()
        self.damage_card.setObjectName("card")
        dl = QVBoxLayout(self.damage_card)
        dl.setContentsMargins(20, 18, 20, 18)
        dl.setSpacing(10)
        self.damage = label("", "attnTitle", wrap=True)
        self.damage_detail = label("", "muted", wrap=True)
        self.fix_opus = button("Make the phone copies again", "primary", "convert",
                               tip="Move the damaged phone copies to the trash and convert them again")
        self.fix_opus.clicked.connect(self.recreate_damaged)
        dl.addWidget(self.damage)
        dl.addWidget(self.damage_detail)
        dl.addLayout(hbox(self.fix_opus, None))
        self.damage_card.hide()
        self.add(self.damage_card)

        # --- a card for each device
        self.grid_box = QWidget()
        self.grid = QGridLayout(self.grid_box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(18)
        self.cards, self.extra_cards, self._placed = {}, [], None
        self.empty = EmptyCard(lambda: self.on_add and self.on_add())
        self.empty.setParent(self.grid_box)
        self.add(self.grid_box)

        # removal requests from devices that were unpaired since (the rest are on the device cards)
        self.removals = Card("Removals waiting for your OK", "A computer that isn't paired anymore removed these "
                             "songs. Remove them here too, or keep them.", icon="trash")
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

        self.inbox = Card("Sent from your devices", "New music from your devices is added to the library and "
                          "converted; a phone then swaps its FLAC for the phone copy.", icon="down")
        self.inbox_table = _table(["File", "Status", "In library as"], [280, 150])
        self.inbox_table.setMinimumHeight(150)
        self.inbox.add(self.inbox_table)
        self.inbox.add(label("Files stay here until the device that sent them has picked them up again.", "hint"))
        self.add(self.inbox)

        from .changes import ChangeLog
        hist = Card("Changes from your devices", "What each device changed, sent and fetched, and what this PC "
                    "did with it.", icon="clock")
        self.history = ChangeLog(self.server.journal.entries)
        self.history.table.setMinimumHeight(160)
        hist.add(self.history.bar)
        hist.add(self.history.table)
        self.history_card = hist
        self.add(hist)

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
        known = set(self.server.registry.devices)
        waiting = sorted(self.server.deletions.waiting(), key=lambda i: i["time"])
        orphans = [it for it in waiting if it["device"] not in known]
        self.removals.setVisible(bool(orphans))
        self.removal_table.setRowCount(len(orphans))
        for r, it in enumerate(orphans):
            song = QTableWidgetItem(it["path"] if it["root"] == "library" else f"Phone copy: {it['path']}")
            song.setData(Qt.UserRole, it["id"])
            for c, item in enumerate((song, QTableWidgetItem(it["device_name"]), QTableWidgetItem(_ago(it["time"])))):
                self.removal_table.setItem(r, c, item)
        self.history.refresh()
        self._refresh_cards()

    def _decide_removals(self, approve):
        rows = sorted({i.row() for i in self.removal_table.selectedIndexes()})
        ids = [self.removal_table.item(r, 0).data(Qt.UserRole) for r in rows]
        if not ids:
            QMessageBox.information(self, "Removals", "Select one or more songs first.")
            return
        self.decide(ids, approve)

    def decide(self, ids, approve):
        """Remove (approve) or keep the songs a device asked to remove. Either can be undone: removed songs come
        back from the trash and the request waits again; a kept request waits again."""
        from ...core import undo
        decided = [d for d in (self.server.decide_deletion(i, approve) for i in ids) if d]
        if not decided:
            return
        n = plural(len(decided), "song")
        who = decided[0]["device_name"]
        log = undo.log()
        if approve:
            entry = log.trashed(f"Removed {n} {who} asked to remove", [p for d in decided for p in d["trashed"]])
            if entry is None:   # the files were gone already: nothing to bring back, but the decision can be
                entry = log.add("requests", f"Removed {n} {who} asked to remove", [d["id"] for d in decided])
            text = f"{n} moved to the trash"
        else:
            entry = log.add("requests", f"Kept {n} {who} asked to remove", [d["id"] for d in decided])
            text = f"Kept · {who} gets {'it' if len(decided) == 1 else 'them'} back"
        entry["reopen"] = [d["id"] for d in decided]
        log._save()
        self.log.append(f"{'Removed' if approve else 'Kept'} {n} {who} asked to remove.", "ok")
        if approve:
            self.store.reload()
        self._refresh_changes()
        self.win.changed(entry, text)

    def reopen(self, ids):
        """After an undo: the removal requests wait for a decision again."""
        self.server.deletions.reopen(ids)
        self._refresh_changes()
        self._changed("deletions")

    # --- device cards

    def _refresh_cards(self):
        s = self.server
        devices = sorted(s.registry.devices.values(), key=lambda d: d.name.lower())
        waiting = sorted(s.deletions.waiting(), key=lambda i: i["time"])
        for d in devices:
            card = self.cards.get(d.id)
            if card is None:
                card = self.cards[d.id] = DeviceCard(d)
                card.check.connect(self.request_check)
                card.unpair.connect(self.remove)
                card.history.connect(self.show_history)
                card.decide.connect(self.decide)
            card.set(d, s.reports.get(d.id), [it for it in waiting if it["device"] == d.id],
                     s.reports.wants_full(d.id), SETTINGS["device_stale_days"])
        for gone in set(self.cards) - set(s.registry.devices):
            self.cards.pop(gone).deleteLater()
        self._place()

    def _place(self, force=False):
        order = [self.cards[d.id] for d in sorted(self.server.registry.devices.values(),
                                                  key=lambda d: d.name.lower())] + list(self.extra_cards)
        cols = 2 if self.grid_box.width() >= 820 or not self.grid_box.isVisible() else 1
        key = ([id(c) for c in order], cols)
        if key == self._placed and not force:
            return
        self._placed = key
        while self.grid.count():
            self.grid.takeAt(0)
        shown = order or [self.empty]
        for i, card in enumerate(shown):
            self.grid.addWidget(card, i // cols, i % cols)
        self.empty.setVisible(not order)
        for c in range(2):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        QTimer.singleShot(0, self.grid_box, lambda: settle(self.grid_box))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()

    def show_history(self, name):
        """A device's changes, in a window of their own."""
        from .changes import ChangeLog
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Changes from {name}")
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        lay.addWidget(label(f"Changes from {name}", "dialogTitle"))
        log = ChangeLog(lambda: [e for e in self.server.journal.entries() if e.get("device") == name],
                        show_device=False)
        lay.addWidget(log.hide_fetched)
        lay.addWidget(log.table, 1)
        close = button("Close", "ghost")
        close.clicked.connect(dlg.accept)
        lay.addLayout(hbox(None, close))
        log.refresh()
        if not log.table.rowCount():
            lay.insertWidget(1, label("Nothing yet: changes show up here after its first sync.", "muted"))
        dlg.resize(760, 480)
        dlg.exec()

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
                "phone copies and send music to it, without a code.\n\nOnly do this on a network you trust.",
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

    def start(self):
        """Turn the sync server on (for Add a device); returns whether it runs."""
        if not self.server.running:
            self.enabled.setChecked(True)
        return self.server.running

    def pair(self):
        if self.on_add:
            self.on_add()

    def remove(self, dev_id):
        d = self.server.registry.devices.get(dev_id)
        if d is None:
            return
        if QMessageBox.question(self, "Unpair", f"Unpair “{d.name}”? It stops syncing until you add it again.") \
                == QMessageBox.Yes:
            self.server.registry.remove(dev_id)
            self.server.reports.forget(dev_id)
            self.log.append(f"Unpaired {d.name}.", "warn")
            self._refresh()

    def request_check(self, dev_id):
        d = self.server.registry.devices.get(dev_id)
        if d is None:
            return
        self.server.reports.request(dev_id)
        self.log.append(f"{d.name} will check every file at its next sync.")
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
                self, "Make the phone copies again", f"Move {plural(len(bad), 'damaged phone copy', 'damaged phone copies')} "
                "to the trash and convert them again?") != QMessageBox.Yes:
            return
        for p in bad:
            hashes.forget_damage(p)
            if p.exists():
                trash_file(p)

        def job(ctx):
            from ...core import pipeline
            pipeline.run(ctx, SETTINGS, ["convert", "art", "loudness"])

        self.jobs.start("Making phone copies again", job, log=self.log, on_done=lambda _: self._refresh())

    def _show_damage(self):
        hashes = self.server.hashes
        damaged = dict(hashes.damaged) if hashes else {}
        opus_root = Path(SETTINGS.opus).resolve()
        opus = [p for p in damaged if Path(p).is_relative_to(opus_root)]
        lib = [p for p in damaged if p not in opus]
        self.fix_opus.setVisible(bool(opus))
        self.damage_card.setVisible(bool(damaged))
        if not damaged:
            return
        names = ", ".join(Path(p).stem for p in list(damaged)[:4]) + (" …" if len(damaged) > 4 else "")
        self.damage.setText(f"{plural(len(damaged), 'file')} on this PC got damaged on the disk")
        msg = names + ". "
        if lib:
            msg += ("Your devices keep their good copies, and a computer that mirrors the library sends its copy back "
                    "at its next sync. If none has it, restore it from a backup. ")
        if opus:
            msg += "Damaged phone copies can simply be made again."
        self.damage_detail.setText(msg)
        self.damage_card.setToolTip("\n".join(f"{p}: {d.get('error', '')}" for p, d in damaged.items()))

    def _changed(self, what):
        if what == "damaged":
            self.log.append("A file on this PC is damaged, or one was restored.", "warn")
        if what == "inbox":
            self.store.reload()  # new files in the library
        if what in ("library", "log", "deletions"):
            if what == "deletions" and self.server.deletions.waiting():
                self.log.append("A device asks to remove songs: see its card.", "warn")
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
        self._refresh_cards()
        devices = list(s.registry.devices.values())

        items = sorted(s.inbox.list(), key=lambda i: -i.created) if s.inbox else []
        names = {d.id: d.name for d in devices}
        self.inbox.setVisible(bool(items))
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

