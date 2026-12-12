package io.github.tianxibang.musictools

import io.github.tianxibang.musictools.sync.AudioFile
import org.junit.Assert.assertEquals
import org.junit.Test

class AudioFileTest {
    // The same values as the desktop's netsync/audiofile.ogg_crc: both sides must agree on rebuilt pages
    @Test fun oggCrcMatchesTheDesktop() {
        assertEquals(0x89a1897f.toInt(), AudioFile.oggCrc("123456789".toByteArray()))
        val bytes = ByteArray(768) { (it % 256).toByte() }
        assertEquals(0x45cf6e63, AudioFile.oggCrc(bytes))
    }
}
