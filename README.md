# TWC Wallbox Control

Lokálne nastavenie nabíjacieho prúdu Tesla Wall Connector Gen3 cez ESP32-S3 a Home Assistant. Stabilná dvojica **ESP 0.1.17 a HA 0.2.29** bola overená pri trojfázovom nabíjaní vrátane zmien po vyše piatich minútach bez pohybu posuvníka.

Posuvník nastavuje strop 6–16 A na fázu. „Odoslané“ znamená, že ESP vyslal príkaz po RS485. Skutočný odber ukazuje telemetria Wall Connectora. Pri výpadku pravidelnej obnovy môže limit vypršať a Wall Connector môže znova povoliť svoj inštalačný strop.

- [Inštalácia a OTA](docs/INSTALLATION.md)
- [Hardvér, správanie a HTTP API](docs/ARCHITECTURE.md)
