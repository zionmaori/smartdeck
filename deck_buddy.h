// The desk buddy on the idle screen: ribbons of light with a simple face, drawn straight into one RGB565 picture.
// The picture is drawn already turned the way the glass is mounted and goes to the display in ONE copy, past LVGL
// (which would copy it, turn it and copy it again): PSRAM traffic is what limits the frame rate on this board. Everything keeps the brighter colour (no alpha sums), so crossing lines never make blobs.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>

enum HzMood { HZ_CALM, HZ_HOT, HZ_IV, HZ_SLEEP, HZ_HAPPY, HZ_MUSIC, HZ_TIRED, HZ_WORRY, HZ_MORNING, HZ_ALERT, HZ_MOODS };

struct HzLook { uint32_t c[3]; float r, wave, spike, speed; };   // colours, size, waviness, jaggedness, speed
static const HzLook HZ_LOOK[HZ_MOODS] = {
    {{0xFFD43B, 0xFFB020, 0xFFF08A}, 205, 24, 0, 1.0f},     // calm
    {{0xFF8A1F, 0xFFB020, 0xF97316}, 205, 32, 0, 1.8f},     // PC working hard
    {{0x38BDF8, 0x60A5FA, 0xBAE6FD}, 190, 9, 0, 0.7f},      // interview
    {{0xA5B4FC, 0x6366F1, 0x818CF8}, 130, 7, 0, 0.35f},     // asleep
    {{0xFFE066, 0x4ADE80, 0xFFD43B}, 205, 32, 0, 1.8f},     // happy
    {{0xFFD43B, 0xEC4899, 0xFF9F1C}, 200, 38, 0, 2.0f},     // music
    {{0xE0B040, 0xB98A2E, 0xF3D98A}, 180, 14, 0, 0.5f},     // tired
    {{0xFF3B3B, 0xF87171, 0xB91C1C}, 205, 18, 32, 1.2f},    // worried (door open at night)
    {{0xFFE066, 0xFFB020, 0xFFF6C2}, 208, 28, 0, 1.4f},     // good morning
    {{0xFF3B3B, 0xF87171, 0xB91C1C}, 205, 18, 32, 1.2f},    // something is wrong / connection lost
};

struct HzArt {
  static const int N = 576;                 // the picture is N x N
  uint16_t *px = nullptr, *bg = nullptr;    // bg = black + glow of the current mood
  int mood = -1;
  float r = 60, wave = 0, spike = 0, phase = 0, beat = 0;
  int o0 = 0, ox_ = 1, oy_ = N;            // where screen pixel (x, y) is in the picture
  void turn(int deg) {
    if (deg == 90) { o0 = N - 1; ox_ = N; oy_ = -1; }
    else if (deg == 270) { o0 = (N - 1) * N; ox_ = -N; oy_ = 1; }
    else if (deg == 180) { o0 = N * N - 1; ox_ = -1; oy_ = -N; }
    else { o0 = 0; ox_ = 1; oy_ = N; }
  }

  static inline uint16_t rgb(int R, int G, int B) { return (uint16_t) (((R & 0xF8) << 8) | ((G & 0xFC) << 3) | (B >> 3)); }
  // brighter of the two, per channel; k = 0..256
  inline void put(int x, int y, uint32_t c, int k) {
    if ((unsigned) x >= (unsigned) N || (unsigned) y >= (unsigned) N || k <= 0) return;
    uint16_t &p = px[o0 + x * ox_ + y * oy_];
    int nr = (int) (((c >> 16) & 255) * k) >> 11, ng = (int) (((c >> 8) & 255) * k) >> 10, nb = (int) ((c & 255) * k) >> 11;
    int pr = p >> 11, pg = (p >> 5) & 63, pb = p & 31;
    p = (uint16_t) ((std::max(nr, pr) << 11) | (std::max(ng, pg) << 5) | std::max(nb, pb));
  }
  // thin stroke: walks the longer axis; half = half width, soft = fades out to the edge (glow)
  void stroke(float x0, float y0, float x1, float y1, float half, uint32_t c, int k, bool soft) {
    float dx = x1 - x0, dy = y1 - y0;
    bool steep = fabsf(dy) > fabsf(dx);
    if (steep) { std::swap(x0, y0); std::swap(x1, y1); std::swap(dx, dy); }
    if (dx < 0) { std::swap(x0, x1); std::swap(y0, y1); dx = -dx; dy = -dy; }
    float g = dx > 0.001f ? dy / dx : 0, cs = 1.0f / sqrtf(1 + g * g), reach = (half + 0.5f) / cs;
    for (int a = (int) floorf(x0); a <= (int) x1; a++) {
      float mid = y0 + g * ((float) a - x0);
      for (int b = (int) ceilf(mid - reach), e = (int) floorf(mid + reach); b <= e; b++) {
        float d = fabsf((float) b - mid) * cs;
        float q = soft ? 1 - d / (half + 0.5f) : half + 0.5f - d;
        if (q <= 0) continue;
        int kk = q >= 1 ? k : (int) (k * (soft ? q * q : q));
        if (steep) put(b, a, c, kk); else put(a, b, c, kk);
      }
    }
  }
  // thick stroke with round ends (the face)
  void pill(float x0, float y0, float x1, float y1, float half, uint32_t c) {
    float dx = x1 - x0, dy = y1 - y0, l2 = dx * dx + dy * dy, h = half + 1;
    for (int y = (int) (std::min(y0, y1) - h); y <= (int) (std::max(y0, y1) + h); y++)
      for (int x = (int) (std::min(x0, x1) - h); x <= (int) (std::max(x0, x1) + h); x++) {
        float u = l2 > 0 ? std::min(1.0f, std::max(0.0f, ((x - x0) * dx + (y - y0) * dy) / l2)) : 0;
        float ex = x - x0 - u * dx, ey = y - y0 - u * dy, q = half + 0.5f - sqrtf(ex * ex + ey * ey);
        if (q > 0) put(x, y, c, q >= 1 ? 256 : (int) (q * 256));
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
    if (px == nullptr || bg == nullptr) return;
    if (m < 0 || m >= HZ_MOODS) m = 0;
    const HzLook &L = HZ_LOOK[m];
    if (m != mood) { mood = m; glow(L); }
    float e = std::min(1.0f, dt * 4);
    r += (L.r - r) * e; wave += (L.wave * (dance ? 1.35f : 1.0f) - wave) * e; spike += (L.spike - spike) * e;
    phase += dt * L.speed * (dance ? 1.6f : 1.0f);
    if (phase > 628.3185f) phase -= 628.3185f;               // 100 turns
    beat += dt * (dance ? 6.0f : 1.3f);
    if (beat > 628.3185f) beat -= 628.3185f;
    memcpy(px, bg, sizeof(uint16_t) * N * N);
    const int RIB = 12, SEG = 144;
    static float T[SEG + 1][8];                              // sin/cos of a, 2a, 3a, 5a: no trigonometry per point
    static bool ready = false;
    if (!ready) {
      ready = true;
      const int mul[4] = {1, 2, 3, 5};
      for (int i = 0; i <= SEG; i++)
        for (int j = 0; j < 4; j++) { float a = 6.2831853f * mul[j] * i / SEG; T[i][j * 2] = sinf(a); T[i][j * 2 + 1] = cosf(a); }
    }
    for (int k = 0; k < RIB; k++) {
      float ph = k * 0.52f, qx = 0, qy = 0;
      bool main = k % 4 == 0;
      uint32_t c = L.c[k % 3];
      if (main) c = L.c[0];
      float s3 = sinf(phase + ph), c3 = cosf(phase + ph), s2 = sinf(ph * 0.6f - phase), c2 = cosf(ph * 0.6f - phase);
      float s5 = sinf(ph - 2 * phase), c5 = cosf(ph - 2 * phase);
      for (int i = 0; i <= SEG; i++) {
        float a = 6.2831853f * i / SEG;
        const float *t = T[i];
        float rr = r * (0.80f + 0.033f * k) + wave * (t[4] * c3 + t[5] * s3) * (t[3] * c2 - t[2] * s2) +
                   wave * 0.4f * (t[6] * c5 + t[7] * s5);
        if (spike > 0.5f) rr += spike * (fabsf(fmodf(a * 2.8647890f + k * 0.18f + phase * 0.6366198f, 2.0f) - 1) - 0.5f);
        float x = N / 2 + rr * t[1], y = N / 2 + rr * t[0];
        if (i) {
          if (main) stroke(qx, qy, x, y, 5.0f, c, 92, true);
          stroke(qx, qy, x, y, main ? 1.3f : 0.65f, c, main ? 250 : 165, false);
        }
        qx = x; qy = y;
      }
    }
    // the face sways a little; it bounces and tilts while dancing
    float amp = m == HZ_SLEEP ? 3 : dance ? 15 : 5;
    float ox = N / 2 + (dance ? 12 * sinf(beat) : 0), oy = N / 2 - 10 + (dance ? -amp * fabsf(cosf(beat)) + amp / 2 : amp * sinf(beat));
    float tilt = dance ? 0.13f * sinf(beat) : 0, ct = cosf(tilt), st = sinf(tilt);
    uint32_t ink = m == HZ_SLEEP ? 0xC7D2FE : 0xFFFDF0;
    auto ln = [&](float x0, float y0, float x1, float y1) {
      pill(ox + x0 * ct - y0 * st, oy + x0 * st + y0 * ct, ox + x1 * ct - y1 * st, oy + x1 * st + y1 * ct, 7.5f, ink);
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
