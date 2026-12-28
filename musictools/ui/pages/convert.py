from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QSpinBox, QComboBox

from ...core import convert, undo
from ...core.util import SETTINGS, plural, trash
from ..main_window import Page
from ..review import review
from ..widgets import Card, FormGrid, LogPanel, button, hbox, label


class ConvertPage(Page):
    title = "Phone copies"
    subtitle = "Make the small copies of your songs that go on the phone (Opus). Upkeep does this by itself; songs that have one already are skipped."
    icon = "convert"
    def __init__(self, win):
        super().__init__(win)
        card = Card("Encoder", icon="convert")
        form = FormGrid()
        self.paths = label("", wrap=True)
        form.add("Folders", self.paths, "Change these on the Settings page.")
        self.bitrate = QComboBox()
        self.bitrate.setEditable(True)
        for b in (64, 96, 128, 160, 192, 256):
            self.bitrate.addItem(f"{b} kbps", b)
        self.bitrate.setCurrentText(f"{SETTINGS['bitrate']} kbps")
        self.bitrate.setFixedWidth(140)
        self.bitrate.currentTextChanged.connect(self._save)
        form.add("Bitrate", self.bitrate, "128 kbps Opus is transparent for most people; 96 saves space.")
        self.jobs_spin = QSpinBox()
        self.jobs_spin.setRange(1, 128)
        self.jobs_spin.setValue(SETTINGS["jobs"])
        self.jobs_spin.setFixedWidth(140)
        self.jobs_spin.valueChanged.connect(self._save)
        form.add("Parallel jobs", self.jobs_spin)
        self.encoder = label("")
        form.add("Encoder", self.encoder)
        card.add(form)

        self.go = button("Convert", "primary", "play")
        self.go.clicked.connect(self.run)
        self.prune = button("Clean up leftover copies…", icon="trash",
                            tip="Phone copies whose song was deleted or renamed, or that are made differently now. "
                                "Shows them all before anything goes.")
        self.prune.clicked.connect(self.find_orphans)
        self.lock(self.go, self.prune)
        card.add(hbox(self.go, self.prune, None))
        self.add(card)

        self.log = LogPanel(self.jobs, 260)
        self.add(self.log, 1)
        self.on_show()

    def on_show(self):
        self.paths.setText(f"{SETTINGS['library']}  →  {SETTINGS['opus']}")
        kind, exe = convert.encoder()
        if kind == "opusenc":
            self.encoder.setText(f"<span style='color:#34d399'>●</span>&nbsp; opusenc &nbsp;<span style='color:#8a91a3'>{exe}</span>")
        elif kind == "ffmpeg":
            self.encoder.setText(f"<span style='color:#fbbf24'>●</span>&nbsp; ffmpeg &nbsp;<span style='color:#8a91a3'>"
                                 f"(opusenc not found — works fine, opus-tools is slightly better)</span>")
        else:
            self.encoder.setText("<span style='color:#f87171'>●</span>&nbsp; No encoder found — install opus-tools or ffmpeg")

    def load_settings(self):
        """Show values changed on the Settings page."""
        with QSignalBlocker(self.bitrate), QSignalBlocker(self.jobs_spin):
            self.bitrate.setCurrentText(f"{SETTINGS['bitrate']} kbps")
            self.jobs_spin.setValue(SETTINGS["jobs"])

    def _save(self):
        try:
            SETTINGS["bitrate"] = int(self.bitrate.currentText().split()[0])
        except (ValueError, IndexError):
            pass
        SETTINGS["jobs"] = self.jobs_spin.value()
        SETTINGS.save()

    def run(self):
        self._save()
        self.jobs.start("Converting", convert.convert, SETTINGS.library, SETTINGS.opus, SETTINGS["bitrate"],
                        SETTINGS["jobs"], False, log=self.log, on_done=lambda _: self.store.reload())

    def find_orphans(self):
        opus = SETTINGS.opus

        def found(orphans):
            if not orphans:
                self.win.changed(None, "No leftover phone copies")
                return
            chosen = review(self, "Leftover phone copies",
                            "These files in the phone copies folder have no song in the library any more (it was "
                            "removed or renamed), or the song is copied differently now. They go to the trash; "
                            "your phone drops them at its next sync.",
                            ["File"], [((o.relative_to(opus).as_posix(),), o) for o in orphans],
                            "Move to the trash:", danger=True)
            if not chosen:
                return

            def job(ctx):
                gone = []
                for i, o in enumerate(chosen, 1):
                    ctx.check()
                    if not o.exists() or trash(o):
                        gone.append(o)
                    else:
                        ctx.log(f"  Couldn't move to the trash: {o}", "error")
                    ctx.progress(i, len(chosen))
                ctx.log(f"Moved {plural(len(gone), 'leftover copy', 'leftover copies')} to the trash.", "ok")
                return gone

            def done(gone):
                if gone:
                    self.win.changed(undo.log().trashed(
                        f"Moved {plural(len(gone), 'leftover phone copy', 'leftover phone copies')} to the trash",
                        gone))

            self.jobs.start("Cleaning up leftover copies", job, log=self.log, on_done=done)

        self.jobs.start("Finding leftover copies", convert.find_orphans, SETTINGS.library, opus, log=self.log,
                        on_done=found)
