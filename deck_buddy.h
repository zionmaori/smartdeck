// The desk buddy on the idle screen: ribbons of light with a simple face, drawn straight into one RGB565 picture.
// The picture is drawn already turned the way the glass is mounted and goes to the display in ONE copy, past LVGL
// (which would copy it, turn it and copy it again): PSRAM traffic is what limits the frame rate on this board. Everything keeps the brighter colour (no alpha sums), so crossing lines never make blobs.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>

enum HzMood { HZ_CALM, HZ_HOT, HZ_IV, HZ_SLEEP, HZ_HAPPY, HZ_MUSIC, HZ_TIRED, HZ_WORRY, HZ_MORNING, HZ_ALERT, HZ_LISTEN, HZ_MOODS };

struct HzLook { uint32_t c[3]; float r, wave, spike, speed; };   // colours, size, waviness, jaggedness, speed
static const HzLook HZ_LOOK[HZ_MOODS] = {
    {{0xFFD43B, 0xFFB020, 0xFFF08A}, 205, 24, 0, 1.0f},     // calm
    {{0xFF8A1F, 0xFFB020, 0xF97316}, 205, 32, 0, 1.8f},     // PC working hard
    {{0x38BDF8, 0x60A5FA, 0xBAE6FD}, 190, 9, 0, 0.7f},      // interview
    {{0xA5B4FC, 0x6366F1, 0x818CF8}, 130, 7, 0, 0.35f},     // asleep
    {{0xFFE066, 0x4ADE80, 0xFFD43B}, 198, 27, 0, 1.8f},     // happy
    {{0xFFD43B, 0xEC4899, 0xFF9F1C}, 192, 28, 0, 2.0f},     // music
    {{0xE0B040, 0xB98A2E, 0xF3D98A}, 180, 14, 0, 0.5f},     // tired
    {{0xFF3B3B, 0xF87171, 0xB91C1C}, 205, 18, 32, 1.2f},    // worried (door open at night)
    {{0xFFE066, 0xFFB020, 0xFFF6C2}, 208, 28, 0, 1.4f},     // good morning
    {{0xFF3B3B, 0xF87171, 0xB91C1C}, 205, 18, 32, 1.2f},    // something is wrong / connection lost
    {{0x2DD4BF, 0x38E8B0, 0xB8FFF2}, 200, 29, 0, 1.6f},     // listening to you
};

struct HzArt {
  static const int N = 576;                 // the picture is N x N
  uint16_t *px = nullptr, *bg = nullptr;    // bg = black + glow of the current mood
  int mood = -1;
  float r = 60, wave = 0, spike = 0, phase = 0, beat = 0;
  int deg = 0;                              // how the glass is mounted: 0 / 90 / 180 / 270
  void turn(int d) { deg = d; }
  // screen point -> point in the (turned) picture
  inline void at(float x, float y, float &px_, float &py_) const {
    if (deg == 90) { px_ = N - 1 - y; py_ = x; }
    else if (deg == 270) { px_ = y; py_ = N - 1 - x; }
    else if (deg == 180) { px_ = N - 1 - x; py_ = N - 1 - y; }
    else { px_ = x; py_ = y; }
  }

  // Drawn strip by strip: a strip (and the lines in it) fits the 128 KB cache, so the slow PSRAM is read and written in
  // order instead of all over the place. Only 32 x 32 tiles that something was drawn on last time are wiped.
  static const int TILE = 32, TN = N / TILE, RIB = 12, SEG = 144, PILLS = 72, NODES = 6000;
  struct Pill { float x0, y0, x1, y1; };
  struct Work {
    float rx[RIB][SEG + 1], ry[RIB][SEG + 1];
    Pill pill[PILLS];
    uint16_t node[NODES], next[NODES], head[TN];
    uint8_t dirty[TN][TN];
  };
  Work *w = nullptr;
  int pills = 0, nodes = 0, y0_ = 0, y1_ = 0;   // y0_ .. y1_ = the strip being drawn
  uint32_t ink = 0;

  static inline uint16_t rgb(int R, int G, int B) { return (uint16_t) (((R & 0xF8) << 8) | ((G & 0xFC) << 3) | (B >> 3)); }
  // brighter of the two, per channel; k = 0..256
  inline void put(int x, int y, uint32_t c, int k) {
    if ((unsigned) x >= (unsigned) N || y < y0_ || y >= y1_ || k <= 0) return;
    uint16_t &p = px[y * N + x];
    int nr = (int) (((c >> 16) & 255) * k) >> 11, ng = (int) (((c >> 8) & 255) * k) >> 10, nb = (int) ((c & 255) * k) >> 11;
    int pr = p >> 11, pg = (p >> 5) & 63, pb = p & 31;
    p = (uint16_t) ((std::max(nr, pr) << 11) | (std::max(ng, pg) << 5) | std::max(nb, pb));
  }
  // file a shape under every strip it touches + remember the tiles to wipe next time
  void add(int id, float xa, float ya, float xb, float yb, float m) {
    int l = std::max(0, (int) (std::min(xa, xb) - m)) / TILE, r = std::min(N - 1, std::max(0, (int) (std::max(xa, xb) + m))) / TILE;
    int t = std::max(0, (int) (std::min(ya, yb) - m)) / TILE, b = std::min(N - 1, std::max(0, (int) (std::max(ya, yb) + m))) / TILE;
    for (int j = t; j <= b; j++) {
      for (int i = l; i <= r; i++) w->dirty[j][i] = 1;
      if (nodes >= NODES) continue;
      w->node[nodes] = (uint16_t) id; w->next[nodes] = w->head[j]; w->head[j] = (uint16_t) nodes++;
    }
  }
  static inline uint16_t brighter(uint16_t p, uint16_t c) {
    uint32_t r = std::max<uint32_t>(p & 0xF800, c & 0xF800), g = std::max<uint32_t>(p & 0x07E0, c & 0x07E0);
    return (uint16_t) (r | g | std::max<uint32_t>(p & 0x001F, c & 0x001F));
  }
  // what a line looks like across, by distance from its middle in 1/16 px: the colour is ready made, no maths per pixel.
  // look 0 = main ribbon (bright line + soft glow), 1..3 = thin ribbon in colour 0..2
  static const int CUT = 90;
  uint16_t lut[4][CUT];
  int reach16[4];
  void looks(const HzLook &m) {
    for (int l = 0; l < 4; l++) {
      uint32_t c = m.c[l ? l - 1 : 0];
      float half = l ? 0.65f : 1.3f;
      reach16[l] = 0;
      for (int i = 0; i < CUT; i++) {
        float d = (i + 0.5f) / 16, k = (l ? 165 : 250) * std::min(1.0f, std::max(0.0f, half + 0.5f - d));
        if (l == 0) { float q = std::max(0.0f, 1 - d / 5.5f); k = std::max(k, 92 * q * q); }
        lut[l][i] = rgb((int) (((c >> 16) & 255) * k) >> 8, (int) (((c >> 8) & 255) * k) >> 8, (int) ((c & 255) * k) >> 8);
        if (lut[l][i]) reach16[l] = i + 1;
      }
    }
  }
  // one piece of a ribbon: walks the longer axis, whole numbers only (16.16)
  void stroke(float x0, float y0, float x1, float y1, int look) {
    float dx = x1 - x0, dy = y1 - y0;
    bool steep = fabsf(dy) > fabsf(dx);
    if (steep) { std::swap(x0, y0); std::swap(x1, y1); std::swap(dx, dy); }
    if (dx < 0) { std::swap(x0, x1); std::swap(y0, y1); dx = -dx; dy = -dy; }
    if (x0 < 0 || y0 < 0 || y1 < 0) return;
    float g = dx > 0.001f ? dy / dx : 0, cs = 1.0f / sqrtf(1 + g * g);
    int a = (int) x0, a1 = std::min(N - 1, (int) x1), lo = 0, hi = N - 1;
    if (steep) { a = std::max(a, y0_); a1 = std::min(a1, y1_ - 1); } else { lo = y0_; hi = y1_ - 1; }
    int32_t slope = (int32_t) (g * 65536), mid = (int32_t) ((y0 + g * ((float) a - x0)) * 65536);
    int32_t csi = (int32_t) (cs * 4096), wide = (int32_t) (reach16[look] * 4096 / cs);
    const uint16_t *L = lut[look];
    const int n16 = reach16[look];
    for (; a <= a1; a++, mid += slope) {
      int b = std::max(lo, (int) ((mid - wide) >> 16) + 1), e = std::min(hi, (int) ((mid + wide) >> 16));
      int32_t d = (int32_t) (((int64_t) (((int32_t) b << 16) - mid) * csi) >> 12), dd = csi << 4;    // distance, 16.16
      if (steep) {
        for (uint16_t *q = px + a * N + b; b <= e; b++, q++, d += dd) {
          int i = (d < 0 ? -d : d) >> 12;
          if (i < n16) *q = brighter(*q, L[i]);
        }
      } else {
        for (uint16_t *q = px + b * N + a; b <= e; b++, q += N, d += dd) {
          int i = (d < 0 ? -d : d) >> 12;
          if (i < n16) *q = brighter(*q, L[i]);
        }
      }
    }
  }
  // thick stroke with round ends (the face)
  void pill(const Pill &s, float half, uint32_t c) {
    float dx = s.x1 - s.x0, dy = s.y1 - s.y0, l2 = dx * dx + dy * dy, h = half + 1;
    int ya = std::max(y0_, (int) (std::min(s.y0, s.y1) - h)), yb = std::min(y1_ - 1, (int) (std::max(s.y0, s.y1) + h));
    for (int y = ya; y <= yb; y++)
      for (int x = (int) (std::min(s.x0, s.x1) - h); x <= (int) (std::max(s.x0, s.x1) + h); x++) {
        float u = l2 > 0 ? std::min(1.0f, std::max(0.0f, ((x - s.x0) * dx + (y - s.y0) * dy) / l2)) : 0;
        float ex = x - s.x0 - u * dx, ey = y - s.y0 - u * dy, d2 = ex * ex + ey * ey;
        if (d2 >= (half + 0.5f) * (half + 0.5f)) continue;
        if (d2 <= (half - 0.5f) * (half - 0.5f)) { put(x, y, c, 256); continue; }
        put(x, y, c, (int) ((half + 0.5f - sqrtf(d2)) * 256));
      }
  }
  void glow(const HzLook &m) {
    const float R2 = 278.0f * 278.0f;
    uint32_t s = 1;
    for (int y = 0; y < N; y++)
      for (int x = 0; x < N; x++) {
        float d2 = (float) ((x - N / 2) * (x - N / 2) + (y - N / 2) * (y - N / 2)) / R2 * (205.0f * 205.0f) / (m.r * m.r);
        float a = d2 >= 1 ? 0 : (1 - d2) * (1 - d2) * 0.26f;
        s = s * 1664525u + 1013904223u;                      // a little noise: 16-bit colour shows rings without it
        auto ch = [&](int v, int bits) { int n = (int) (v * a * 4); int d = (int) (s >> 24) & ((4 << bits) - 1); return n ? std::min(255, (n + d) >> 2) : 0; };
        bg[y * N + x] = rgb(ch((m.c[0] >> 16) & 255, 3), ch((m.c[0] >> 8) & 255, 2), ch(m.c[0] & 255, 3));
      }
  }
  // face: 0 normal 1 blink 2 wink 3 big smile; talk = mouth moving; dance = bigger moves
  void draw(int m, float dt, int face, bool talk, bool dance) {
    if (px == nullptr || bg == nullptr || w == nullptr) return;
    if (m < 0 || m >= HZ_MOODS) m = 0;
    const HzLook &L = HZ_LOOK[m];
    if (m != mood) { mood = m; glow(L); looks(L); memset(w->dirty, 1, sizeof(w->dirty)); }
    float e = std::min(1.0f, dt * 4);
    r += (L.r - r) * e; wave += (L.wave * (dance ? 1.35f : 1.0f) - wave) * e; spike += (L.spike - spike) * e;
    phase += dt * L.speed * (dance ? 1.6f : 1.0f);
    if (phase > 628.3185f) phase -= 628.3185f;               // 100 turns
    beat += dt * (dance ? 6.0f : 1.3f);
    if (beat > 628.3185f) beat -= 628.3185f;
    static uint8_t wipe[TN][TN];
    memcpy(wipe, w->dirty, sizeof(wipe)); memset(w->dirty, 0, sizeof(w->dirty));
    memset(w->head, 0xFF, sizeof(w->head)); nodes = pills = 0;
    static float T[SEG + 1][8];                              // sin/cos of a, 2a, 3a, 5a: no trigonometry per point
    static bool ready = false;
    if (!ready) {
      ready = true;
      const int mul[4] = {1, 2, 3, 5};
      for (int i = 0; i <= SEG; i++)
        for (int j = 0; j < 4; j++) { float a = 6.2831853f * mul[j] * i / SEG; T[i][j * 2] = sinf(a); T[i][j * 2 + 1] = cosf(a); }
    }
    for (int k = 0; k < RIB; k++) {
      float ph = k * 0.52f;
      float s3 = sinf(phase + ph), c3 = cosf(phase + ph), s2 = sinf(ph * 0.6f - phase), c2 = cosf(ph * 0.6f - phase);
      float s5 = sinf(ph - 2 * phase), c5 = cosf(ph - 2 * phase);
      for (int i = 0; i <= SEG; i++) {
        float a = 6.2831853f * i / SEG;
        const float *t = T[i];
        float rr = r * (0.80f + 0.033f * k) + wave * (t[4] * c3 + t[5] * s3) * (t[3] * c2 - t[2] * s2) +
                   wave * 0.4f * (t[6] * c5 + t[7] * s5);
        if (spike > 0.5f) rr += spike * (fabsf(fmodf(a * 2.8647890f + k * 0.18f + phase * 0.6366198f, 2.0f) - 1) - 0.5f);
        float *X = w->rx[k], *Y = w->ry[k];
        at(N / 2 + rr * t[1], N / 2 + rr * t[0], X[i], Y[i]);
        if (i) add(k * SEG + i - 1, X[i - 1], Y[i - 1], X[i], Y[i], k % 4 == 0 ? 7 : 3);
      }
    }
    pose(m, face, talk, dance);
    for (int t = 0; t < TN; t++) {
      y0_ = t * TILE; y1_ = y0_ + TILE;
      for (int i = 0; i < TN;) {                             // wipe runs of tiles
        if (!wipe[t][i]) { i++; continue; }
        int j = i; while (j < TN && wipe[t][j]) j++;
        for (int y = y0_; y < y1_; y++) memcpy(px + y * N + i * TILE, bg + y * N + i * TILE, sizeof(uint16_t) * (j - i) * TILE);
        i = j;
      }
      for (uint16_t n = w->head[t]; n != 0xFFFF; n = w->next[n]) {
        int id = w->node[n];
        if (id >= RIB * SEG) { pill(w->pill[id - RIB * SEG], 7.5f, ink); continue; }
        int k = id / SEG, i = id % SEG;
        const float *X = w->rx[k], *Y = w->ry[k];
        stroke(X[i], Y[i], X[i + 1], Y[i + 1], k % 4 == 0 ? 0 : 1 + k % 3);
      }
    }
  }
  void pose(int m, int face, bool talk, bool dance) {
    // the face sways a little; it bounces and tilts while dancing
    float amp = m == HZ_SLEEP ? 3 : dance ? 15 : 5;
    float ox = N / 2 + (dance ? 12 * sinf(beat) : 0), oy = N / 2 - 10 + (dance ? -amp * fabsf(cosf(beat)) + amp / 2 : amp * sinf(beat));
    float tilt = dance ? 0.13f * sinf(beat) : 0, ct = cosf(tilt), st = sinf(tilt);
    ink = m == HZ_SLEEP ? 0xC7D2FE : 0xFFFDF0;
    auto ln = [&](float x0, float y0, float x1, float y1) {
      if (pills >= PILLS) return;
      Pill &p = w->pill[pills];
      at(ox + x0 * ct - y0 * st, oy + x0 * st + y0 * ct, p.x0, p.y0);
      at(ox + x1 * ct - y1 * st, oy + x1 * st + y1 * ct, p.x1, p.y1);
      add(RIB * SEG + pills++, p.x0, p.y0, p.x1, p.y1, 9.5f);
    };
    auto bow = [&](float hw, float y, float sag, float skew = 0) {   // mouth line, sag > 0 = smile
      float px0 = -hw, py0 = y;
      for (int i = 1; i <= 10; i++) { float u = i / 10.0f, x = -hw + 2 * hw * u, yy = y + sag * 4 * u * (1 - u) + skew * u; ln(px0, py0, x, yy); px0 = x; py0 = yy; }
    };
    auto ring = [&](float y, float rx, float ry) {
      float lx = rx, ly = y;
      for (int i = 1; i <= 16; i++) { float a = 6.2831853f * i / 16, x = rx * cosf(a), yy = y + ry * sinf(a); ln(lx, ly, x, yy); lx = x; ly = yy; }
    };
    if (m == HZ_SLEEP) { ln(-58, 0, -24, 0); ln(24, 0, 58, 0); bow(16, 40, 0); return; }
    // eyes: two lines
    if (face == 1) { ln(-68, -14, -36, -14); ln(36, -14, 68, -14); }
    else if (m == HZ_IV) { ln(-72, -30, -32, -16); ln(72, -30, 32, -16); }
    else if (m == HZ_ALERT || m == HZ_WORRY) { ln(-66, -40, -38, 4); ln(66, -40, 38, 4); }
    else if (m == HZ_MUSIC) { ln(-72, -6, -52, -26); ln(-52, -26, -32, -6); ln(72, -6, 52, -26); ln(52, -26, 32, -6); }
    else if (m == HZ_TIRED) { ln(-52, -18, -52, 2); ln(52, -18, 52, 2); }
    else { ln(-52, -36, -52, 8); if (face == 2) ln(34, -14, 70, -14); else ln(52, -36, 52, 8); }
    // mouth
    if (talk) { float o = 6 + 13 * fabsf(sinf(beat * 5.3f)) * (0.55f + 0.45f * fabsf(sinf(beat * 2.1f))); ring(56, 26, o); }
    else if (m == HZ_IV) bow(34, 58, 0);
    else if (m == HZ_ALERT || m == HZ_WORRY) bow(44, 74, -22);
    else if (m == HZ_HOT) { float lx = -54, ly = 62; for (int i = 1; i <= 6; i++) { float x = -54 + 18 * i, y = i & 1 ? 48 : 62; ln(lx, ly, x, y); lx = x; ly = y; } }
    else if (m == HZ_MUSIC) ring(58, 15, 14 + 7 * fabsf(sinf(beat)));
    else if (m == HZ_TIRED) bow(28, 56, 4);
    else if (m == HZ_HAPPY || m == HZ_MORNING || face == 3) { for (int i = 0; i < 4; i++) bow(58 - i * 9, 38 + i * 2, 42 - i * 11); ln(-58, 38, 58, 38); }
    else if (face == 2) bow(50, 54, 22, -14);
    else bow(50, 48, 24);
  }
};

// The small one that peeks over the tiles on the home screen. Transparent (ARGB8888) and an ordinary LVGL canvas, so
// pop-ups cover him and every theme shines through. W x H is about a thirtieth of the big one.
struct HzPeek {
  static const int W = 128, H = 104;
  uint8_t c[H][W][4];                        // r g b (black behind) + how solid
  float phase = 0, beat = 0, r = 50, spike = 0;

  void dab(int x, int y, uint32_t col, float k) {
    if ((unsigned) x >= (unsigned) W || (unsigned) y >= (unsigned) H || k <= 0) return;
    if (k > 1) k = 1;
    uint8_t *p = c[y][x];
    p[0] = std::max<uint8_t>(p[0], (uint8_t) (((col >> 16) & 255) * k));
    p[1] = std::max<uint8_t>(p[1], (uint8_t) (((col >> 8) & 255) * k));
    p[2] = std::max<uint8_t>(p[2], (uint8_t) ((col & 255) * k));
    p[3] = std::max<uint8_t>(p[3], (uint8_t) (255 * k));
  }
  void line(float x0, float y0, float x1, float y1, float half, uint32_t col, float k) {
    float dx = x1 - x0, dy = y1 - y0, l2 = dx * dx + dy * dy, h = half + 1;
    int ya = std::max(0, (int) (std::min(y0, y1) - h)), yb = std::min(H - 1, (int) (std::max(y0, y1) + h));
    int xa = std::max(0, (int) (std::min(x0, x1) - h)), xb = std::min(W - 1, (int) (std::max(x0, x1) + h));
    for (int y = ya; y <= yb; y++)
      for (int x = xa; x <= xb; x++) {
        float u = l2 > 0 ? std::min(1.0f, std::max(0.0f, ((x - x0) * dx + (y - y0) * dy) / l2)) : 0;
        float ex = x - x0 - u * dx, ey = y - y0 - u * dy, d2 = ex * ex + ey * ey;
        if (d2 < (half + 0.5f) * (half + 0.5f)) dab(x, y, col, (half + 0.5f - sqrtf(d2)) * k);
      }
  }
  // up: 0 = only the eyes show, 1 = popped up; look: -1 .. 1
  void draw(uint32_t *out, int m, float dt, float up, float look, bool blink, bool dance) {
    if (m < 0 || m >= HZ_MOODS) m = 0;
    const HzLook &L = HZ_LOOK[m];
    phase = fmodf(phase + dt * L.speed, 628.3185f);
    beat = fmodf(beat + dt * (dance ? 6.5f : 1.6f), 628.3185f);
    spike += ((L.spike > 0 ? 7.0f : 0.0f) - spike) * std::min(1.0f, dt * 5);
    memset(c, 0, sizeof(c));
    float cx = W / 2 + (dance ? 3 * sinf(beat) : 0), cy = 92 - 30 * up + (dance ? -3 * fabsf(cosf(beat)) : 1.5f * sinf(beat));
    float tilt = dance ? 0.14f * sinf(beat) : 0, ct = cosf(tilt), st = sinf(tilt);
    // dim inside with a little glow
    for (int y = 0; y < H; y++)
      for (int x = 0; x < W; x++) {
        float d2 = (x - cx) * (x - cx) + (y - cy) * (y - cy);
        if (d2 >= 44 * 44) continue;
        float q = 1 - d2 / (44 * 44);
        dab(x, y, L.c[0], 0.17f * q);
        c[y][x][3] = std::max<uint8_t>(c[y][x][3], (uint8_t) (std::min(1.0f, q * 5) * 170));
      }
    for (int k = 0; k < 7; k++) {
      float qx = 0, qy = 0;
      for (int i = 0; i <= 72; i++) {
        float a = 6.2831853f * i / 72, rr = r * (0.86f + 0.045f * k) + 5 * sinf(3 * a + phase + k * 0.6f) * cosf(2 * a - phase + k * 0.4f);
        if (spike > 0.3f) rr += spike * (fabsf(fmodf(a * 2.8647890f + k * 0.2f, 2.0f) - 1) - 0.5f);
        float x = cx + rr * cosf(a), y = cy + rr * sinf(a);
        if (i && std::min(y, qy) < H + 2) line(qx, qy, x, y, k % 3 == 0 ? 1.0f : 0.3f, L.c[k % 3], k % 3 == 0 ? 1.0f : 0.75f);
        qx = x; qy = y;
      }
    }
    uint32_t ink = m == HZ_SLEEP ? 0xC7D2FE : 0xFFFDF0;
    float e = look * 8;
    auto ln = [&](float x0, float y0, float x1, float y1) {
      x0 += e; x1 += e;
      line(cx + x0 * ct - y0 * st, cy + x0 * st + y0 * ct, cx + x1 * ct - y1 * st, cy + x1 * st + y1 * ct, 2.6f, ink, 1);
    };
    auto bow = [&](float hw, float y, float sag) {
      float px = -hw, py = y;
      for (int i = 1; i <= 8; i++) { float u = i / 8.0f, x = -hw + 2 * hw * u, yy = y + sag * 4 * u * (1 - u); ln(px, py, x, yy); px = x; py = yy; }
    };
    if (m == HZ_SLEEP || blink) { ln(-20, -9, -10, -9); ln(10, -9, 20, -9); }
    else if (m == HZ_IV) { ln(-22, -13, -9, -8); ln(22, -13, 9, -8); }
    else if (m == HZ_ALERT || m == HZ_WORRY) { ln(-20, -16, -11, -2); ln(20, -16, 11, -2); }
    else if (m == HZ_MUSIC) { ln(-22, -6, -16, -13); ln(-16, -13, -10, -6); ln(22, -6, 16, -13); ln(16, -13, 10, -6); }
    else { ln(-15, -16, -15, m == HZ_TIRED ? -9 : -2); ln(15, -16, 15, m == HZ_TIRED ? -9 : -2); }
    if (m == HZ_ALERT || m == HZ_WORRY) bow(14, 24, -8);
    else if (m == HZ_IV || m == HZ_SLEEP) bow(9, 20, 0);
    else bow(15, 16, 8);
    for (int y = 0; y < H; y++)
      for (int x = 0; x < W; x++) {
        const uint8_t *p = c[y][x];
        uint32_t A = p[3];
        if (!A) { out[y * W + x] = 0; continue; }
        auto un = [&](uint32_t v) { return std::min<uint32_t>(255, v * 255 / A); };
        out[y * W + x] = A << 24 | un(p[0]) << 16 | un(p[1]) << 8 | un(p[2]);
      }
  }
};
