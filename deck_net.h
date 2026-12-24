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
#include "lwip/sockets.h"
#include "mbedtls/md.h"
#include "esp_netif.h"
#include <atomic>
#include <cerrno>
#include <cstring>
#include <string>

enum DeckNetKind { DECK_NET_LAYOUT = 0, DECK_NET_RUN = 1, DECK_NET_MUSIC = 2, DECK_NET_VOL = 3, DECK_NET_MODE = 4 };

struct DeckNetReq {
  int kind, slot;
  std::string url;
  bool post;
};
struct DeckNetResp {
  int kind, slot, status;  // status < 0 = could not connect / timed out
  std::string body;
  std::string err;         // why it failed (status < 0), for the PC connection popup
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

static std::string deck_net_base;                    // "http://ip:port" of the PC agent (main loop only)

// human-readable reason for a failed connection
static std::string deck_net_why(esp_err_t e, int en) {
  if (en == ECONNREFUSED || en == ECONNRESET)
    return "The PC answered, but the SmartDeck agent isn't listening (agent not running, or a different port).";
  if (en == EHOSTUNREACH || en == ENETUNREACH)
    return "No route to the PC (panel Wi-Fi problem, or the PC is on another network).";
  if (e == ESP_ERR_HTTP_CONNECT || e == ESP_ERR_HTTP_EAGAIN || en == EAGAIN || en == ETIMEDOUT || en == EINPROGRESS)
    return "No answer from this address: the PC's IP may have changed, the PC is asleep/off, "
           "or Windows Firewall blocks the agent.";
  return std::string("Connection failed (") + esp_err_to_name(e) + (en ? ", errno " + std::to_string(en) : "") + ").";
}

static void deck_net_task(void *arg) {
  DeckNetWorker *w = static_cast<DeckNetWorker *>(arg);
  for (;;) {
    DeckNetReq *r = nullptr;
    if (xQueueReceive(w->q, &r, pdMS_TO_TICKS(1000)) != pdTRUE || r == nullptr) {
      if (w->gen != deck_net_gen) break;   // replaced while idle
      continue;
    }
    if (w->gen == deck_net_gen) deck_net_busy_since = esphome::millis() | 1;
    auto *out = new DeckNetResp{r->kind, r->slot, -1, std::string(), std::string(), w->gen};
    esp_http_client_config_t cfg = {};
    cfg.url = r->url.c_str();
    cfg.timeout_ms = 3000;
    cfg.method = r->post ? HTTP_METHOD_POST : HTTP_METHOD_GET;
    cfg.disable_auto_redirect = true;
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (c != nullptr) {
      esp_http_client_set_header(c, "X-Deck-Token", deck_net_token.c_str());
      if (r->post) esp_http_client_set_header(c, "Content-Type", "application/json");
      esp_err_t e = esp_http_client_open(c, r->post ? 2 : 0);
      if (e == ESP_OK) {
        if (!r->post || esp_http_client_write(c, "{}", 2) == 2) {
          if (esp_http_client_fetch_headers(c) >= 0) {
            out->status = esp_http_client_get_status_code(c);
            char buf[512];
            int n;
            while ((n = esp_http_client_read(c, buf, sizeof(buf))) > 0 && out->body.size() < 16384) out->body.append(buf, n);
          } else {
            out->err = "Connected to the PC, but the agent didn't reply in time (weak Wi-Fi or the PC is busy).";
          }
        } else {
          out->err = "Connected, but sending the request failed (Wi-Fi dropped).";
        }
      } else {
        out->err = deck_net_why(e, esp_http_client_get_errno(c));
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

// ---- PC discovery: the agent broadcasts "SDK1 <ip> <port> <hmac>" (UDP 8766) every few seconds, where
// hmac = HMAC-SHA256(pc_token, "SDK1 <ip> <port>"). Only the real agent knows the token, so nobody else can
// point the panel (and its token header) at another machine. Replays just repeat the PC's own address.
static volatile uint32_t deck_net_found_ip = 0;      // network byte order, 0 = nothing heard yet
static volatile int deck_net_found_port = 0;
static volatile uint32_t deck_net_heard_ms = 0;      // last valid announcement

// Same socket: "SDKV <vol> <mute> <hmac>" = the PC volume just changed (headset wheel, Windows...), so the
// panel follows at once instead of on the next 4 s poll. Holds vol | mute << 8, -1 = nothing new.
static std::atomic<int> deck_net_vol_pkt{-1};

// ---- several PCs: every agent that announces itself (SDK2 carries its name) goes into this list; the panel
// talks to the one the user picked (pc_sel = hash of its name, kept across reboots), never "whoever spoke last".
struct DeckPc {
  uint32_t ip;
  int port;
  char name[24];
  uint32_t heard;   // millis() of the last announcement, 0 = empty slot
  bool named;       // came with a name (SDK2); nameless entries are listed under their IP
};
static const int DECK_PC_MAX = 4;
static DeckPc deck_pcs[DECK_PC_MAX] = {};
static portMUX_TYPE deck_pc_mux = portMUX_INITIALIZER_UNLOCKED;

static inline uint32_t deck_pc_hash(const char *s) {   // FNV-1a, never 0
  uint32_t h = 2166136261u;
  for (; *s; s++) h = (h ^ (uint8_t) *s) * 16777619u;
  return h ? h : 1;
}

static void deck_pc_heard(uint32_t ip, int port, const char *name) {
  char nm[24];
  if (name && *name) snprintf(nm, sizeof(nm), "%s", name);
  else { in_addr ia; ia.s_addr = ip; snprintf(nm, sizeof(nm), "%s", inet_ntoa(ia)); }
  uint32_t now = esphome::millis() | 1;
  portENTER_CRITICAL(&deck_pc_mux);
  if (name && *name)   // a named announcement replaces the nameless one this agent also sends (for old panels)
    for (int i = 0; i < DECK_PC_MAX; i++)
      if (deck_pcs[i].heard && !deck_pcs[i].named && deck_pcs[i].ip == ip && deck_pcs[i].port == port) deck_pcs[i].heard = 0;
  int slot = -1, oldest = 0;
  for (int i = 0; i < DECK_PC_MAX; i++) {
    if (deck_pcs[i].heard && strcmp(deck_pcs[i].name, nm) == 0) { slot = i; break; }
    if (slot < 0 && deck_pcs[i].heard == 0) slot = -2 - i;   // remember the first free slot
    if (deck_pcs[i].heard < deck_pcs[oldest].heard) oldest = i;
  }
  if (slot <= -2) slot = -2 - slot;
  else if (slot == -1) slot = oldest;                        // list full: replace the longest-silent PC
  deck_pcs[slot].ip = ip;
  deck_pcs[slot].port = port;
  memcpy(deck_pcs[slot].name, nm, sizeof(nm));
  deck_pcs[slot].heard = now;
  deck_pcs[slot].named = name && *name;
  portEXIT_CRITICAL(&deck_pc_mux);
}

// main loop: number of PCs heard in the last 2 minutes, and a copy of entry i
static inline int deck_pc_list(DeckPc *out) {
  int n = 0;
  uint32_t now = esphome::millis();
  portENTER_CRITICAL(&deck_pc_mux);
  for (int i = 0; i < DECK_PC_MAX; i++)
    if (deck_pcs[i].heard && now - deck_pcs[i].heard < 120000) out[n++] = deck_pcs[i];
  portEXIT_CRITICAL(&deck_pc_mux);
  return n;
}

// the selected PC's name ("" if it hasn't announced itself)
static inline std::string deck_pc_name(uint32_t sel) {
  DeckPc l[DECK_PC_MAX];
  int n = deck_pc_list(l);
  for (int i = 0; i < n; i++)
    if (deck_pc_hash(l[i].name) == sel) return l[i].name;
  return "";
}

// "switch" button: the next PC after the selected one (returns its hash, or sel if there is no other)
static inline uint32_t deck_pc_next(uint32_t sel) {
  DeckPc l[DECK_PC_MAX];
  int n = deck_pc_list(l);
  if (n == 0) return sel;
  int cur = -1;
  for (int i = 0; i < n; i++)
    if (deck_pc_hash(l[i].name) == sel) cur = i;
  return deck_pc_hash(l[(cur + 1) % n].name);
}

static bool deck_net_signed(const std::string &msg, const char *mac) {
  unsigned char h[32];
  if (strlen(mac) != 64 ||
      mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const unsigned char *) deck_net_token.data(),
                      deck_net_token.size(), (const unsigned char *) msg.data(), msg.size(), h) != 0) return false;
  char hex[65];
  for (int i = 0; i < 32; i++) snprintf(hex + 2 * i, 3, "%02x", h[i]);
  unsigned diff = 0;                                  // constant-time compare
  for (int i = 0; i < 64; i++) diff |= (unsigned) (hex[i] ^ mac[i]);
  return diff == 0;
}

static void deck_net_disc_task(void *) {
  int s = -1;
  for (;;) {
    if (s < 0) {
      s = ::socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
      sockaddr_in a = {};
      a.sin_family = AF_INET;
      a.sin_port = htons(8766);
      a.sin_addr.s_addr = htonl(INADDR_ANY);
      if (s < 0 || ::bind(s, (sockaddr *) &a, sizeof(a)) != 0) {
        if (s >= 0) ::close(s);
        s = -1;
        vTaskDelay(pdMS_TO_TICKS(5000));   // Wi-Fi not up yet
        continue;
      }
    }
    char buf[160];
    int n = ::recv(s, buf, sizeof(buf) - 1, 0);
    if (n <= 0) { ::close(s); s = -1; vTaskDelay(pdMS_TO_TICKS(1000)); continue; }
    buf[n] = 0;
    char ip[20] = {0}, mac[70] = {0};
    int port = 0, vol = -1, mute = 0;
    if (sscanf(buf, "SDKV %d %d %69s", &vol, &mute, mac) == 3) {
      if (vol >= 0 && vol <= 100 && (mute == 0 || mute == 1) &&
          deck_net_signed("SDKV " + std::to_string(vol) + " " + std::to_string(mute), mac))
        deck_net_vol_pkt = vol | (mute << 8);
      continue;
    }
    char name[24] = {0};
    std::string msg;
    if (sscanf(buf, "SDK2 %19s %d %23s %69s", ip, &port, name, mac) == 4) {          // with the PC's name
      if (strlen(mac) != 64 || port <= 0 || port > 65535) continue;
      msg = std::string("SDK2 ") + ip + " " + std::to_string(port) + " " + name;
    } else if (sscanf(buf, "SDK1 %19s %d %69s", ip, &port, mac) == 3) {              // older agents
      if (strlen(mac) != 64 || port <= 0 || port > 65535) continue;
      msg = std::string("SDK1 ") + ip + " " + std::to_string(port);
      name[0] = 0;
    } else continue;
    if (!deck_net_signed(msg, mac)) continue;
    in_addr ia;
    if (inet_aton(ip, &ia) == 0) continue;
    // only an address on the panel's own subnet (the PC also announces its WSL/VirtualBox adapters)
    esp_netif_ip_info_t me;
    esp_netif_t *nif = esp_netif_get_default_netif();
    if (nif == nullptr || esp_netif_get_ip_info(nif, &me) != ESP_OK || me.ip.addr == 0) continue;
    if ((ia.s_addr & me.netmask.addr) != (me.ip.addr & me.netmask.addr)) continue;
    if (name[0] == 0) {   // an old agent sends SDK1 and SDK2: drop the nameless copy if a named one has this address
      bool dup = false;
      portENTER_CRITICAL(&deck_pc_mux);
      for (int i = 0; i < DECK_PC_MAX; i++)
        if (deck_pcs[i].heard && deck_pcs[i].named && deck_pcs[i].ip == ia.s_addr && deck_pcs[i].port == port) dup = true;
      portEXIT_CRITICAL(&deck_pc_mux);
      if (dup) continue;
    }
    deck_pc_heard(ia.s_addr, port, name);
  }
}

static inline std::string deck_net_ip_str(uint32_t ip) {
  in_addr ia;
  ia.s_addr = ip;
  return std::string(inet_ntoa(ia));
}

static inline void deck_net_set_host(const std::string &host, int port) {
  deck_net_base = "http://" + host + ":" + std::to_string(port);
}

// main loop: true (once) when the selected PC announces a different address than the one in use.
// sel == 0 (nothing picked yet): adopt the first PC heard and store its hash in sel.
static inline bool deck_net_take_found(uint32_t &sel, uint32_t cur_ip, int cur_port, uint32_t &ip, int &port) {
  DeckPc l[DECK_PC_MAX];
  int n = deck_pc_list(l);
  int pick = -1;
  for (int i = 0; i < n; i++)
    if (deck_pc_hash(l[i].name) == sel) pick = i;
  if (pick < 0)   // nothing picked yet, or the picked PC was renamed: stay on the PC we're using, else the first one
    for (int i = 0; i < n && pick < 0; i++)
      if (l[i].ip == cur_ip && l[i].port == cur_port) pick = i;
  if (pick < 0 && (sel == 0 || cur_ip == 0) && n > 0) pick = 0;
  if (pick < 0) return false;
  sel = deck_pc_hash(l[pick].name);
  deck_net_found_ip = l[pick].ip;
  deck_net_found_port = l[pick].port;
  deck_net_heard_ms = l[pick].heard;
  ip = l[pick].ip;
  port = l[pick].port;
  return ip != cur_ip || port != cur_port;
}

static inline void deck_net_start(const char *token) {
  if (deck_net_resp_q != nullptr) return;
  deck_net_token = token;
  deck_net_resp_q = xQueueCreate(8, sizeof(DeckNetResp *));
  deck_net_spawn();
  xTaskCreatePinnedToCore(deck_net_disc_task, "deck_disc", 4096, nullptr, 3, nullptr, 0);
}

// "Reconnect": drop a worker that is stuck on a dead address and start clean
static inline void deck_net_reconnect() {
  if (deck_net_busy_since != 0 && deck_net_alive < 3) {
    deck_net_gen = deck_net_gen + 1;
    deck_net_spawn();
  }
  deck_net_layout_busy = false;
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
  auto *r = new DeckNetReq{kind, slot, url.size() && url[0] == '/' ? deck_net_base + url : url, post};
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
