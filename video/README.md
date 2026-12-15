# Walkthrough video

`m2c_walkthrough.mp4` (1920x1080, H.264 + AAC, about 26 MB) walks through every page of the workspace with the
bundled FIR filter example, with a spoken voice-over and burned-in captions. `m2c_walkthrough.srt` holds
the same captions as a separate subtitle file.

Palette: Electric Cobalt Blue `#0864E8` and Vibrant Neon Yellow `#F5FF00`, with IBM Plex Sans.

Everything shown is captured from the running application. The figures spoken are those of validation
run #2 and optimization run #2 of the FIR project, and of `docs/examples/RESULTS.md`.

## Rebuilding

1. Start the server (see `docs/INSTALL.md`) with the FIR project converted, validated and optimized.
2. `node capture.mjs` drives a headless Edge or Chrome over the DevTools protocol and saves page
   screenshots to `build/shots`.
3. `python render.py --ffmpeg <path to ffmpeg>` synthesises the narration with Windows speech
   (System.Speech, offline), draws each frame with Pillow and encodes the MP4. Use `--stills` to write
   one still per beat to `build/stills` instead.

The narration and shot list are in `script.py`. Windows only, for the speech step; the ffmpeg used must
have libx264 and an AAC encoder (the script asks for `libvo_aacenc`).
