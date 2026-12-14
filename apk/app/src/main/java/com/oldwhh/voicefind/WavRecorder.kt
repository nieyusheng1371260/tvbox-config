package com.oldwhh.voicefind

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder

/** 16kHz 单声道 16bit 录音，输出 WAV 字节（千问可直接吃） */
class WavRecorder {

    private var record: AudioRecord? = null
    private var thread: Thread? = null
    private val chunks = ArrayList<ByteArray>()
    @Volatile private var recording = false

    @SuppressLint("MissingPermission")
    fun start() {
        stop()
        val rate = 16000
        val minBuf = AudioRecord.getMinBufferSize(
            rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT
        )
        val bufSize = maxOf(minBuf, 1024)
        val r = AudioRecord(
            MediaRecorder.AudioSource.MIC, rate,
            AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, bufSize
        )
        r.startRecording()
        record = r
        recording = true
        chunks.clear()
        thread = Thread {
            val buf = ByteArray(2048)
            while (recording) {
                val n = r.read(buf, 0, buf.size)
                if (n > 0) chunks.add(buf.copyOf(n))
            }
        }.also { it.start() }
    }

    fun stop(): ByteArray {
        recording = false
        try { thread?.join(600) } catch (e: Exception) {}
        try { record?.stop() } catch (e: Exception) {}
        try { record?.release() } catch (e: Exception) {}
        record = null
        var total = 0
        for (c in chunks) total += c.size
        val pcm = ByteArray(total)
        var off = 0
        for (c in chunks) {
            System.arraycopy(c, 0, pcm, off, c.size)
            off += c.size
        }
        chunks.clear()
        return encodeWav(pcm, 16000)
    }

    private fun encodeWav(samples: ByteArray, rate: Int): ByteArray {
        val out = ByteArray(44 + samples.size)
        fun le32(off: Int, v: Int) {
            out[off] = (v and 0xff).toByte(); out[off + 1] = ((v shr 8) and 0xff).toByte()
            out[off + 2] = ((v shr 16) and 0xff).toByte(); out[off + 3] = ((v shr 24) and 0xff).toByte()
        }
        fun le16(off: Int, v: Int) {
            out[off] = (v and 0xff).toByte(); out[off + 1] = ((v shr 8) and 0xff).toByte()
        }
        val header = "RIFF"
        for (i in 0 until 4) out[i] = header[i].code.toByte()
        le32(4, 36 + samples.size)
        for (i in 0 until 4) out[8 + i] = "WAVE"[i].code.toByte()
        for (i in 0 until 4) out[12 + i] = "fmt "[i].code.toByte()
        le32(16, 16); le16(20, 1); le16(22, 1)
        le32(24, rate); le32(28, rate * 2); le16(32, 2); le16(34, 16)
        for (i in 0 until 4) out[36 + i] = "data"[i].code.toByte()
        le32(40, samples.size)
        System.arraycopy(samples, 0, out, 44, samples.size)
        return out
    }
}
