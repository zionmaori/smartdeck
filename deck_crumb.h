#pragma once
// Crash breadcrumb for Task-WDT hunts: a small task on core 0 watches the main loop. If the loop stops making
// progress for 8+ s, it writes the component that is running into RAM that survives the watchdog reset;
// after reboot the 3s interval logs it (deck_crumb_report) for a few minutes.
#include "esphome/core/application.h"
#include "esphome/core/log.h"
#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <cstdio>
#include <cstring>

static RTC_NOINIT_ATTR char deck_crumb_buf[96];
static RTC_NOINIT_ATTR uint32_t deck_crumb_magic;
static volatile uint32_t deck_loop_beat = 0;        // bumped by the 1s interval (main loop alive)
static volatile const char *deck_where = "";         // optional: set by lambdas around their work
static char deck_crumb_prev[96] = "";

static void deck_crumb_task(void *) {
  uint32_t last_beat = deck_loop_beat, stuck = 0;
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(1000));
    if (deck_loop_beat != last_beat) { last_beat = deck_loop_beat; stuck = 0; continue; }
    if (++stuck < 8) continue;
    esphome::Component *c = esphome::App.get_current_component();
    const char *name = c ? LOG_STR_ARG(c->get_component_log_str()) : "(no component)";
    if (strstr(name, "ota") != nullptr) continue;     // a firmware upload holds the loop on purpose
    snprintf(deck_crumb_buf, sizeof(deck_crumb_buf), "%s | %s | %us", name, (const char *) deck_where, (unsigned) stuck);
    deck_crumb_magic = 0xDEC0C0DE;
  }
}

// call once at boot
static inline void deck_crumb_start() {
  if (deck_crumb_magic == 0xDEC0C0DE) {
    deck_crumb_buf[sizeof(deck_crumb_buf) - 1] = 0;
    strncpy(deck_crumb_prev, deck_crumb_buf, sizeof(deck_crumb_prev) - 1);
  }
  deck_crumb_magic = 0;
  deck_crumb_buf[0] = 0;
  xTaskCreatePinnedToCore(deck_crumb_task, "deck_crumb", 3072, nullptr, 1, nullptr, 0);
}

// ---- performance probe: frame render+flush time (LVGL display events) and the longest main-loop gap
#include <lvgl.h>
static uint32_t deck_r_start = 0, deck_r_n = 0, deck_r_sum = 0, deck_r_max = 0, deck_gap_max = 0, deck_gap_last = 0;
static void deck_render_cb(lv_event_t *e) {
  if (lv_event_get_code(e) == LV_EVENT_RENDER_START) { deck_r_start = esphome::millis(); return; }
  uint32_t d = esphome::millis() - deck_r_start;
  deck_r_n++; deck_r_sum += d; if (d > deck_r_max) deck_r_max = d;
}
static inline void deck_perf_start() {
  lv_display_t *disp = lv_display_get_default();
  lv_display_add_event_cb(disp, deck_render_cb, LV_EVENT_RENDER_START, nullptr);
  lv_display_add_event_cb(disp, deck_render_cb, LV_EVENT_RENDER_READY, nullptr);
}
// call from a very short interval (runs about once per main-loop pass)
static inline void deck_perf_tick() {
  uint32_t now = esphome::millis();
  if (deck_gap_last && now - deck_gap_last > deck_gap_max) deck_gap_max = now - deck_gap_last;
  deck_gap_last = now;
}
// call every 10 s
static inline void deck_perf_report() {
  ESP_LOGW("perf", "10s: %u frames, render+flush avg %u ms, max %u ms | longest loop freeze %u ms | free internal %u KB",
           (unsigned) deck_r_n, (unsigned) (deck_r_n ? deck_r_sum / deck_r_n : 0), (unsigned) deck_r_max,
           (unsigned) deck_gap_max, (unsigned) (heap_caps_get_free_size(MALLOC_CAP_INTERNAL) / 1024));
  deck_r_n = deck_r_sum = deck_r_max = deck_gap_max = 0;
}

// call from a periodic interval: logs the previous boot's breadcrumb for the first ~5 minutes
static inline void deck_crumb_report() {
  static uint32_t n = 0;
  if (deck_crumb_prev[0] && n < 100 && (n++ % 5) == 0)
    ESP_LOGE("deck", "Main loop was stuck before the last reboot in: %s", deck_crumb_prev);
}
