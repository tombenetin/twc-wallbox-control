#include "twc/reboot_guard.h"
#include <cassert>
int main(){
 JsonDocument j;
 assert(!parkedForUpdate(j,false));
 j["vehicle_connected"]=true;j["contactor_closed"]=false;j["current_alerts"].to<JsonArray>();
 for(auto k:{"currentA_a","currentB_a","currentC_a","vehicle_current_a"})j[k]=0.4;
 assert(parkedForUpdate(j,true)&&!parkedForUpdate(j,false));
 assert(parkedForReboot(j));
 assert(staleKnownLeaseForReboot(15,75000,false));
 assert(!staleKnownLeaseForReboot(15,74999,false));
 assert(!staleKnownLeaseForReboot(-1,76000,false));
 assert(!staleKnownLeaseForReboot(15,76000,true));
 j["contactor_closed"]=true;assert(!parkedForUpdate(j,true)&&!parkedForReboot(j));
 j["contactor_closed"]=false;j["currentB_a"]=9.9;assert(!parkedForUpdate(j,true)&&!parkedForReboot(j));
 j["currentB_a"]=0;j["vehicle_connected"]=false;assert(parkedForUpdate(j,false));
 j["current_alerts"].add(1);assert(!parkedForUpdate(j,false));
}
