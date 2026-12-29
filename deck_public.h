#pragma once
// Public firmware: the pairing key isn't compiled in. SmartDeck Setup (deck_setup.py) writes a new one into this slot
// of the firmware file on the owner's PC, right before it installs it over USB. All dots = never paired.
#include <string>
#define DECK_KEY_LEN 43
__attribute__((used)) static const volatile char DECK_KEY_SLOT[] = "SMARTDECK-KEY[" "..........................................." "]";
static inline const char *deck_public_key() {
  static std::string key;
  if (key.empty())
    for (int i = 0; i < DECK_KEY_LEN; i++) key += (char) DECK_KEY_SLOT[14 + i];
  return key.c_str();
}
static inline bool deck_public_paired() { return deck_public_key()[0] != '.'; }
