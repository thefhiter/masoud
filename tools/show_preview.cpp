// PC preview of firmware/masoud_esp32/show.h, the screen show the ESP32 runs.
//
//   python -m ziglang cc -x c++ -std=c++17 -O2 -fno-exceptions -fno-rtti -fno-threadsafe-statics
//       -DSHOW_PREVIEW -Itools -Itools/shim tools/show_preview.cpp -o show_preview.exe
//   show_preview.exe out_dir [--quiet] [--lyrics]   (--quiet: no music; --lyrics: made-up karaoke lines)
//
// Runs the whole loop of scenes at 30 fps and writes out_dir/frames.raw:
// every 3rd frame (10 fps) as 160x128 RGB565, plus out_dir/index.txt with
// the scene name of each frame. tools/show_sheet.py turns it into pictures.
#include "../firmware/masoud_esp32/show.h"

int main(int argc, char **argv) {
  if (argc < 2) { fprintf(stderr, "usage: show_preview out_dir [--quiet]\n"); return 1; }
  if (argc > 2 && !strcmp(argv[2], "--quiet")) previewMusic = false;   // --lyrics: karaoke lines too
  char path[512];
  snprintf(path, sizeof path, "%s/frames.raw", argv[1]);
  FILE *raw = fopen(path, "wb");
  snprintf(path, sizeof path, "%s/index.txt", argv[1]);
  FILE *idx = fopen(path, "w");
  if (!raw || !idx) { fprintf(stderr, "cannot write to %s\n", argv[1]); return 1; }
  emo::Face face;
  face.setAuto(false);             // as the sketch does when the show starts
  if (!show::begin()) return 1;
  float total = 0;
  for (int s = 0; s < show::SCENES; s++) total += show::LEN[s];
  int frames = (int)(total * 30) + 30, kept = 0;
  // Kinetic lyrics check with made-up lines (--lyrics): a line every 3 s, a word every 0.33 s,
  // lengths from 1 to 8 words so every layout shows up.
  static const char *LINES[] = {"Masoud sings along", "every word lands right on the beat", "kol nhar mas3oud!",
                                "tiny screen, big heart", "OH", "dance with me under the desk lamp tonight",
                                "BUT", "lucky, lucky me"};
  const int NL = sizeof LINES / sizeof LINES[0];
  bool lyrics = argc > 2 && !strcmp(argv[argc - 1], "--lyrics");
  for (int f = 0; f < frames; f++) {
    previewMs += 33;
    if (lyrics && f % 90 == 0) show::cue('L', LINES[f / 90 % NL]);
    if (lyrics && f % 90 % 10 == 0) { char n[4]; snprintf(n, sizeof n, "%d", f % 90 / 10 + 1); show::cue('W', n); }
    show::frame(1 / 30.0f, face);
    if (f % 3) continue;
    fwrite(show::fb, 2, show::N, raw);
    fprintf(idx, "%s %.2f\n", show::sceneName(), show::sceneT);
    kept++;
  }
  fclose(raw); fclose(idx);
  printf("%d frames (%.0f s of show), %u beats\n", kept, total, (unsigned)show::F.beats);
  return 0;
}
