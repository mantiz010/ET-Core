#pragma once
// Optional read-only hardware metadata for reviewed ArduinoOTA updates.
// Does not start Wi-Fi/OTA, write flash, reserve pins or change existing handlers.
#include <Arduino.h>
#include <ArduinoJson.h>
#include <esp_arduino_version.h>
#include <esp_chip_info.h>
#include <esp_flash.h>
#include <esp_flash_partitions.h>
#include <esp_ota_ops.h>
#include <esp_mac.h>
#include <esp_secure_boot.h>
#include <esp_flash_encrypt.h>
#include <mbedtls/sha256.h>
#include <sdkconfig.h>

class ETCoreOTAInfo {
public:
  // boardId identifies the exact reviewed board/FQBN/menu/wiring profile.
  // It cannot be inferred reliably from the chip family alone.
  bool begin(const char* boardId) {
    valid_ = false;
    if (!boardId || !boardId[0] || strlen(boardId) >= sizeof(board_)) return false;
    for (const char* c = boardId; *c; ++c) if ((unsigned char)*c < 32) return false;
    strlcpy(board_, boardId, sizeof(board_));
    esp_chip_info_t chip{};
    esp_chip_info(&chip);
    revision_ = chip.revision;
    secure_ = esp_secure_boot_enabled();
    encrypted_ = esp_flash_encryption_enabled();
    if (esp_flash_get_physical_size(esp_flash_default_chip, &flash_) != ESP_OK) return false;
    const esp_partition_t* slot = esp_ota_get_next_update_partition(nullptr);
    const esp_partition_t* running = esp_ota_get_running_partition();
    if (!slot || !running || slot->address == running->address || slot->size == 0) return false;
    slot_ = slot->size;
    uint8_t mac[6];
    if (esp_efuse_mac_get_default(mac) != ESP_OK) return false;
    hex(mac, sizeof(mac), identity_);
    uint8_t block[256], hash[32];
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    bool ok = mbedtls_sha256_starts(&ctx, 0) == 0;
    for (uint32_t offset = 0; ok && offset < ESP_PARTITION_TABLE_MAX_LEN; offset += sizeof(block)) {
      ok = esp_flash_read(esp_flash_default_chip, block, CONFIG_PARTITION_TABLE_OFFSET + offset, sizeof(block)) == ESP_OK;
      if (ok) ok = mbedtls_sha256_update(&ctx, block, sizeof(block)) == 0;
    }
    if (ok) ok = mbedtls_sha256_finish(&ctx, hash) == 0;
    mbedtls_sha256_free(&ctx);
    if (!ok) return false;
    hex(hash, sizeof(hash), partitions_);
    valid_ = true;
    return true;
  }

  // Caller sets listenerReady only after ArduinoOTA.begin() and while handle()
  // is being serviced. sha256Password means setPassword() on core >=3.3.1,
  // or an explicitly verified SHA256 setPasswordHash(), never a legacy MD5 hash.
  void append(JsonObject hello, bool listenerReady, bool sha256Password, uint16_t port = 3232) const {
    JsonObject ota = hello["ota"].is<JsonObject>() ? hello["ota"].as<JsonObject>() : hello["ota"].to<JsonObject>();
    ota["type"] = "arduino";
    const bool modern = ESP_ARDUINO_VERSION >= ESP_ARDUINO_VERSION_VAL(3, 3, 1);
    ota["ready"] = valid_ && listenerReady && sha256Password && modern && port && !secure_ && !encrypted_;
    ota["password_protected"] = sha256Password;
    if (modern && sha256Password) ota["auth"] = "sha256";
    else ota.remove("auth");
    ota["port"] = port;
    if (!valid_) return;
    hello["hardware_id"] = identity_;
    JsonObject hw = hello["hardware"].to<JsonObject>();
    hw["board_id"] = board_;
    hw["chip_id"] = CONFIG_IDF_FIRMWARE_CHIP_ID;
    hw["revision"] = revision_;
    hw["flash_bytes"] = flash_;
    hw["slot_bytes"] = slot_;
    hw["partition_sha256"] = partitions_;
    hw["secure_boot"] = secure_;
    hw["flash_encryption"] = encrypted_;
  }
private:
  static void hex(const uint8_t* bytes, size_t size, char* out) {
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < size; ++i) { out[2*i] = digits[bytes[i] >> 4]; out[2*i+1] = digits[bytes[i] & 15]; }
    out[2*size] = 0;
  }
  bool valid_ = false, secure_ = false, encrypted_ = false;
  uint32_t flash_ = 0, slot_ = 0;
  uint16_t revision_ = 0;
  char board_[97]{}, identity_[13]{}, partitions_[65]{};
};
