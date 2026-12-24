#pragma once
// PC agent HTTP in a background FreeRTOS task, so a slow Wi-Fi link never freezes the screen.
// (ESPHome's http_request runs in the main loop: every request stalled touch + drawing for 200-300 ms.)
// The main loop queues a request with deck_net_send() and picks finished replies up with deck_net_poll().
// Self-healing: if one request hangs > 12 s (seen after the PC rebooted mid-request), deck_net_check() abandons
// that worker and starts a fresh one; the stuck one frees itself whenever its call finally returns.
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "esp_http_client.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include <string>

enum DeckNetKind { DECK_NET_LAYOUT = 0, DECK_NET_RUN = 1, DECK_NET_MUSIC = 2 };

struct DeckNetReq {
  int kind, slot;
  std::string url;
  bool post;
};
struct DeckNetResp {
  int kind, slot, status;  // status < 0 = could not connect / timed out
  std::string body;
  uint32_t gen;
};
struct DeckNetWorker {
  QueueHandle_t q;
  uint32_t gen;
};

static QueueHandle_t deck_net_req_q = nullptr, deck_net_resp_q = nullptr;
static std::string deck_net_token;
static volatile bool deck_net_layout_busy = false;   // one layout poll at a time
static volatile uint32_t deck_net_gen = 0;            // current worker generation
static volatile uint32_t deck_net_busy_since = 0;     // millis() when the current request started, 0 = idle
static volatile int deck_net_alive = 0;               // worker tasks that exist (incl. abandoned ones still stuck)

static void deck_net_task(void *arg) {
  DeckNetWorker *w = static_cast<DeckNetWorker *>(arg);
  for (;;) {
    DeckNetReq *r = nullptr;
    if (xQueueReceive(w->q, &r, pdMS_TO_TICKS(1000)) != pdTRUE || r == nullptr) {
      if (w->gen != deck_net_gen) break;   // replaced while idle
      continue;
    }
    if (w->gen == deck_net_gen) deck_net_busy_since = esphome::millis() | 1;
    auto *out = new DeckNetResp{r->kind, r->slot, -1, std::string(), w->gen};
    esp_http_client_config_t cfg = {};
    cfg.url = r->url.c_str();
    cfg.timeout_ms = 3000;
    cfg.method = r->post ? HTTP_METHOD_POST : HTTP_METHOD_GET;
    cfg.disable_auto_redirect = true;
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (c != nullptr) {
      esp_http_client_set_header(c, "X-Deck-Token", deck_net_token.c_str());
      if (r->post) esp_http_client_set_header(c, "Content-Type", "application/json");
      if (esp_http_client_open(c, r->post ? 2 : 0) == ESP_OK) {
        if (!r->post || esp_http_client_write(c, "{}", 2) == 2) {
          if (esp_http_client_fetch_headers(c) >= 0) {
            out->status = esp_http_client_get_status_code(c);
            char buf[512];
            int n;
            while ((n = esp_http_client_read(c, buf, sizeof(buf))) > 0 && out->body.size() < 16384) out->body.append(buf, n);
          }
        }
      }
      esp_http_client_close(c);
      esp_http_client_cleanup(c);
    }
    delete r;
    if (w->gen != deck_net_gen) {   // abandoned while this request hung: just clean up and go
      delete out;
      break;
    }
    deck_net_busy_since = 0;
    if (xQueueSend(deck_net_resp_q, &out, 0) != pdTRUE) {
      if (out->kind == DECK_NET_LAYOUT) deck_net_layout_busy = false;
      delete out;
    }
  }
  // drain and free what is left in this worker's queue
  DeckNetReq *r = nullptr;
  while (xQueueReceive(w->q, &r, 0) == pdTRUE) delete r;
  vQueueDelete(w->q);
  delete w;
  deck_net_alive = deck_net_alive - 1;
  vTaskDelete(nullptr);
}

static inline void deck_net_spawn() {
  auto *w = new DeckNetWorker{xQueueCreate(8, sizeof(DeckNetReq *)), deck_net_gen};
  deck_net_req_q = w->q;
  deck_net_busy_since = 0;
  deck_net_layout_busy = false;
  if (xTaskCreatePinnedToCore(deck_net_task, "deck_net", 8192, w, 4, nullptr, 0) == pdPASS) deck_net_alive = deck_net_alive + 1;
}

static inline void deck_net_start(const char *token) {
  if (deck_net_resp_q != nullptr) return;
  deck_net_token = token;
  deck_net_resp_q = xQueueCreate(8, sizeof(DeckNetResp *));
  deck_net_spawn();
}

// call often from the main loop: replaces a worker that has been stuck on one request for > 12 s
static inline void deck_net_check() {
  uint32_t since = deck_net_busy_since;
  if (since == 0 || esphome::millis() - since < 12000) return;
  if (deck_net_alive >= 3) return;   // Wi-Fi is down: don't pile up stuck tasks (8 KB each), wait for one to return
  ESP_LOGW("deck_net", "PC request stuck for 12 s - starting a fresh network task");
  deck_net_gen = deck_net_gen + 1;   // the old worker sees this and exits when its call returns
  deck_net_spawn();
}

// queue a request (dropped if the queue is full); layout polls are skipped while one is still on its way
static inline bool deck_net_send(int kind, int slot, const std::string &url, bool post) {
  if (deck_net_req_q == nullptr) return false;
  if (kind == DECK_NET_LAYOUT) {
    if (deck_net_layout_busy) return false;
    deck_net_layout_busy = true;
  }
  auto *r = new DeckNetReq{kind, slot, url, post};
  if (xQueueSend(deck_net_req_q, &r, 0) != pdTRUE) {
    if (kind == DECK_NET_LAYOUT) deck_net_layout_busy = false;
    delete r;
    return false;
  }
  return true;
}

// next finished reply or nullptr (caller deletes it)
static inline DeckNetResp *deck_net_poll() {
  deck_net_check();
  for (;;) {
    DeckNetResp *r = nullptr;
    if (deck_net_resp_q == nullptr || xQueueReceive(deck_net_resp_q, &r, 0) != pdTRUE) return nullptr;
    if (r->gen != deck_net_gen) { delete r; continue; }   // from an abandoned worker
    if (r->kind == DECK_NET_LAYOUT) deck_net_layout_busy = false;
    return r;
  }
}
