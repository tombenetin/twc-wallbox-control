# Inštalácia

## Konfigurácia

Zdroj používa rezervované ukážkové IP adresy a ukážkovú MAC. Pred zostavením ich nastav pre svoju LAN.

| Hodnota | Súbory |
|---|---|
| ESP `192.0.2.207` | `home-assistant/twc_manual/client.py`, `tools/wallbox.py` |
| Wall Connector `192.0.2.140` | `firmware/twc/control.h`, HA klient, HA deploy a OTA nástroj |
| HA host `192.0.2.224` | `home-assistant/deploy.sh` |
| MAC `02:00:00:00:00:01` | `home-assistant/twc_manual/client.py` |

Integrácia číta Digest heslo zo súboru `.twc-monitor` v konfigurácii HA. OTA klient používa lokálny súbor `~/.config/twc-monitor/monitor`. ESP používa lokálne nastavenia uložené v zariadení. Prevádzkové prístupové údaje neukladaj do Git. Verejný kľúč v zdroji je dôveryhodný verifikačný kľúč tejto inštalácie. Podpisový súkromný kľúč musí zostať mimo repozitára.

## Zostavenie a testy

Použi Arduino CLI, platformu ESP32 3.3.7 a ArduinoJson 7.4.2. Sketch je v `firmware/twc/`. Build skript vyberá ESP32-S3, USB CDC a 16 MB flash. Hostiteľský test používa C++17 a ArduinoJson z lokálneho adresára knižníc.

```bash
cd firmware
bash build.sh
python3 mock.py
cd ../home-assistant
python3 test_slider.py -v
bash -n deploy.sh
```

## Home Assistant

Skopíruj `twc_manual/` do `custom_components/twc_manual`. Nastav `twc_manual: {}` a pristav YAML z `package.example.yaml` podľa existujúcich entít. Príklad obsahuje posuvník, pravidelný cyklus, ovládanie ručného režimu a servisné tlačidlá. HA musí mať príslušné senzory Wall Connectora a pre dynamiku sieťové watty `sensor.energy_total`. Dynamický režim vyžaduje samostatné nastavenie a živé overenie.

`deploy.sh` je migračný skript pre už existujúcu inštaláciu HA Supervised. Očakáva predchádzajúcu verziu HA 0.2.28, príslušný balík, existujúci dashboard Domov a neaktívny wallbox. Zálohuje integráciu, YAML aj dashboard, vykoná kontrolu konfigurácie a reštartuje Core. Skript `add-force-reboot-card.py` pridáva tlačidlo k existujúcemu posuvníku.

## OTA

Použi podpísaný **app-only** obraz zostavený pre túto dosku a schému partícií. Presný podpísaný obraz stabilného nasadenia ostáva v lokálnej zálohe vrátane manifestu. Pre inštalátor vlož obraz, podpis a `ota-manifest.json` do `firmware/`. Názvy súborov a hash musia sedieť s manifestom. `tools/install.py` je pripravený pre prechod z potvrdenej 0.1.16 na 0.1.17. OTA klient overuje podpis podľa kľúča zo sketchu.

```bash
python3 tools/install.py
python3 tools/install.py --upload
```

Upload spusti pri pozastavenom nabíjaní. Nezávislé vitals musia hlásiť otvorený stykač a odber pod 1 A na všetkých fázach. Kábel môže zostať zapojený. Po štarte over verziu, rast počtu CRC rámcov, stav `pending_verify` a dostupnosť návratu. Potom použi Digest `POST /ota/confirm` s `X-TWC-Diagnostic: vehicle-connected-idle` pri zapojenom neaktívnom vozidle alebo `vehicle-unplugged` pri odpojenom. Skontroluj stav `valid`.

Ak sa nový slot správa nejasne, potvrdenie pozastav. K dispozícii je pôvodný `POST /ota/rollback`, pokiaľ ho stav ESP a wallboxu dovoľuje. Pri nedostupnom HTTP OTA ani API reštart nie sú doručiteľné.
