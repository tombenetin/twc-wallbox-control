# TWC Wallbox Control

Lokálne riadenie Tesla Wall Connector Gen3 cez ESP32-S3 a Home Assistant. Posuvník nastavuje limit **6–16 A na fázu**. ESP32 uchová posledný úspešne vyslaný limit a počas nabíjania ho obnovuje aj pri výpadku Home Assistanta.

Voliteľná automatizácia prebytkov upravuje posuvník každých **10 sekúnd** o **1 A za každých celých 700 W** dodávky alebo odberu. Z panela HA možno aj spustiť alebo zastaviť nabíjanie.

## Overená zostava

| Komponent | Model alebo verzia |
|---|---|
| RS‑485 doska | Waveshare ESP32-S3-RS485-CAN |
| Wallbox | Tesla Wall Connector Gen3, diel `1529455-02-D` |
| Firmware Wall Connectora | `26.42.0+ga30347a18b9893` |
| Firmware ESP32 | `0.1.20-baseline-ota` |
| Home Assistant | Integrácia `twc_manual` 0.2.32 |

„Odoslané“ označuje vyslanie rámca po RS‑485. Skutočný prúd ukazuje telemetria Wall Connectora. Pri dlhšom výpadku ESP alebo RS‑485 môže časovaný limit vypršať a Wall Connector môže znova povoliť inštalačný strop.

- [Zapojenie, inštalácia a OTA](docs/INSTALLATION.md)
- [Správanie a HTTP API](docs/ARCHITECTURE.md)
- [Zmeny a výsledky overenia](CHANGELOG.md)
- [Licencia MIT](LICENSE)
