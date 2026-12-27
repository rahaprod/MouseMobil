# MouseMobile Stage 2 — smoothness pass

This branch builds the latest Stage 2 source archive with a low-latency patch applied during CI.

Changes:
- Windows stream target: 30 FPS, maximum frame width 1920 px, JPEG quality 72.
- Faster resize path and cached JPEG encoder lookup.
- Removes a per-frame JPEG buffer copy.
- Android decodes JPEG frames using RGB_565 and schedules redraw on the next display frame.
- Pointer updates are coalesced to prevent stale mouse-position commands from building up; clicks and key actions remain ordered.
- Fixes a Float/Double mismatch in the Stage 2 pinch-distance helper.

The 30 FPS value is a target, not a measured guarantee. Actual performance must be checked on the target Windows PC and Samsung S25 over the intended Wi-Fi network.