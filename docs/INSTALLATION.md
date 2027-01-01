# Inštalácia

## Prepojenie cez RS-485

ESP32 a Wall Connector prepoj dvojvodičovým tieneným krúteným párom. Na doske Waveshare použi port **RS-485**, na Wall Connectore komunikačnú svorkovnicu na zadnej strane. Zapojenie a polaritu over podľa označenia svoriek. Prácu vo vnútri wallboxu zver kvalifikovanému elektrikárovi, ktorý pred otvorením vypne napájanie na ističi.

Tesla na tlačenej strane **57** zobrazuje zväčšený detail svorkovnice a vedenie kábla. Oficiálny postup na tejto strane je určený pre elektromer Tesla. [Schéma v európskom inštalačnom manuáli Tesla](https://energylibrary.tesla.com/docs/Public/Charging/WallConnector/Gen3/Install/3PT2/EMEA/Wall-Connector-3-Install-Manual-en-GB.pdf#page=58)

## 1. ESP32

Použi Waveshare ESP32-S3-RS485-CAN a kompatibilný Tesla Wall Connector Gen3 s inštalačným stropom 16 A. Piny, rýchlosť a podporované správanie sú v [architektúre](ARCHITECTURE.md). V `firmware/twc/control.h` nahraď `192.0.2.140` IP adresou Wall Connectora.

Raz pre každú inštaláciu vytvor vlastný OTA podpisový kľúč. Príkazy spusti v Bash z koreňa repozitára.

```bash
twc_key="$HOME/.config/twc-ota/signing.key"
mkdir -p "$(dirname "$twc_key")"
(umask 077; set -o noclobber; openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:prime256v1 > "$twc_key")
bash tools/configure-ota-key.sh "$twc_key"
```

Súkromný kľúč zálohuj mimo Gitu. Pre ďalšie buildy použi ten istý kľúč. Skript chráni existujúcu lokálnu hlavičku pred prepísaním.

V Arduino CLI nainštaluj platformu ESP32 3.3.13 a knižnicu ArduinoJson 7.4.2. Prvýkrát nahraj firmware cez USB. Cestu k portu zistíš cez `arduino-cli board list`.

```bash
bash firmware/build.sh /dev/ttyACM0
```

Na sériovej konzole (115200 baud) zadaj `wifi` a vyplň údaje siete. ESP vygeneruje vlastné Digest heslo. Príkaz `token` ho zobrazí. Lokálna IP adresa sa zobrazí po pripojení. HTTP port nechaj v dôveryhodnej LAN, pretože Digest nešifruje prenos.

## 2. Home Assistant

1. V `home-assistant/twc_manual/client.py` nastav IP adresy ESP a Wall Connectora a MAC adresu ESP. Nájdeš ju ako `device_id` v `GET /api/v1/status` na ESP po prihlásení Digest používateľom `monitor`.
2. Skopíruj `twc_manual/` do `custom_components/twc_manual` v konfigurácii HA. Do súboru `.twc-monitor` v koreňovom adresári konfigurácie vlož iba Digest heslo z ESP. Súbor sprístupni iba účtu HA.
3. Načítaj `home-assistant/package.example.yaml` ako balík HA. V `twc_manual/__init__.py` nastav `CONTACTOR` na entitu, ktorá je `on` pri zopnutom stykači. Skontroluj konfiguráciu a reštartuj HA.
4. Pridaj na dashboard `input_number.wallbox_prud`, `sensor.twc_manual_status` a podľa potreby `button.wallbox_esp_force_restart`. Pri nabíjaní zmeň strop, over odber a zopakuj skúšku po piatich minútach. Na ovládanie nabíjania a automatizácie môžeš použiť [vzor panela](../home-assistant/dashboard.example.yaml).

### Nabíjanie z prebytkov

Načítaj aj `home-assistant/solar-700w.example.yaml` ako samostatný balík. Uprav entitu stykača na rovnaký identifikátor ako v integrácii. `sensor.energy_total` musí udávať výkon vo wattoch, s kladným znamienkom pri odbere zo siete a záporným pri dodávke. Zapni **Wallbox nabíjanie z prebytkov** a prípadnú staršiu reguláciu vypni. Pri 6 A môže nabíjanie pokračovať aj s odberom zo siete.

## 3. Aktualizácia OTA

Pozastav nabíjanie. V lokálnom `/api/1/vitals` Wall Connectora over otvorený stykač a odber pod 1 A na každej fáze. Pre odpojené vozidlo nastav `mode=vehicle-unplugged`.

```bash
bash firmware/build.sh
app=firmware/build/twc.ino.bin
esp=http://192.0.2.207  # Nahraď adresou svojho ESP.
mode=vehicle-connected-idle
openssl dgst -sha256 -sign "$twc_key" -out "$app.sig" "$app"
curl --fail-with-body --digest -u monitor \
  -H "X-TWC-Diagnostic: $mode" \
  -H "X-Firmware-Size: $(wc -c < "$app" | tr -d '[:space:]')" \
  -H "X-Firmware-SHA256: $(openssl dgst -sha256 -r "$app" | cut -d ' ' -f1)" \
  -H "X-Firmware-Signature: $(xxd -p "$app.sig" | tr -d '\n')" \
  -F "firmware=@$app" "$esp/ota/upload"
```

Po návrate skontroluj cez `GET /` verziu, rast počtu CRC rámcov a stav `pending_verify`. Potvrď až po úspešnej kontrole a pri neaktívnom wallboxe.

```bash
curl --fail-with-body --digest -u monitor -X POST \
  -H "X-TWC-Diagnostic: $mode" "$esp/ota/confirm"
```

Podobne funguje `POST /ota/rollback`, pokiaľ je predchádzajúci slot dostupný a firmware dovolí návrat.
