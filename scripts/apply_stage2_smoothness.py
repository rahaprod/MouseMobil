#!/usr/bin/env python3
"""Apply MouseMobile Stage 2 low-latency optimizations after archive extraction."""
from pathlib import Path

ROOT = Path("MouseMobile")

def replace_once(path: Path, old: str, new: str) -> None:
    source = path.read_text(encoding="utf-8")
    count = source.count(old)
    if count != 1:
        raise SystemExit(f"Patch mismatch in {path}: expected one match, found {count}")
    path.write_text(source.replace(old, new, 1), encoding="utf-8")

net = ROOT / "app/src/main/java/com/mousemobile/app/Net.kt"
replace_once(net,
'''    private val sender = Executors.newSingleThreadExecutor()
''',
'''    private val sender = Executors.newSingleThreadExecutor()
    // Bound high-frequency pointer traffic: don't let stale cursor updates queue up.
    private val pointerLock = Any()
    private var pendingPointer: String? = null
    private var pointerDrainScheduled = false
''')
replace_once(net,
'''    /** Отправка команды в фоне, чтобы не трогать сеть из главного потока. */
    fun send(line: String) {
        val s = ctrl ?: return
        sender.execute {
            try {
                val out = s.getOutputStream()
                out.write((line + "\\n").toByteArray(Charsets.UTF_8))
                out.flush()
            } catch (e: IOException) {
                if (ctrl === s) {
                    disconnect()
                    onLost?.invoke()
                }
            }
        }
    }
''',
'''    private fun writeLine(s: Socket, line: String) {
        try {
            val out = s.getOutputStream()
            out.write((line + "\\n").toByteArray(Charsets.UTF_8))
            out.flush()
        } catch (e: IOException) {
            if (ctrl === s) {
                disconnect()
                onLost?.invoke()
            }
        }
    }

    private fun drainPointer(s: Socket) {
        val command = synchronized(pointerLock) {
            val next = pendingPointer
            pendingPointer = null
            pointerDrainScheduled = false
            next
        }
        if (command != null && ctrl === s) writeLine(s, command)
    }

    /**
     * Pointer traffic is coalesced: ABS keeps only the latest position, while
     * relative MOVE deltas are summed. Clicks and key commands stay ordered.
     */
    fun send(line: String) {
        val s = ctrl ?: return
        if (line.startsWith("ABS ") || line.startsWith("MOVE ")) {
            var scheduleDrain = false
            synchronized(pointerLock) {
                val previous = pendingPointer
                pendingPointer = if (line.startsWith("MOVE ") && previous?.startsWith("MOVE ") == true) {
                    val oldParts = previous.split(' ')
                    val newParts = line.split(' ')
                    if (oldParts.size == 3 && newParts.size == 3) {
                        val dx = (oldParts[1].toLongOrNull() ?: 0L) + (newParts[1].toLongOrNull() ?: 0L)
                        val dy = (oldParts[2].toLongOrNull() ?: 0L) + (newParts[2].toLongOrNull() ?: 0L)
                        "MOVE ${dx.coerceIn(Int.MIN_VALUE.toLong(), Int.MAX_VALUE.toLong())} ${dy.coerceIn(Int.MIN_VALUE.toLong(), Int.MAX_VALUE.toLong())}"
                    } else line
                } else line
                if (!pointerDrainScheduled) {
                    pointerDrainScheduled = true
                    scheduleDrain = true
                }
            }
            if (scheduleDrain) sender.execute { drainPointer(s) }
            return
        }

        // Flush the newest pointer position before a click, key or power action.
        sender.execute {
            val pointer = synchronized(pointerLock) {
                val next = pendingPointer
                pendingPointer = null
                pointerDrainScheduled = false
                next
            }
            if (pointer != null && ctrl === s) writeLine(s, pointer)
            if (ctrl === s) writeLine(s, line)
        }
    }
''')
replace_once(net,
'''    fun disconnect() {
        stopScreen()
        val s = ctrl
''',
'''    fun disconnect() {
        stopScreen()
        synchronized(pointerLock) {
            pendingPointer = null
            pointerDrainScheduled = false
        }
        val s = ctrl
''')
replace_once(net,
'''                    val bmp = BitmapFactory.decodeByteArray(buf, 0, n)
                    if (bmp != null) onFrame(bmp)
''',
'''                    val options = BitmapFactory.Options().apply {
                        // JPEG has no alpha channel; RGB_565 halves frame memory pressure.
                        inPreferredConfig = Bitmap.Config.RGB_565
                        inDither = false
                    }
                    val bmp = BitmapFactory.decodeByteArray(buf, 0, n, options)
                    if (bmp != null) onFrame(bmp)
''')

touch = ROOT / "app/src/main/java/com/mousemobile/app/TouchView.kt"
replace_once(touch,
'''        return sqrt(dx * dx + dy * dy)
''',
'''        return sqrt((dx * dx + dy * dy).toDouble()).toFloat()
''')
replace_once(touch,
'''    fun showFrame(b: Bitmap) {
        frame = b
        postInvalidate()
    }
''',
'''    fun showFrame(b: Bitmap) {
        frame = b
        // Schedule drawing on the next display frame instead of invalidating immediately.
        postInvalidateOnAnimation()
    }
''')

server = ROOT / "pc-server-native/Program.cs"
replace_once(server,
'''    // Full monitor resolution and high JPEG quality preserve fine UI text.
    private const int Fps = 10, MaxWidth = 0, JpegQuality = 90;
''',
'''    // Low-latency balance: cap large desktops at 1920px and target 30 FPS.
    private const int Fps = 30, MaxWidth = 1920, JpegQuality = 72;
    private static readonly ImageCodecInfo JpegCodec = ImageCodecInfo.GetImageEncoders().First(x => x.MimeType == "image/jpeg");
''')
replace_once(server,
'''    private static async Task HandleScreen(TcpClient client, NetworkStream stream, string ip, string deviceId)
    {
        var delay = TimeSpan.FromMilliseconds(1000.0 / Fps);
        while (client.Connected)
        {
            var start = DateTime.UtcNow;
            using var bmp = CaptureScreen();
            using var scaled = ScaleIfNeeded(bmp, MaxWidth);
            using var ms = new MemoryStream();
            SaveJpeg(scaled, ms, JpegQuality);
            var data = ms.ToArray();
            var header = BitConverter.GetBytes(IPAddress.HostToNetworkOrder(data.Length));
            await stream.WriteAsync(header);
            await stream.WriteAsync(data);
            var wait = delay - (DateTime.UtcNow - start);
            if (wait > TimeSpan.Zero) await Task.Delay(wait);
        }
    }
''',
'''    private static async Task HandleScreen(TcpClient client, NetworkStream stream, string ip, string deviceId)
    {
        var framePeriod = TimeSpan.FromSeconds(1.0 / Fps);
        while (client.Connected)
        {
            var started = Stopwatch.GetTimestamp();
            using var bmp = CaptureScreen();
            using var scaled = ScaleIfNeeded(bmp, MaxWidth);
            using var ms = new MemoryStream(256 * 1024);
            SaveJpeg(scaled, ms, JpegQuality);

            // Avoid ToArray(): it copies the complete JPEG into a new allocation per frame.
            if (!ms.TryGetBuffer(out var segment) || segment.Array is null)
                throw new IOException("Не удалось получить буфер кадра");
            var header = BitConverter.GetBytes(IPAddress.HostToNetworkOrder((int)ms.Length));
            await stream.WriteAsync(header);
            await stream.WriteAsync(segment.Array.AsMemory(segment.Offset, (int)ms.Length));

            var elapsed = Stopwatch.GetElapsedTime(started);
            var wait = framePeriod - elapsed;
            if (wait > TimeSpan.Zero) await Task.Delay(wait);
        }
    }
''')
replace_once(server,
'''        g.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
        g.DrawImage(source, 0, 0, maxWidth, height);
''',
'''        g.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighSpeedBilinear;
        g.PixelOffsetMode = System.Drawing.Drawing2D.PixelOffsetMode.HighSpeed;
        g.CompositingQuality = System.Drawing.Drawing2D.CompositingQuality.HighSpeed;
        g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.None;
        g.DrawImage(source, 0, 0, maxWidth, height);
''')
replace_once(server,
'''        var codec = ImageCodecInfo.GetImageEncoders().First(x => x.MimeType == "image/jpeg");
        using var parameters = new EncoderParameters(1);
        parameters.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality);
        image.Save(output, codec, parameters);
''',
'''        using var parameters = new EncoderParameters(1);
        parameters.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality);
        image.Save(output, JpegCodec, parameters);
''')

print("Stage 2 smoothness patch applied successfully.")
