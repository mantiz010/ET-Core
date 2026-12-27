#include <cassert>
#include <iostream>
#include "ETCoreOTAInfo.h"
int main(){
 ETCoreOTAInfo m;JsonDocument d;auto h=d.to<JsonObject>();
 m.append(h,true,true);assert(!h["ota"]["ready"].as<bool>());assert(h["hardware"].isNull());
 h["ota"]["hostname"]="keep-this-host";assert(m.begin("reviewed-bench"));m.append(h,true,true);assert(h["ota"]["hostname"]=="keep-this-host");
 assert(h["ota"]["ready"].as<bool>());assert(h["hardware"]["flash_bytes"].as<uint32_t>()==8*1024*1024);
 assert(h["hardware"]["revision"].as<int>()==301);assert(h["hardware"]["chip_id"].as<int>()==0);
 assert(h["hardware"]["slot_bytes"].as<uint32_t>()==nextSlot.size);
 assert(h["hardware_id"]=="000102030405");assert(reads==12);assert(lastAddress==0x8b00);
 assert(h["hardware"]["partition_sha256"]=="000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f");
 m.append(h,false,true);assert(!h["ota"]["ready"].as<bool>());
 m.append(h,true,false);assert(!h["ota"]["ready"].as<bool>());
 m.append(h,true,true,0);assert(!h["ota"]["ready"].as<bool>());
 for(int f=1;f<=8;++f){failure=f;assert(!m.begin("reviewed-bench"));m.append(h,true,true);assert(!h["ota"]["ready"].as<bool>());}
 failure=0;secure=true;assert(m.begin("reviewed-bench"));m.append(h,true,true);assert(!h["ota"]["ready"].as<bool>());
 secure=false;encrypted=true;assert(m.begin("reviewed-bench"));m.append(h,true,true);assert(!h["ota"]["ready"].as<bool>());
 encrypted=false;assert(!m.begin(""));assert(!m.begin(nullptr));assert(!m.begin("bad\nprofile"));
 std::cout<<"Metadata contract and failure gates passed (mock SDK; no hardware).\n";
}
