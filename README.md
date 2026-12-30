# TWC Wallbox Control

Lokálne nastavenie nabíjacieho prúdu Tesla Wall Connector Gen3 cez ESP32-S3 a Home Assistant. Stabilná dvojica **ESP 0.1.17 a HA 0.2.29** bola overená pri trojfázovom nabíjaní vrátane zmien po vyše piatich minútach bez pohybu posuvníka.

## Overená zostava

| Komponent | Model alebo verzia |
|---|---|
| RS485 doska | Waveshare ESP32-S3-RS485-CAN |
| Nabíjačka | Tesla Wall Connector Gen3, diel `1529455-02-D` |
| Firmware Wall Connectora | `26.42.0+ga30347a18b9893` |
| Firmware ESP32 | `0.1.17-baseline-ota` |
| Integrácia Home Assistant | `twc_manual` 0.2.29 |

Posuvník nastavuje strop 6–16 A na fázu. „Odoslané“ znamená, že ESP vyslal príkaz po RS485. Skutočný odber ukazuje telemetria Wall Connectora. Pri výpadku pravidelnej obnovy môže limit vypršať a Wall Connector môže znova povoliť svoj inštalačný strop.

- [Inštalácia a OTA](docs/INSTALLATION.md)
- [Hardvér, správanie a HTTP API](docs/ARCHITECTURE.md)
