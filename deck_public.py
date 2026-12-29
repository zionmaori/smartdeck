"""Turns the generated firmware into the public one (deck.yaml `public: true`): nothing personal is compiled in.

Differences from a personal build:
- Wi-Fi is chosen on the panel, and the pairing key is written by SmartDeck Setup (deck_public.h).
- No Home Assistant API, network updates or access point. Home devices come from the PC agent ("hm" in /layout).
- Home Assistant, Hezi and voice commands follow the editor's Features settings ("ft" and "ho" in /layout).
Every replacement checks that the code it changes is still there, so a change in deckgen.py can't slip past unnoticed.
"""
SLOTS = 12          # home tiles
ICONS = ("lightbulb", "power-socket-eu", "toggle-switch", "fan", "thermostat", "lock", "lock-open-variant", "blinds", "television",
         "fire", "thermometer", "shield-home", "gesture-tap-button", "eye", "water-percent", "movie-open")


def home_tiles(width, height):
    def tile(k):
        send = lambda what: {"lambda": f'deck_net_send(DECK_NET_VOL, 0, "/home/{what}/{k}", true);'}
        return {"button": {
            "id": f"hp_{k}", "hidden": True, "styles": "glass_tile", "width": width, "height": height, "pad_all": 0,
            "pad_left": 14, "pad_right": 10, "radius": 18,
            "on_short_click": [send("tap"), {"script.execute": "hp_refresh"}],
            "on_long_press": [send("hold"), {"script.execute": "hp_refresh"}],
            "widgets": [
                {"obj": {"styles": "circle_chip", "align": "LEFT_MID", "width": 46, "height": 46, "radius": 23, "clickable": False,
                         "widgets": [{"label": {"text": "", "text_font": "icon_chip", "align": "CENTER"}}]}},
                {"label": {"text": "", "text_font": "font_tile", "align": "LEFT_MID", "x": 58, "y": -11, "width": width - 82,
                           "height": 21, "long_mode": "DOT"}},
                {"label": {"text": "", "text_font": "font_t14", "align": "LEFT_MID", "x": 58, "y": 11, "width": width - 82,
                           "height": 18, "long_mode": "DOT"}}]}}
    return [tile(k) for k in range(SLOTS)]


HOME = f"""
if (!doc["ho"].isNull()) id(ft_ha) = doc["ho"] | 0;   // 0 off  1 connected  2 not connected
if (!doc["tz"].isNull()) {{   // the PC's clock offset (seconds east of UTC); it tells us again when summer time starts or ends
  static int was = -99999; int tz = doc["tz"] | 0;
  if (tz != was) {{ was = tz; time::ParsedTimezone z{{}}; z.std_offset_seconds = z.dst_offset_seconds = -tz; time::set_global_tz(z); id(update_clock)->execute(); }}
}}
if (!doc["hm"].isNull()) {{   // the home devices picked in the editor
  lv_obj_t *hp[{SLOTS}] = {{{", ".join(f"id(hp_{k})" for k in range(SLOTS))}}};
  int i = 0;
  for (JsonObject o : doc["hm"].as<JsonArray>()) {{
    if (i >= {SLOTS}) break;
    lv_obj_t *b = hp[i++], *chip = lv_obj_get_child(b, 0), *state = lv_obj_get_child(b, 2);
    bool on = o["a"] | 0;
    deck_set_text(lv_obj_get_child(chip, 0), std::string(o["g"] | ""));
    deck_set_text(lv_obj_get_child(b, 1), deck_bidi(std::string(o["n"] | "")));
    deck_set_text(state, deck_bidi(std::string(o["s"] | "")));
    for (lv_obj_t *x : {{b, chip, state}}) lv_obj_set_state(x, LV_STATE_CHECKED, on);
    lv_obj_set_style_opa(b, (o["x"] | 0) ? LV_OPA_50 : LV_OPA_COVER, 0);
    lv_obj_set_hidden(b, false);
  }}
  for (; i < {SLOTS}; i++) lv_obj_set_hidden(hp[i], true);
}}
"""

FEATURES = """
{ JsonObject ft = doc["ft"].as<JsonObject>();   // editor > Features
  if (!ft.isNull()) {
    bool hz = ft["hz"] | 1;
    if (hz != id(ft_hz)) lv_obj_set_hidden(id(idle_clk), true);   // drop the old picture: the face is not an LVGL object
    id(ft_hz) = hz; id(ft_pk) = ft["pk"] | 1; id(ft_tk) = ft["tk"] | 0; id(ft_n) = ft["n"] | 0;
    id(ft_gr) = deck_bidi(std::string(ft["gr"] | "")); id(update_clock)->execute(); id(hz_show)->execute();
  } }
bool bare = id(ft_n) == 0;   // no home devices: the shortcuts get their room
"""

PLAIN_CLOCK = """
{ bool on = id(ft_hz); lv_obj_t *side = id(hz_side);   // Hezi switched off: just the clock, in the middle
  lv_obj_set_pos(side, on ? 676 : 366, on ? 86 : 270);
  lv_obj_set_flex_align(side, LV_FLEX_ALIGN_START, on ? LV_FLEX_ALIGN_START : LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_START);
  lv_obj_set_style_text_align(id(ic_date), on ? LV_TEXT_ALIGN_LEFT : LV_TEXT_ALIGN_CENTER, 0);
  lv_obj_set_hidden(id(hz_bubble), !on);
  if (!on) {
    for (auto *o : {ROWS, id(hz_tkh), id(hz_tks), id(hz_tkc), id(hz_mute)}) lv_obj_set_hidden(o, true);
    return;
  } }
"""

# Joining a network. ESPHome's own wifi.configure isn't used, because without a compiled-in network
# - it saves a second choice in another place than the one it reads at the next start, so the panel would come back with the first
# - after a wrong password it goes on with an empty name, which means any open network nearby.
WIFI_JOIN = """
auto *w = wifi::global_wifi_component;
w->disable(); w->save_wifi_sta(name, pass); w->enable();
wifi::SavedWifiSettings keep{};
strncpy(keep.ssid, name.c_str(), sizeof(keep.ssid) - 1); strncpy(keep.password, pass.c_str(), sizeof(keep.password) - 1);
auto pref = global_preferences->make_preference<wifi::SavedWifiSettings>(88491487UL, true);   // the place it is read from when nothing is compiled in
pref.save(&keep); global_preferences->sync();
"""
WIFI_CONNECT = [
    {"if": {"condition": {"lambda": "return strlen(lv_textarea_get_text(id(ws_ssid))) == 0;"},
            "then": [{"lvgl.label.update": {"id": "ws_status", "text": "Choose a network first"}}],
            "else": [
                {"lvgl.label.update": {"id": "ws_status", "text": "Connecting..."}},
                {"lambda": "id(ws_try) = lv_textarea_get_text(id(ws_ssid)); id(ws_try_p) = lv_textarea_get_text(id(ws_pass)); id(ws_old).clear();\n"
                           "auto *w = wifi::global_wifi_component;\n"
                           "if (id(wifi_good) && w->has_sta()) { auto o = w->get_sta(); id(ws_old) = std::string(o.get_ssid().c_str()); id(ws_old_p) = std::string(o.get_password().c_str()); }\n"
                           "id(wifi_join)->execute(id(ws_try), id(ws_try_p));"},
                {"delay": "2s"},
                {"wait_until": {"condition": {"lambda": "char b[wifi::SSID_BUFFER_SIZE]; auto *w = wifi::global_wifi_component;\n"
                                                        "return w->is_connected() && id(ws_try) == w->wifi_ssid_to(b);"}, "timeout": "40s"}},
                {"if": {"condition": {"wifi.connected": {}},
                        "then": [{"lambda": "id(wifi_good) = true;"}, {"lvgl.label.update": {"id": "ws_status", "text": "Connected - saved"}},
                                 {"delay": "1500ms"}, {"lvgl.widget.hide": "wifi_setup"}],
                        "else": [{"lvgl.label.update": {"id": "ws_status", "text": "Couldn't connect - check name/password (2.4 GHz only)"}},
                                 {"lambda": "if (!id(ws_old).empty()) id(wifi_join)->execute(id(ws_old), id(ws_old_p));   // back to the network that worked"}]}}]}}]

CONNECTED = "api::global_api_server->is_connected(true)"


class Patch:
    """Text replacements over every string of the document, each of which must hit."""
    def __init__(self, pairs):
        self.pairs, self.hits = pairs, [0] * len(pairs)

    def text(self, s):
        for i, (old, new) in enumerate(self.pairs):
            if old in s:
                self.hits[i] += s.count(old)
                s = s.replace(old, new)
        return s

    def walk(self, x):
        if isinstance(x, dict):
            if "homeassistant.action" in x:
                return {"lambda": "return;"}            # popups for a panel that talks to Home Assistant itself: never opened here
            return {k: self.walk(v) for k, v in x.items()}
        if isinstance(x, list):
            return [self.walk(v) for v in x]
        if isinstance(x, str) and len(x) > 3:
            new = self.text(x)
            return x if new == x else type(x)(new)       # keeps the YAML tag (!lambda, raw values)
        return x

    def check(self):
        missed = [old for (old, _), n in zip(self.pairs, self.hits) if not n]
        if missed:
            raise SystemExit("deck_public.py: this code is no longer in the firmware:\n  " + "\n  ".join(missed))


def convert(doc, rows):
    guard = "if (!id(ft_hz)) return;\n"
    p = Patch([
        # the status line, before the general rule below
        (f'network += {CONNECTED} ? "    Home" : "    No Home";', 'network += id(ft_ha) == 0 ? "" : id(ft_ha) == 1 ? "    Home" : "    No Home";'),
        ('deck_set_text(id(sh_ha_v), ha ? "Connected" : "Not connected");',
         'deck_set_text(id(sh_ha_v), id(ft_ha) == 0 ? "Off" : ha ? "Connected" : "Not connected");'),
        ('deck_set_text(id(sh_ha_s), ha ? "Lights and devices are live" : "Waiting for Home Assistant");',
         'deck_set_text(id(sh_ha_s), id(ft_ha) == 0 ? "Turn it on in the SmartDeck Editor" : ha ? "Lights and devices are live" : "Waiting for Home Assistant");'),
        (CONNECTED, "(id(ft_ha) != 2)"),
        ('deck_net_start("${pc_token}");', "deck_net_start(deck_public_key());"),
        ("pc_token in secrets.yaml is not the one the agent uses. Rebuild and flash after changing it.",
         "it is paired with another installation. Connect the panel with USB and run SmartDeck Setup on this PC."),
        ("std::string(g);", "std::string(g) + (id(ft_gr).empty() ? std::string() : \", \" + id(ft_gr));"),
        ("/layout?v=%d&m=%d&h=%d", "/layout?pub=1&v=%d&m=%d&h=%d"),
        # what the PC sends
        ("if (doc[\"up\"] | 0) id(ota_show)->execute();", HOME + "if (doc[\"up\"] | 0) id(ota_show)->execute();"),
        ('const char *ds = doc["design"] | "desk";', FEATURES + 'const char *ds = doc["design"] | "desk";'),
        # layout without home devices
        ("cols = pulse || relay ? 4 : 6; rows = 24;", "cols = pulse || (relay && !bare) ? 4 : 6; rows = 24;"),
        ("int pc_width = pulse ? 872 : relay ? 758 : 1240;", "int pc_width = pulse ? 872 : relay ? (bare ? 1234 : 758) : 1240;"),
        ("int keys_h = pulse ? 356 : relay ? 422 : orbit ? 277 : 328;",
         "int keys_h = bare ? (pulse ? 676 : relay ? 422 : orbit ? 556 : 612) : pulse ? 356 : relay ? 422 : orbit ? 277 : 328;"),
        ("int vr = (pulse || relay) ? 3 : std::min(2, rows);",
         "int vr = bare ? (pulse ? 5 : relay ? 3 : std::min(4, rows)) : (pulse || relay) ? 3 : std::min(2, rows);\nlv_obj_set_hidden(id(desk_home), bare);"),
        ("lv_obj_set_hidden(id(ds_home_title), !pulse && !relay);", "lv_obj_set_hidden(id(ds_home_title), bare || (!pulse && !relay));"),
        ("lv_obj_set_hidden(buddy,false);", "lv_obj_set_hidden(buddy, !id(ft_hz) || !id(ft_pk));"),
        # Hezi and voice commands
        ("if (id(tk_s) != 0 || id(hz_bad) != 0 || id(hz_m) == 3) return;", "if (!id(ft_hz) || !id(ft_tk) || id(tk_s) != 0 || id(hz_bad) != 0 || id(hz_m) == 3) return;"),
        ("lv_obj_set_hidden(id(hz_tkh), tk != 0 || bad != 0 || m == 3);", "lv_obj_set_hidden(id(hz_tkh), !id(ft_tk) || tk != 0 || bad != 0 || m == 3);"),
        ("int m = id(hz_m); std::string say = id(hz_s);",
         PLAIN_CLOCK.replace("ROWS", ", ".join(f"id(hz_row{k})" for k in range(rows))) + "int m = id(hz_m); std::string say = id(hz_s);"),
        ("static HzArt art;", guard + "static HzArt art;"),
        ("static HzPeek *pk = nullptr;", "if (!id(ft_hz) || !id(ft_pk)) return;\nstatic HzPeek *pk = nullptr;"),
        ("if (id(hz_man) && id(tk_s) == 0 &&", "if (id(ft_hz) && id(ft_tk) && id(hz_man) && id(tk_s) == 0 &&"),
    ])
    new = p.walk(doc)
    p.check()
    new["substitutions"].pop("pc_token", None)
    esp = new["esphome"]
    esp["includes"] = ["deck_public.h"] + esp["includes"]
    boot = esp["on_boot"][0]["then"]
    at = next(i for i, a in enumerate(boot) if a == {"delay": "40s"})
    boot[at:at] = [{"delay": "4s"}, {"if": {   # a new panel: go straight to choosing a network
        "condition": {"lambda": "return !id(wifi_good) && !wifi::global_wifi_component->is_connected();"},
        "then": [{"lambda": "lv_obj_set_hidden(id(boot_ov), true);"}, {"script.execute": "wifi_setup_open"}]}}]
    new["wifi"] = {"output_power": new["wifi"]["output_power"]}
    new["improv_serial"] = {}          # ESPHome wants one way to set up Wi-Fi besides the panel's own screen
    for k in ("api", "ota", "captive_portal"):
        new.pop(k)
    new["time"] = [t for t in new["time"] if t["platform"] == "sntp"]
    new["globals"] += [{"id": "ft_ha", "type": "int", "initial_value": "0"}, {"id": "ft_n", "type": "int", "initial_value": "0"},
                       {"id": "ft_hz", "type": "bool", "restore_value": True, "initial_value": "false"},
                       {"id": "ft_pk", "type": "bool", "initial_value": "true"}, {"id": "ft_tk", "type": "bool", "initial_value": "false"},
                       {"id": "ft_gr", "type": "std::string", "initial_value": '""'}]
    new["script"].append({"id": "hp_refresh", "mode": "restart", "then": [
        {"delay": "700ms"}, {"script.execute": "pc_fetch"}, {"delay": "1500ms"}, {"script.execute": "pc_fetch"}]})
    for sc in new["script"]:
        if sc["id"] == "wifi_setup_connect":
            assert "wifi.configure" in repr(sc)
            sc["then"] = WIFI_CONNECT
    new["script"].append({"id": "wifi_join", "parameters": {"name": "string", "pass": "string"}, "then": [{"lambda": WIFI_JOIN}]})
    new["globals"] += [{"id": "wifi_good", "type": "bool", "restore_value": True, "initial_value": "false"}] + \
                      [{"id": x, "type": "std::string", "initial_value": '""'} for x in ("ws_try", "ws_try_p", "ws_old", "ws_old_p")]
    new["interval"].append({"interval": "15s", "then": [{"lambda":      # nothing saved yet: nobody else looks for networks again
        "if (!wifi::global_wifi_component->has_sta() && !lv_obj_has_flag(id(wifi_setup), LV_OBJ_FLAG_HIDDEN) && !lv_dropdown_is_open(id(ws_list)->obj))\n"
        "  wifi::global_wifi_component->start_scanning();"}]})
    left = [s for s in ("homeassistant", "global_api_server", "!secret", "${pc_token}", "wifi.configure") if s in repr(new)]
    if left:
        raise SystemExit(f"deck_public.py: still in the public firmware: {left}")
    return new
