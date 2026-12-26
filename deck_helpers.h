#pragma once
// Helpers used by the generated SmartDeck LVGL config.
#include <string>
#include <vector>
#include <cstdint>
#include <cstdio>
#include <cmath>
#include <cstdlib>
#include <algorithm>

// States that count as "active" (tile lit up)
static inline bool deck_active(const std::string &s) {
  return s == "on" || s == "open" || s == "opening" || s == "playing" || s == "unlocked" || s == "home" ||
         s == "heat" || s == "cool" || s == "heat_cool" || s == "auto" || s == "dry" || s == "fan_only" ||
         s == "cleaning" || s == "armed_home" || s == "armed_away" || s == "armed_night";
}

static inline bool deck_unavailable(const std::string &s) { return s == "unavailable" || s == "unknown" || s.empty(); }

// "heat_cool" -> "Heat cool"
static inline std::string deck_pretty(const std::string &s) {
  if (s == "unavailable") return "Unavailable";
  if (s == "unknown" || s.empty()) return "--";
  std::string out = s;
  for (auto &c : out)
    if (c == '_') c = ' ';
  if (out[0] >= 'a' && out[0] <= 'z') out[0] = out[0] - 'a' + 'A';
  return out;
}

// Numeric sensor value: round to 1 decimal, drop trailing ".0"
static inline std::string deck_number(const std::string &s, const char *unit) {
  if (deck_unavailable(s)) return deck_pretty(s);
  char *end = nullptr;
  double v = strtod(s.c_str(), &end);
  if (end == s.c_str()) return deck_pretty(s) + unit;
  char buf[32];
  if (std::fabs(v - std::round(v)) < 0.05)
    snprintf(buf, sizeof(buf), "%.0f%s", v, unit);
  else
    snprintf(buf, sizeof(buf), "%.1f%s", v, unit);
  return buf;
}

// ---------------------------------------------------------------------------
// Minimal visual reordering for Hebrew (LVGL here is built without BiDi).
// Hebrew-first strings (RTL base): the whole string is reversed by code point
// and then every left-to-right run (Latin letters / digits) is flipped back,
// which is right for typical labels like "סלון 2" or "מזגן Living".
// Latin-first strings (LTR base) only get their Hebrew runs flipped.
// ---------------------------------------------------------------------------
static inline void deck_utf8_decode(const std::string &s, std::vector<uint32_t> &out) {
  for (size_t i = 0; i < s.size();) {
    uint8_t c = s[i];
    uint32_t cp;
    int n;
    if (c < 0x80) { cp = c; n = 1; }
    else if ((c >> 5) == 6) { cp = c & 0x1F; n = 2; }
    else if ((c >> 4) == 14) { cp = c & 0x0F; n = 3; }
    else { cp = c & 0x07; n = 4; }
    for (int k = 1; k < n && i + k < s.size(); k++) cp = (cp << 6) | (s[i + k] & 0x3F);
    out.push_back(cp);
    i += n;
  }
}

static inline void deck_utf8_encode(uint32_t cp, std::string &out) {
  if (cp < 0x80) out += (char) cp;
  else if (cp < 0x800) { out += (char) (0xC0 | (cp >> 6)); out += (char) (0x80 | (cp & 0x3F)); }
  else if (cp < 0x10000) {
    out += (char) (0xE0 | (cp >> 12)); out += (char) (0x80 | ((cp >> 6) & 0x3F)); out += (char) (0x80 | (cp & 0x3F));
  } else {
    out += (char) (0xF0 | (cp >> 18)); out += (char) (0x80 | ((cp >> 12) & 0x3F));
    out += (char) (0x80 | ((cp >> 6) & 0x3F)); out += (char) (0x80 | (cp & 0x3F));
  }
}

static inline bool deck_is_ltr(uint32_t cp) {
  return (cp >= '0' && cp <= '9') || (cp >= 'A' && cp <= 'Z') || (cp >= 'a' && cp <= 'z') || cp == '.' ||
         cp == ':' || cp == '%' || cp == 0xB0 || (cp >= 0xC0 && cp < 0x0590);
}

// base: which way the whole text runs (-1 = by its first letter, 0 = left to right, 1 = right to left)
static inline std::string deck_bidi(const std::string &s, int base = -1) {
  std::vector<uint32_t> cps;
  deck_utf8_decode(s, cps);
  bool rtl = false;
  for (auto cp : cps)
    if (cp >= 0x0590 && cp <= 0x05FF) { rtl = true; break; }
  if (!rtl) return s;
  auto is_heb = [](uint32_t cp) { return cp >= 0x0590 && cp <= 0x05FF; };
  auto is_latin = [](uint32_t cp) { return (cp >= 'A' && cp <= 'Z') || (cp >= 'a' && cp <= 'z'); };
  bool ltr_base = false;
  for (auto cp : cps) {
    if (is_heb(cp)) break;
    if (is_latin(cp)) { ltr_base = true; break; }
  }
  if (base >= 0) ltr_base = base == 0;
  if (ltr_base) {
    // keep logical order, only flip each Hebrew run (spaces inside a run included)
    for (size_t i = 0; i < cps.size();) {
      if (!is_heb(cps[i])) { i++; continue; }
      size_t j = i;
      while (j < cps.size() && (is_heb(cps[j]) || (cps[j] == ' ' && j + 1 < cps.size() && is_heb(cps[j + 1])))) j++;
      std::reverse(cps.begin() + i, cps.begin() + j);
      i = j;
    }
    std::string out;
    for (auto cp : cps) deck_utf8_encode(cp, out);
    return out;
  }
  std::vector<uint32_t> rev(cps.rbegin(), cps.rend());
  for (size_t i = 0; i < rev.size();) {
    if (!deck_is_ltr(rev[i]) || rev[i] == '.' || rev[i] == ':') { i++; continue; }   // a full stop after a number ends the sentence
    size_t j = i;
    // a run may contain inner spaces between LTR chars ("Living Room")
    while (j < rev.size() && (deck_is_ltr(rev[j]) || (rev[j] == ' ' && j + 1 < rev.size() && deck_is_ltr(rev[j + 1])))) j++;
    std::reverse(rev.begin() + i, rev.begin() + j);
    i = j;
  }
  // mirror brackets
  for (auto &cp : rev) {
    if (cp == '(') cp = ')'; else if (cp == ')') cp = '(';
  }
  std::string out;
  for (auto cp : rev) deck_utf8_encode(cp, out);
  return out;
}

// "<company> · Tue 29 Dec, 10:30": only the company may be Hebrew, the date keeps its order
static inline std::string deck_bidi_head(const std::string &s) {
  size_t p = s.rfind(" \u00B7 ");
  return p == std::string::npos ? deck_bidi(s) : deck_bidi(s.substr(0, p)) + s.substr(p);
}

// "13:30 \u00B7 <Hebrew> \u00B7 text": every part on its own, so times and separators keep their place
static inline std::string deck_bidi_parts(const std::string &s) {
  static const std::string SEP = " \u00B7 ";
  std::string out;
  size_t i = 0;
  for (;;) {
    size_t p = s.find(SEP, i);
    out += deck_bidi(s.substr(i, p == std::string::npos ? p : p - i));
    if (p == std::string::npos) return out;
    out += SEP;
    i = p + SEP.size();
  }
}

// Weather condition -> Material Design Icon glyph (UTF-8)
static inline const char *deck_weather_icon(const std::string &c) {
  if (c == "clear-night") return "\U000F0594";      // weather-night
  if (c == "cloudy") return "\U000F0590";           // weather-cloudy
  if (c == "fog") return "\U000F0591";              // weather-fog
  if (c == "hail") return "\U000F0592";             // weather-hail
  if (c == "lightning") return "\U000F0593";        // weather-lightning
  if (c == "lightning-rainy") return "\U000F067E";  // weather-lightning-rainy
  if (c == "partlycloudy") return "\U000F0595";     // weather-partly-cloudy
  if (c == "pouring") return "\U000F0596";          // weather-pouring
  if (c == "rainy") return "\U000F0597";            // weather-rainy
  if (c == "snowy") return "\U000F0598";            // weather-snowy
  if (c == "snowy-rainy") return "\U000F067F";      // weather-snowy-rainy
  if (c == "sunny") return "\U000F0599";            // weather-sunny
  if (c == "windy" || c == "windy-variant") return "\U000F059D";  // weather-windy
  if (c == "exceptional") return "\U000F0026";      // alert
  return "\U000F0590";
}
