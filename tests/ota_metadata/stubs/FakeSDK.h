#pragma once
#include <cstdint>
#include <cstddef>
#include <cstring>
#define ESP_OK 0
#define CONFIG_IDF_FIRMWARE_CHIP_ID 0
#define CONFIG_PARTITION_TABLE_OFFSET 0x8000
#define ESP_PARTITION_TABLE_MAX_LEN 0xC00
#define ESP_ARDUINO_VERSION_VAL(a,b,c) (((a)<<16)|((b)<<8)|(c))
#define ESP_ARDUINO_VERSION ESP_ARDUINO_VERSION_VAL(3,3,11)
inline size_t strlcpy(char* dst,const char* src,size_t n){size_t len=strlen(src);if(n){size_t count=len<n-1?len:n-1;memcpy(dst,src,count);dst[count]=0;}return len;}
struct esp_chip_info_t{uint16_t revision;};
struct esp_partition_t{uint32_t address,size;};
inline esp_partition_t running{0x10000,0x140000},nextSlot{0x150000,0x140000};
inline void* esp_flash_default_chip=nullptr;
inline int failure=0,reads=0;inline bool secure=false,encrypted=false;
inline uint32_t lastAddress=0;
inline void esp_chip_info(esp_chip_info_t* c){c->revision=301;}
inline bool esp_secure_boot_enabled(){return secure;}
inline bool esp_flash_encryption_enabled(){return encrypted;}
inline int esp_flash_get_physical_size(void*,uint32_t* size){*size=8*1024*1024;return failure==1?-1:0;}
inline const esp_partition_t* esp_ota_get_next_update_partition(const esp_partition_t*){return failure==2?nullptr:failure==3?&running:&nextSlot;}
inline const esp_partition_t* esp_ota_get_running_partition(){return &running;}
inline int esp_efuse_mac_get_default(uint8_t* mac){for(int i=0;i<6;++i)mac[i]=i;return failure==4?-1:0;}
inline int esp_flash_read(void*,void* data,uint32_t addr,uint32_t length){++reads;lastAddress=addr;memset(data,0xff,length);return failure==5?-1:0;}
struct mbedtls_sha256_context{};
inline void mbedtls_sha256_init(mbedtls_sha256_context*){}
inline void mbedtls_sha256_free(mbedtls_sha256_context*){}
inline int mbedtls_sha256_starts(mbedtls_sha256_context*,int){return failure==6?-1:0;}
inline int mbedtls_sha256_update(mbedtls_sha256_context*,const uint8_t*,size_t){return failure==7?-1:0;}
inline int mbedtls_sha256_finish(mbedtls_sha256_context*,uint8_t* hash){for(int i=0;i<32;++i)hash[i]=i;return failure==8?-1:0;}
