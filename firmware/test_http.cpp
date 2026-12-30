#include <ArduinoJson.h>
#include <iostream>
#include <iterator>
int main(){
 std::string data((std::istreambuf_iterator<char>(std::cin)),{});
 JsonDocument j;
 auto e=deserializeJson(j,data);
 std::cout<<e.c_str()<<" object="<<j.is<JsonObject>()<<"\n";
 return e||!j.is<JsonObject>();
}
