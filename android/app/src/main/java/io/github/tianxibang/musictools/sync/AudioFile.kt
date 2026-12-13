package io.github.tianxibang.musictools.sync

import io.github.tianxibang.musictools.net.toHex
import java.io.File
import java.io.RandomAccessFile
import java.security.MessageDigest

/**
 * A music file as two parts: the head (tags, cover art, embedded lyrics) and the audio after it. The same
 * rules as the desktop's netsync/audiofile.py, so both compute the same audio fingerprint.
 *
 * Tag-only sync: when only a song's tags changed on the PC, its audio fingerprint is unchanged, and the
 * phone rebuilds the new file from the PC's head and the audio it already has, then checks the result
 * against the file's SHA-256 before using it. Ogg audio pages are fingerprinted without their page number
 * and checksum, since bigger tags can take more pages; a rebuild renumbers them and recomputes the checksums.
 */
object AudioFile {
    private val TAGGED = setOf("flac", "opus", "ogg")

    fun hasHead(f: File) = f.extension.lowercase() in TAGGED

    /** Where the audio starts, or null when unknown. */
    fun headLength(f: File): Long? = RandomAccessFile(f, "r").use { raf ->
        var start = 0L
        val magic = ByteArray(10)
        if (raf.read(magic) < 4) return null
        if (magic[0] == 'I'.code.toByte() && magic[1] == 'D'.code.toByte() && magic[2] == '3'.code.toByte()) {
            val size = ((magic[6].toInt() and 0x7f) shl 21) or ((magic[7].toInt() and 0x7f) shl 14) or
                ((magic[8].toInt() and 0x7f) shl 7) or (magic[9].toInt() and 0x7f)
            start = 10L + size + if (magic[5].toInt() and 0x10 != 0) 10 else 0
            raf.seek(start)
            if (raf.read(magic, 0, 4) < 4) return null
        }
        when (String(magic, 0, 4, Charsets.ISO_8859_1)) {
            "fLaC" -> flacHead(raf, start + 4)
            "OggS" -> oggHead(raf)
            else -> null
        }
    }

    /** End of the last FLAC metadata block, the first one at [first]. */
    private fun flacHead(raf: RandomAccessFile, first: Long): Long? {
        var pos = first
        val h = ByteArray(4)
        while (pos < raf.length()) {
            raf.seek(pos)
            if (raf.read(h) < 4) return null
            val last = h[0].toInt() and 0x80 != 0
            val length = ((h[1].toInt() and 0xff) shl 16) or ((h[2].toInt() and 0xff) shl 8) or (h[3].toInt() and 0xff)
            pos += 4 + length
            if (last) return pos
        }
        return null
    }

    /** End of the page that completes the second packet (OpusTags). */
    private fun oggHead(raf: RandomAccessFile): Long? {
        var pos = 0L
        var packets = 0
        val h = ByteArray(27)
        while (pos < raf.length()) {
            raf.seek(pos)
            if (raf.read(h) < 27 || String(h, 0, 4, Charsets.ISO_8859_1) != "OggS") return null
            val nsegs = h[26].toInt() and 0xff
            val table = ByteArray(nsegs)
            if (raf.read(table) < nsegs) return null
            var body = 0
            for (b in table) {
                val s = b.toInt() and 0xff
                body += s
                if (s < 255) packets++
            }
            pos += 27 + nsegs + body
            if (packets >= 2) return pos
        }
        return null
    }

    /** (start, end) of each Ogg page in [data] from [from] on; throws on a broken page. */
    private fun oggPages(data: ByteArray, from: Int): List<IntRange> {
        val out = mutableListOf<IntRange>()
        var pos = from
        while (pos + 27 <= data.size) {
            if (String(data, pos, 4, Charsets.ISO_8859_1) != "OggS") throw IllegalStateException("broken Ogg page")
            val nsegs = data[pos + 26].toInt() and 0xff
            var end = pos + 27 + nsegs
            for (i in 0 until nsegs) end += data[pos + 27 + i].toInt() and 0xff
            if (end > data.size) throw IllegalStateException("cut-off Ogg page")
            out += pos until end
            pos = end
        }
        return out
    }

    private val CRC = IntArray(256) { i ->
        var r = i shl 24
        repeat(8) { r = if (r and 0x80000000.toInt() != 0) (r shl 1) xor 0x04c11db7 else r shl 1 }
        r
    }

    /** The Ogg page checksum of [page] (whose checksum field is zero). */
    fun oggCrc(page: ByteArray, from: Int = 0, to: Int = page.size): Int {
        var crc = 0
        for (i in from until to) crc = (crc shl 8) xor CRC[((crc ushr 24) xor (page[i].toInt() and 0xff)) and 0xff]
        return crc
    }

    private fun putIntLE(b: ByteArray, at: Int, v: Int) {
        for (k in 0 until 4) b[at + k] = (v ushr (8 * k)).toByte()
    }

    /** (SHA-256 of the whole file, SHA-256 of its audio part or "" when it has none here). */
    fun hashes(f: File): Pair<String, String> {
        val whole = MessageDigest.getInstance("SHA-256")
        val audio = MessageDigest.getInstance("SHA-256")
        val head = if (hasHead(f)) runCatching { headLength(f) }.getOrNull() else null
        if (head != null && f.length() < 64L * 1024 * 1024 && isOgg(f)) {
            val data = f.readBytes()
            whole.update(data)
            return try {
                for (r in oggPages(data, head.toInt())) {
                    val page = data.copyOfRange(r.first, r.last + 1)
                    for (k in 18 until 26) page[k] = 0
                    audio.update(page)
                }
                whole.digest().toHex() to audio.digest().toHex()
            } catch (e: IllegalStateException) {
                whole.digest().toHex() to ""
            }
        }
        f.inputStream().use { input ->
            val buf = ByteArray(1 shl 16)
            var done = 0L
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                whole.update(buf, 0, n)
                if (head != null && done + n > head) {
                    val skip = (head - done).coerceAtLeast(0).toInt()
                    audio.update(buf, skip, n - skip)
                }
                done += n
            }
        }
        return whole.digest().toHex() to if (head != null) audio.digest().toHex() else ""
    }

    private fun isOgg(f: File) = f.inputStream().use { i ->
        val b = ByteArray(4)
        i.read(b) == 4 && String(b, Charsets.ISO_8859_1) == "OggS"
    }

    /**
     * Whether an Ogg file is intact: every page's own checksum is right. The phone's version of the Health
     * check's corruption test (Opus copies are Ogg). Null for other formats, which can't be tested here.
     */
    fun oggIntact(f: File): Boolean? {
        if (!isOgg(f)) return null
        val data = f.readBytes()
        val pages = runCatching { oggPages(data, 0) }.getOrNull() ?: return false
        var end = 0
        for (r in pages) {
            val page = data.copyOfRange(r.first, r.last + 1)
            val crc = ((page[22].toInt() and 0xff) or ((page[23].toInt() and 0xff) shl 8) or
                ((page[24].toInt() and 0xff) shl 16) or ((page[25].toInt() and 0xff) shl 24))
            putIntLE(page, 22, 0)
            if (oggCrc(page) != crc) return false
            end = r.last + 1
        }
        return end == data.size
    }

    /** Write [head] + the audio part of [local] into [out]. Returns (SHA-256 of out, its size). */
    fun rebuild(local: File, head: ByteArray, out: File): Pair<String, Long> {
        val start = headLength(local) ?: throw IllegalStateException("no audio part found")
        val md = MessageDigest.getInstance("SHA-256")
        var size = 0L
        out.outputStream().buffered().use { dst ->
            dst.write(head)
            md.update(head)
            size += head.size
            if (head.size >= 4 && String(head, 0, 4, Charsets.ISO_8859_1) == "OggS") {
                var seq = oggPages(head, 0).size      // audio pages are numbered after the head's
                val data = local.readBytes()
                for (r in oggPages(data, start.toInt())) {
                    val page = data.copyOfRange(r.first, r.last + 1)
                    putIntLE(page, 18, seq++)
                    putIntLE(page, 22, 0)
                    putIntLE(page, 22, oggCrc(page))
                    dst.write(page)
                    md.update(page)
                    size += page.size
                }
            } else {
                local.inputStream().use { input ->
                    var left = start
                    while (left > 0) {
                        val n = input.skip(left)
                        if (n <= 0) throw IllegalStateException("file shorter than its head")
                        left -= n
                    }
                    val buf = ByteArray(1 shl 16)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        dst.write(buf, 0, n)
                        md.update(buf, 0, n)
                        size += n
                    }
                }
            }
        }
        return md.digest().toHex() to size
    }
}
