"""The one-click pipeline: convert → cover art → loudness → playlists → sync."""

import time

from . import art, convert, library, loudness, playlists, sync
from .util import plural

STEPS = [
    ("convert", "Make phone copies of new songs"),
    ("art", "Copy covers into the phone copies"),
    ("loudness", "Level the volume"),
    ("playlists", "Update the playlists for the phone"),
    ("sync", "Sync the phone (over a cable, without the app)"),
]


def run(ctx, settings, steps):
    lib, opus = settings.library, settings.opus
    if not lib.is_dir():
        ctx.log(f"Library folder '{lib}' not found. Set it in Settings.", "error")
        return
    tracks = None

    def section(title):
        ctx.log("")
        ctx.log(f"━━ {title}", "head")

    if "convert" in steps:
        section("Convert")
        convert.convert(ctx, lib, opus, settings["bitrate"], settings["jobs"])
    if "art" in steps or "loudness" in steps:
        tracks = library.scan(lib, ctx)
    if "art" in steps:
        section("Cover art")
        art.copy_to_opus(ctx, tracks, lib, opus)
    if "loudness" in steps:
        section("Loudness")
        loudness.tag_library(ctx, tracks, lib, opus, jobs=settings["jobs"])
    if "playlists" in steps:
        section("Playlists")
        playlists.export(ctx, lib, opus)
    if "sync" in steps and settings["phone_mode"] == "app":
        section("Sync to phone")
        ctx.log("The phone app syncs by itself: it picks up the new phone copies on its next sync.", "ok")
    elif "sync" in steps:
        section("Sync to phone")
        if not any(d.ready for d in sync.devices()):
            ctx.log("No phone connected: the sync waits until one is.", "warn")
        else:
            plan = sync.make_plan(ctx, opus, settings["remote"], settings["keep"], settings["serial"])
            if plan is None:
                pass
            elif not plan.to_copy and not plan.to_delete:
                ctx.log("Phone is already up to date.", "ok")
                settings["last_sync"] = time.time()
            else:
                policy = settings["sync_confirm"]
                need_ask = policy == "always" or (policy == "deleting" and plan.to_delete)
                msg = f"Copy {plural(len(plan.to_copy), 'file')} to the phone"
                msg += f" and delete {plural(len(plan.to_delete), 'file')} from it?" if plan.to_delete else "?"
                if need_ask and not ctx.ask("Sync to phone", msg):
                    ctx.log("Sync skipped.", "warn")
                elif sync.execute(ctx, plan):
                    settings["last_sync"] = time.time()
            settings.save()
    ctx.log("")
    ctx.log("All done.", "ok")
