#pragma once
// LVGL helpers for the SmartDeck PC widgets (included after deck_helpers.h).
#include <lvgl.h>
#include <cstring>
#include <cstdlib>
#include <initializer_list>
#include <string>

// Put s on ONE line of width w, in the biggest of the fonts (biggest first) that fits; still too long -> ends in "...".
// Does nothing when the text and width are unchanged, so it's cheap to call on every update.
static inline void deck_fit(lv_obj_t *l, const std::string &s, int w, std::initializer_list<const lv_font_t *> fs) {
  if (lv_obj_get_width(l) == w && std::strcmp(lv_label_get_text(l), s.c_str()) == 0) return;
  lv_label_set_text(l, s.c_str());
  const lv_font_t *used = nullptr;
  for (const lv_font_t *f : fs) {
    used = f;
    lv_obj_set_style_text_font(l, f, 0);
    lv_obj_set_size(l, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
    lv_obj_update_layout(l);
    if (lv_obj_get_width(l) <= w) break;
  }
  // fixed width AND one line of height: a label only cuts with "..." when its height is limited (else it wraps)
  lv_obj_set_size(l, w, used ? lv_font_get_line_height(used) : LV_SIZE_CONTENT);
}

// Theme ink: every object whose OWN (local) colour is the current text / muted / backdrop / "glass" colour gets the
// new one (glass = the white used at low opacity for pills, fields and buttons; dark text colour on light themes).
// Walks the object tree once per theme change.
struct DeckInk { lv_color_t text, muted, back, pill, acc, acc2; };   // acc/acc2: the two teal accents (bars/sliders, buttons)
static inline DeckInk &deck_ink() {
  static DeckInk ink{lv_color_hex(0xF8FAFC), lv_color_hex(0x9AA3B2), lv_color_hex(0x080B18), lv_color_hex(0xFFFFFF),
                     lv_color_hex(0x5EEAD4), lv_color_hex(0x2DD4BF)};
  return ink;
}
static inline void deck_swap_color(lv_obj_t *o, lv_style_prop_t p, lv_style_selector_t sel, lv_color_t from, lv_color_t to) {
  lv_style_value_t v;
  if (lv_obj_get_local_style_prop(o, p, &v, sel) != LV_STYLE_RES_FOUND || !lv_color_eq(v.color, from)) return;
  lv_style_value_t nv;
  nv.color = to;
  lv_obj_set_local_style_prop(o, p, nv, sel);
}
static inline void deck_recolor_tree(lv_obj_t *o, const DeckInk &from, const DeckInk &to) {
  static const lv_style_selector_t sels[] = {0, LV_STATE_CHECKED, LV_PART_ITEMS, LV_PART_INDICATOR};
  for (lv_style_selector_t sel : sels) {
    deck_swap_color(o, LV_STYLE_TEXT_COLOR, sel, from.text, to.text);
    deck_swap_color(o, LV_STYLE_TEXT_COLOR, sel, from.muted, to.muted);
    deck_swap_color(o, LV_STYLE_BG_COLOR, sel, from.back, to.back);
    deck_swap_color(o, LV_STYLE_BG_COLOR, sel, from.pill, to.pill);
    deck_swap_color(o, LV_STYLE_BORDER_COLOR, sel, from.pill, to.pill);
    deck_swap_color(o, LV_STYLE_BG_COLOR, sel, from.acc, to.acc);
    deck_swap_color(o, LV_STYLE_BG_COLOR, sel, from.acc2, to.acc2);
    deck_swap_color(o, LV_STYLE_TEXT_COLOR, sel, from.acc, to.acc);
  }
  uint32_t n = lv_obj_get_child_count(o);
  for (uint32_t i = 0; i < n; i++) deck_recolor_tree(lv_obj_get_child(o, i), from, to);
}
static inline void deck_set_ink(const DeckInk &to, std::initializer_list<lv_obj_t *> roots) {
  DeckInk &cur = deck_ink();
  if (lv_color_eq(cur.text, to.text) && lv_color_eq(cur.muted, to.muted) && lv_color_eq(cur.back, to.back) &&
      lv_color_eq(cur.pill, to.pill) && lv_color_eq(cur.acc, to.acc) && lv_color_eq(cur.acc2, to.acc2))
    return;
  for (lv_obj_t *r : roots) deck_recolor_tree(r, cur, to);
  cur = to;
}
// Icon colour from the editor ("#RRGGBB"); plain white follows the theme's text colour (dark on light themes)
static inline lv_color_t deck_icon_color(const char *k) {
  uint32_t v = strtoul(k + 1, nullptr, 16);
  return v == 0xF8FAFC ? deck_ink().text : lv_color_hex(v);
}

// The panel draws in 16-bit colour (RGB565) and LVGL rounds every channel DOWN, which visibly darkens dark themes
// (#041615 became #001410). Round to the nearest colour the panel can show instead.
static inline lv_color_t deck_hex565(uint32_t v) {
  uint32_t r = (((v >> 16) & 255) * 31 + 127) / 255, g = (((v >> 8) & 255) * 63 + 127) / 255, b = ((v & 255) * 31 + 127) / 255;
  return lv_color_make((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2));
}

// Set a label's text only when it changed (avoids redrawing the tile every update).
static inline void deck_set_text(lv_obj_t *l, const std::string &s) {
  if (std::strcmp(lv_label_get_text(l), s.c_str()) != 0) lv_label_set_text(l, s.c_str());
}

// A sentence of several lines. LVGL breaks lines after deck_bidi has already turned Hebrew around, which would put the
// lines in the wrong order, so a text with Hebrew is broken here first and then turned around line by line.
static inline void deck_set_para(lv_obj_t *l, const std::string &s, int w) {
  int first = 0;                                       // 1 = starts in Latin letters, 2 = in Hebrew
  bool heb = false;
  for (size_t i = 0; i < s.size(); i++) {
    unsigned char c = s[i];
    bool h = (c == 0xD6 || c == 0xD7) && i + 1 < s.size();
    if (h) heb = true;
    if (!first) first = h ? 2 : ((c | 32) >= 'a' && (c | 32) <= 'z') ? 1 : 0;
  }
  lv_obj_set_style_text_align(l, first == 2 ? LV_TEXT_ALIGN_RIGHT : LV_TEXT_ALIGN_LEFT, 0);
  if (!heb) { deck_set_text(l, s); return; }
  const lv_font_t *f = lv_obj_get_style_text_font(l, LV_PART_MAIN);
  auto fits = [&](const std::string &x) {
    lv_point_t p;
    lv_text_get_size(&p, x.c_str(), f, 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x <= w;
  };
  std::string out, line;
  auto flush = [&]() { if (!out.empty()) out += "\n"; out += deck_bidi(line, first == 2); line.clear(); };
  for (size_t i = 0; i < s.size();) {
    size_t e = s.find(' ', i);
    if (e == std::string::npos) e = s.size();
    std::string word = s.substr(i, e - i);
    if (!line.empty() && !fits(line + " " + word)) flush();
    if (!line.empty()) line += " ";
    line += word;
    i = e + 1;
  }
  flush();
  deck_set_text(l, out);
}
