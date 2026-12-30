#pragma once
#include <stdint.h>
#include <stddef.h>
static int diagnosticAmps=0;
static bool usedTrial[3]={false,false,false};
inline bool permitted(int amps){return (amps>=6 && amps<=16)||(amps>=3 && amps<=5 && amps==diagnosticAmps);}
inline bool verified(int amps,int actual,int ttl,int inhibit,int reported){
 return permitted(amps)&&actual==amps&&ttl>0&&ttl<=60&&inhibit<=0&&inhibit>=-1&&reported==32;
}
inline bool encode(int amps,int cap,uint8_t (&buf)[16]){
 if(cap!=16||!permitted(amps))return false;
 uint8_t b[]={16,100,11,50,9,202,1,6,10,4,8,(uint8_t)amps,16,60};
 uint16_t crc=65535;
 for(int i=0;i<14;i++){
   crc^=buf[i]=b[i];
   for(int j=0;j<8;j++)crc=(crc>>1)^((crc&1)?0xa001:0);
 }
 buf[14]=crc&255;buf[15]=crc>>8;return true;
}
