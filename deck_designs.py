"""Native LVGL desk layouts selected by the local PC editor."""

# Use a lossless bitmap for the firmware. The source PNG contains an embedded
# SVG in its metadata, which ESPHome's file detector mistakes for the artwork.
ORBIT_ART = "device/orbit.bmp"


def shortcuts(glyph, music):
    """Compact controls for the mode row, alongside the existing PC selector."""
    commands = [("ds_volume", "volume-high", [{"script.execute": "vol_panel_open"}])]
    if music:
        commands.append(("ds_audio", "music", [
            {"lvgl.tileview.select": {"id": "main_tv", "tile_id": "scr_music", "animated": False}},
            {"script.execute": {"id": "nav_select", "page": 1}}]))
    return [{"button": {"id": name, "hidden": True, "width": 54, "height": 44, "radius": 21, "pad_all": 0,
                         "styles": "glass_chip", "on_click": actions,
                         "widgets": [{"label": {"text": glyph(icon), "align": "CENTER", "text_font": "icon_s"}}]}}
            for name, icon, actions in commands]


def extra_widgets(cfg, glyph, music, jobs):
    def label(name, text, font, y, width, **kw):
        return {"label": dict(id=name, text=text, text_font=font, align="TOP_MID",
                              width=width, y=y, text_align="CENTER", long_mode="DOT", **kw)}

    def button(name, x, y, width, height, items, on_click):
        return {"button": dict(id=name, x=x, y=y, width=width, height=height, styles="glass_tile",
                               radius=16, pad_all=0, widgets=items, on_click=on_click)}

    def reveal(name):
        return [{"script.execute": name}]

    rail = [
        button("ds_status", 16, 14, 302, 50, [label("ds_network", "Wi-Fi   Home   PC", "font_tile", 12, 296)],
               reveal("shade_open")),
        label("ds_hello", "Hello, " + str(cfg.get("greeting_name") or "there")[:20], "font_chip", 319, 304),
        label("ds_clock", "--:--", "ds_digits", 350, 320),
        label("ds_date", "", "font_tile", 451, 309),
    ]
    for k, stat in enumerate(("CPU", "GPU", "RAM")):
        x = 20 + k * 102
        rail.append({"label": {"id": f"ds_stat_{k}", "text": stat + " --", "text_font": "font_t14",
                               "x": x, "y": 514, "width": 94, "height": 21}})
        rail.append({"obj": {"x": x, "y": 545, "width": 87, "height": 6, "bg_opa": "18%",
                             "radius": 3, "pad_all": 0, "border_width": 0, "scrollable": False,
                             "widgets": [{"obj": {"id": f"ds_meter_{k}", "width": 1, "height": 6, "radius": 3,
                                                   "border_width": 0, "pad_all": 0, "scrollable": False}}]}})
    result = [{"obj": {"id": "ds_rail", "x": 22, "y": 22, "width": 338, "height": 756, "hidden": True,
                       "styles": "glass_panel", "border_width": 1, "pad_all": 0, "radius": 24,
                       "scrollable": False, "widgets": rail}}]
    result.append({"label": {"id": "ds_home_title", "text": "Home", "x": 386, "y": 465,
                             "text_font": "font_chip", "hidden": True}})
    if jobs:
        summary = button("ds_updates", 386, 706, 872, 72, [
            {"label": {"text": "Job updates", "x": 18, "align": "LEFT_MID", "text_font": "font_chip"}},
            {"label": {"id": "ds_news", "text": "", "align": "RIGHT_MID", "x": -18, "width": 682,
                       "long_mode": "DOT", "text_align": "RIGHT", "text_font": "font_tile"}}], reveal("jm_open"))
        summary["button"]["hidden"] = True
        result.append(summary)
    if music:
        song = button("ds_track", 0, 0, 292, 58, [
            label("ds_song", "Nothing playing", "font_tile", 5, 274, height=22),
            label("ds_artist", "", "font_t14", 29, 274, height=20)],
            [{"lvgl.tileview.select": {"id": "main_tv", "tile_id": "scr_music", "animated": False}},
             {"script.execute": {"id": "nav_select", "page": 1}}])
        controls = [song]
        for k, (ic, cmd) in enumerate([("skip-previous", "prev"), ("play", "play_pause"), ("skip-next", "next")]):
            controls.append(button(f"ds_media_{k}", 27+k*84, 64, 72, 57, [
                {"label": {"id": f"ds_transport_{k}", "align": "CENTER", "text": glyph(ic), "text_font": "icon_chip"}}
            ], [{"script.execute": {"id": "music_cmd", "cmd": cmd}}]))
        result.append({"obj": {"id": "ds_player", "x": 44, "y": 626, "width": 294, "height": 128, "hidden": True,
                                "pad_all": 0, "border_width": 0, "bg_opa": "TRANSP", "scrollable": False,
                                "widgets": controls}})
    return result


def layout_code(jobs, music, peek, wallpaper, job_rows):
    # The original widgets retain their handlers, HA subscriptions, alarm holds and scroll containers.
    setup = """
const char *ds = doc["design"] | "desk";
const char *palette = doc["palette"] | "";
bool pulse = !strcmp(ds, "pulse"), relay = !strcmp(ds, "relay"), orbit = !strcmp(ds, "orbit");
bool original = !pulse && !relay && !orbit;
int next_screen = pulse ? 3 : relay ? 2 : orbit ? 1 : 0;
bool shifted = id(ds_layout) != next_screen;
id(ds_layout) = next_screen;
auto rgb = [&](const char *name, const char *fallback) {
  const char *value = th[name] | fallback;
  return deck_hex565(strtoul((value[0] == '#' ? value : fallback) + 1, nullptr, 16));
};
auto accent = rgb("accent", "#5EEAD4");
auto text_color = rgb("text", "#F8FAFC");
auto side_color = rgb("side", th["tile"] | "#151A1A");
auto reverse = rgb("on", "#0B0D12");
auto tile_color = rgb("tile", "#151A1A");
bool paper = lv_color_brightness(tile_color) > 150;
bool mono = !strcmp(palette, "Pulse Carbon"), volt = !strcmp(palette, "Pulse Volt");
int corner = original ? 22 : relay ? 13 : volt ? 9 : !strcmp(palette,"Pulse Sakura") ? 24 : 18;
auto rect = [](lv_obj_t *obj, int x, int y, int w, int h) {
  lv_obj_set_pos(obj, x, y); lv_obj_set_size(obj, w, h);
};
if (!original) { cols = pulse || relay ? 4 : 6; rows = 24; }
int pc_width = pulse ? 872 : relay ? 758 : 1240;
int keys_h = pulse ? 356 : relay ? 422 : orbit ? 277 : 328;
int vr = (pulse || relay) ? 3 : std::min(2, rows);
int gw = (pc_width - (cols-1)*12)/cols, gh = (keys_h-(vr-1)*12)/vr;
rect(id(desk_pc), pulse ? 386 : relay ? 23 : 20, pulse ? 26 : relay ? 117 : orbit ? 152 : 96,
     pc_width, keys_h + 72);
lv_obj_set_width(lv_obj_get_child(id(desk_pc),0), pc_width);
lv_obj_set_size(id(desk_pc_grid), pc_width, keys_h);
lv_obj_set_hidden(id(ds_rail), !pulse);
lv_obj_set_hidden(id(ds_home_title), !pulse && !relay);
lv_obj_set_pos(id(ds_home_title),pulse ? 386 : 805,pulse ? 465 : 112);
lv_obj_set_hidden(id(ds_volume),original);
lv_obj_set_hidden(id(status_bar), pulse && lv_tileview_get_tile_active(id(main_tv)) == id(scr_pc));
lv_obj_set_style_bg_color(id(ds_rail), side_color, 0);
lv_obj_set_style_text_color(id(ds_hello),accent,0);
lv_obj_set_style_text_color(id(ds_clock),text_color,0);
for (auto *g : {id(ds_meter_0), id(ds_meter_1), id(ds_meter_2)}) lv_obj_set_style_bg_color(g,accent,0);
for (auto *m : {id(md_0), id(md_1), id(md_2)}) {
  lv_obj_set_style_bg_color(m, accent, LV_STATE_CHECKED);
  lv_obj_set_style_text_color(m, reverse, LV_STATE_CHECKED);
  lv_obj_set_style_radius(m, relay || volt ? 10 : 22, 0);
}

lv_obj_set_layout(id(desk_home), LV_LAYOUT_NONE);
if (shifted) {
  lv_obj_scroll_to_y(id(desk_pc_grid),0,LV_ANIM_OFF);
  lv_obj_scroll_to_y(id(desk_home_grid),0,LV_ANIM_OFF);
}
"""
    if wallpaper:
        setup += "lv_obj_set_hidden(id(ds_orbit), !orbit);\n"
    if jobs:
        setup += """
int home_w = pulse ? 872 : relay ? 452 : orbit ? 766 : 704;
int home_h = pulse ? 175 : relay ? 331 : 268;
int home_cols = relay ? 2 : 3;
rect(id(desk_home),pulse ? 386 : relay ? 805 : 20,pulse ? 513 : relay ? 159 : 512,
     pulse ? 872 : relay ? 452 : 1240, pulse ? 175 : relay ? 620 : 268);
rect(id(desk_home_grid), (relay || pulse) ? 0 : 1240-home_w, 0, home_w, home_h);
lv_obj_set_hidden(id(ds_updates), !pulse);
lv_obj_set_hidden(id(jc_card), pulse);
rect(id(jc_card),0,relay ? 351 : 0,relay ? 452 : orbit ? 458 : 520,268);
lv_obj_set_style_radius(id(jc_card),corner,0);
lv_obj_set_style_text_color(id(ds_news),accent,0);
"""
        for k in range(job_rows):
            setup += f"""
lv_obj_set_width(id(jc_r{k}_co),relay || orbit ? 112 : 160);
lv_obj_set_width(id(jc_r{k}_ro),relay || orbit ? 174 : 190);
lv_obj_set_x(id(jc_r{k}_ro),relay || orbit ? 136 : 188);
"""
    else:
        setup += """
int home_w = pulse ? 872 : relay ? 452 : 1240;
int home_h = pulse ? 268 : relay ? 615 : 268;
int home_cols = relay ? 2 : pulse ? 3 : 5;
rect(id(desk_home),pulse ? 386 : relay ? 805 : 20,relay ? 159 : 512,home_w,home_h);
rect(id(desk_home_grid),0,0,home_w,home_h);
"""
    setup += """
int hw = (home_w - (home_cols-1)*11)/home_cols;
for (uint32_t j=0; j<lv_obj_get_child_count(id(desk_home_grid)); ++j) {
  auto *b=lv_obj_get_child(id(desk_home_grid),j);
  if (lv_obj_get_child_count(b)<3) continue;
  lv_obj_set_size(b,hw,relay ? 103 : 82);
  lv_obj_set_style_radius(b,original ? 18 : corner,0);
  lv_obj_set_style_border_width(b,original ? 2 : 1,0);
  for (int n=1;n<=2;n++) lv_obj_set_width(lv_obj_get_child(b,n),hw-82);
  if (!original) lv_obj_set_style_bg_color(b,lv_color_mix(accent,tile_color,28),LV_STATE_CHECKED);
}
"""
    if music:
        setup += """
lv_obj_set_hidden(id(ds_audio),original);
lv_obj_set_hidden(id(ds_player),!pulse && !relay);
rect(id(ds_player),relay ? 23 : 44,relay ? 635 : 626,relay ? 758 : 294,128);
rect(id(ds_track),0,0,relay ? 442 : 292,relay ? 98 : 58);
int ix = 0;
for (auto *b : {id(ds_media_0),id(ds_media_1),id(ds_media_2)}) {
  rect(b,relay ? 454 + ix*103 : 27+ix*84,relay ? 0 : 64,relay ? 95 : 72,relay ? 98 : 57);
  lv_obj_set_style_bg_color(b,ix==1 ? accent : tile_color,0);
  lv_obj_set_style_text_color(b,ix==1 ? reverse : text_color,0);
  ix++;
}
lv_obj_set_y(id(ds_song),relay ? 23 : 5);
lv_obj_set_y(id(ds_artist),relay ? 51 : 29);
"""
    if peek:
        setup += """
auto *buddy = id(hz_peek);
lv_obj_set_pos(buddy, pulse ? 63 : relay ? 681 : orbit ? 512 : 772,
                     pulse ? 102 : relay ? -60 : orbit ? 54 : 4);
lv_obj_set_style_transform_pivot_x(buddy,128,0);
lv_obj_set_style_transform_pivot_y(buddy,104,0);
int avatar_scale = pulse ? 256 : relay ? 98 : orbit ? 107 : 123;
lv_obj_set_style_transform_scale_x(buddy,avatar_scale,0);
lv_obj_set_style_transform_scale_y(buddy,avatar_scale,0);
lv_obj_set_hidden(buddy,false);
const char *h0 = th["hz"] | (th["accent"] | "");
id(ds_ribbon) = h0[0]=='#' ? strtoul(h0+1,nullptr,16) : 0;
"""
    return setup

# "btn" and "ic" are existing indexed PC widgets in deckgen's layout refresh.
KEY_STYLE = """
  lv_obj_remove_local_style_prop(nm[i],LV_STYLE_TEXT_COLOR,0);
  lv_obj_set_style_radius(btn[i],corner,0);
  lv_obj_set_style_border_width(btn[i],original ? 0 : 1,0);
  lv_obj_remove_local_style_prop(btn[i],LV_STYLE_BG_COLOR,0);
  if (!w && !original && !orbit) {
    const char *name = o["n"] | "";
    bool start = !strcmp(name,"Run / Debug"), stop = !strcmp(name,"Stop debug");
    lv_color_t c = rgb("key",th["text"] | "#F8FAFC");
    if (start || stop) {
      auto signal = start ? (paper ? 0x007559 : 0x6DFFBF) : (paper ? 0xAD2653 : 0xFF828A);
      bool solid = start && (volt || mono || relay);
      auto fill = solid ? accent : relay ? lv_color_hex(0x232625) :
        lv_color_mix(mono ? text_color : lv_color_hex(signal),tile_color,38);
      lv_obj_set_style_bg_color(btn[i],fill,0);
      c = solid ? reverse : relay ? lv_color_hex(0xF8FAFC) : mono ? text_color : lv_color_hex(signal);
      lv_obj_set_style_text_color(nm[i],solid ? reverse : relay ? lv_color_hex(0xF8FAFC) : text_color,0);
    }
    lv_obj_set_style_text_color(ic[i],c,0);
  }
"""


def live_values(music, jobs):
    code = """
if (id(ds_layout)==3 && !doc["st"].isNull()) {
  JsonObject stats=doc["st"].as<JsonObject>();
  lv_obj_t *labels[]={id(ds_stat_0),id(ds_stat_1),id(ds_stat_2)};
  lv_obj_t *bars[]={id(ds_meter_0),id(ds_meter_1),id(ds_meter_2)};
  const char *keys[]={"c","g","r"}, *names[]={"CPU","GPU","RAM"};
  for (int j=0;j<3;j++) {
    int val = stats[keys[j]] | -1;
    deck_set_text(labels[j],std::string(names[j]) + (val<0 ? " --" : str_sprintf(" %d%%",val)));
    lv_obj_set_width(bars[j],std::max(1,std::min(87,val*87/100)));
  }
}
"""
    if jobs:
        code += """
if (id(ds_layout)==3) {
  std::string next=lv_label_get_text(id(jc_iv));
  std::string count=lv_obj_has_flag(id(jc_badge), LV_OBJ_FLAG_HIDDEN) ? "" : lv_label_get_text(id(jc_badge_lbl));
  deck_set_text(id(ds_news),count+"   "+(next.empty()?std::string(lv_label_get_text(id(jc_foot))):next));
}
"""
    if music:
        code += """
if (id(ds_layout)>=2) {
  deck_set_text(id(ds_song),lv_label_get_text(id(mu_title)));
  deck_set_text(id(ds_artist),lv_label_get_text(id(mu_artist)));
  deck_set_text(id(ds_transport_1),lv_label_get_text(id(mu_play_lbl)));
}
"""
    return code


def clock_update(weather):
    return """
if (id(ds_layout)==3) {
  deck_set_text(id(ds_clock),lv_label_get_text(id(clock_lbl)));
  std::string day=lv_label_get_text(id(date_lbl));
  const std::string split=" · ";
  const auto separator=day.find(split);
  if (separator!=std::string::npos) {
    deck_set_text(id(ds_hello),day.substr(separator+split.size()));
    day.resize(separator);
  }
""" + ('  day += std::string("    ") + lv_label_get_text(id(wx_temp_lbl));\n' if weather else '') + """
  deck_set_text(id(ds_date),day);
  std::string network = wifi::global_wifi_component->is_connected() ? "Wi-Fi" : "No Wi-Fi";
  network += api::global_api_server->is_connected(true) ? "    Home" : "    No Home";
  network += (id(pc_ok_ms) && millis()-id(pc_ok_ms)<18000) ? "    PC" : "    No PC";
  deck_set_text(id(ds_network),network);
}
"""
