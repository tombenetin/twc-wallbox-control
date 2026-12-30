#include "twc/policy.h"
#include <cassert>
#include <cstring>
int main(){
 uint8_t out[16];
 const uint8_t f8[]={16,100,11,50,9,202,1,6,10,4,8,8,16,60,2,201};
 const uint8_t f10[]={16,100,11,50,9,202,1,6,10,4,8,10,16,60,163,9};
 for(int cap=-1;cap<=32;cap++)for(int a=-1;a<=255;a++){
  bool ok=encode(a,cap,out);
  assert(ok==(cap==16&&(a>=6&&a<=16)));
  if(ok)assert(out[11]==a);if(ok && (a==8||a==10))assert(!memcmp(out,a==8?f8:f10,16));
 }
 for(int t=-1;t<=62;t++)assert(verified(8,8,t,-1,32)==(t>0&&t<=60));
 assert(!verified(8,10,56,-1,32)&&!verified(8,8,56,1,32)&&!verified(8,8,56,0,16));
}
