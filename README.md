# TWC Wallbox Control

Lokálny posuvník pre Tesla Wall Connector Gen3 cez ESP32-S3 a Home Assistant. Stabilná kombinácia je **ESP 0.1.17 a HA 0.2.29**. Overené na BMW s trojfázovým nabíjaním.

Pohyb posuvníka zadá limit 6–16 A na fázu. Najnovšia hodnota môže nahradiť ešte neodoslanú obnovu. ESP ju odošle v bezpečnom okne RS485 a Home Assistant zobrazí „Odoslané“. V ručnom režime po zápise nenasleduje čítanie registra limitu. Nameraný prúd ukazuje samostatná telemetria Wall Connectora.

## Dokumentácia

- [Komponenty, protokol a HTTP API](docs/ARCHITECTURE.md)
- [Prvé nastavenie, build, OTA a Home Assistant](docs/INSTALLATION.md)
- [Prevádzka, testy a zotavenie](docs/OPERATIONS.md)
- [Živé overenie stabilnej verzie](docs/STABLE.md)
- [Poznámky k vydaniu firmvéru](firmware/RELEASE.md)

`firmware/` zahŕňa sketch a hostiteľské testy. `home-assistant/` obsahuje integráciu, príklad YAML, nástroj na pridanie tlačidla do dashboardu a testy. `tools/` obsahuje klienta podpísaného OTA, ktorý čaká na osobitné potvrdenie slotu.

Repozitár obsahuje zdroje so vzorovými sieťovými adresami. Presný živý podpísaný obraz je v lokálnej zálohe. Prevádzkové heslá, súkromné kľúče, domáci dashboard a databáza HA sú mimo repozitára.
