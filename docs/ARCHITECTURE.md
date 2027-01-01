# Architektúra

```mermaid
flowchart LR
    UI[Posuvník HA] --> HA[Integrácia twc_manual]
    HA -->|Lokálne HTTP Digest| ESP[ESP32-S3]
    ESP -->|RS485 dočasný limit| TWC[Wall Connector Gen3]
    TWC -->|AC napájanie| EV[Vozidlo]
    TWC -->|HTTP vitals| HA
```

ESP prijíma známe rámce, sleduje stav linky a vysiela iba v očakávanom okne. Nastavenie je 115200 baud, 8N1. UART vysielací pin je GPIO17, prijímací pin GPIO18 a povolenie RS485 budiča GPIO21. Overené použitie je Waveshare ESP32-S3-RS485-CAN a Wall Connector s dielom `1529455-02-D` a firmvérom `26.42.0+ga30347a18b9893`. Zmeny elektrického zapojenia ani konfigurácie wallboxu nie sú súčasťou tohto projektu.

Priamy zápis nastavuje limit na 60 sekúnd. ESP od verzie 0.1.19 ukladá naposledy vyslaný limit a pri potvrdených podmienkach nabíjania ho obnovuje približne každých 24 sekúnd. Nová hodnota má prednosť pred obnovou, ktorá ešte nezačala vysielať. Po reštarte ESP čaká na expiráciu predošlého limitu a overí konfiguráciu a stav wallboxu. Chyba linky alebo explicitné vypnutie regulácie obnovu zastaví. Pri dlhšom výpadku ESP alebo RS‑485 môže Wall Connector znova ponúknuť inštalačný strop. Vozidlo môže odoberať menej.

## HTTP API ESP32

Príkazy vyžadujú Digest používateľa `monitor`. Príkazy viazané na reláciu posielajú aktuálne `X-TWC-Boot`. `boot_id` sa číta zo statusu a pri reštarte sa zmení.

| Metóda a cesta | Funkcia |
|---|---|
| `GET /`, `GET /log` | Diagnostika RX, verzie, Wi-Fi a OTA |
| `GET /api/v1/status` | Údaje o linke, možnostiach, uloženom limite a poslednom príkaze |
| `POST /api/v1/control/arm` | Povolenie riadenia s kontrolou predpokladov |
| `POST /api/v1/control/disarm` | Vypnutie regulácie |
| `POST /api/v1/limit` | Ohraničený limit s UUID a hodnotou ampérov |
| `POST /api/v1/charge/start`, `/stop` | Samostatné povely nabíjania s pôvodnými podmienkami |
| `POST /api/v1/reboot` | Reštart ESP s kontrolou stavu |
| `POST /api/v1/reboot/force` | Nútený reštart ESP aj pri poruche regulácie |
| `POST /ota/upload`, `/ota/confirm`, `/ota/rollback` | Podpísaná OTA, potvrdenie a návrat |

Priamy limit používa hlavičky `X-TWC-Direct: 1` a `X-TWC-Deadline`. Čas je vo vzťahu k uptime príslušného bootu. Integrácia tvorí nový UUID pre novú požiadavku. Opätovný dotaz na identický zaznamenaný príkaz ho nevysiela druhýkrát. Nová hodnota nahrádza starú iba pred začiatkom TX.

Pri chybe sa doterajší limit môže prestať obnovovať. Potvrdená expirácia starej hodnoty, nejasný zápis a platnosť okna sú odlišné stavy. ESP rozlišuje ticho na linke od očakávaných rámcov, ktoré neposkytli správne časovaný pár.
