# Zmeny

## ESP 0.1.20 · HA 0.2.32

- Arduino ESP32 3.3.13 opravuje súbeh Digest prihlásení pre prehliadač a HA. Po podpísanej OTA obe relácie vrátili HTTP 200 aj pri opakovanom načítaní.
- Konfigurácia HA obsahuje príklad regulácie z prebytkov a panel s ovládaním. Pri novej inštalácii sa solárna automatizácia zapína ručne.
- Na nasadenom ESP bol potvrdený OTA slot, zdravý príjem RS‑485 aj podpora štartu a zastavenia. Živý štart a stop na 0.1.20 zatiaľ nebol overený.

## ESP 0.1.19 · HA 0.2.31

- ESP ukladá posledný priamy limit a pri nabíjaní ho obnovuje približne každých 24 sekúnd. Čerstvá zmena môže nahradiť čakajúcu obnovu. HA ponechá obnovu na ESP, ktoré túto funkciu ohlási.
- Testy pokrývajú obnovu bez HA, prednosť nového limitu, štart s uloženou hodnotou a zastavenie obnovy pri poruche.

## ESP 0.1.18 · HA 0.2.30

- Opakované zmeškanie okna pri čítaní expirácie na zdravej linke vedie k ďalšiemu diagnostickému pokusu. Zápis čaká na overenie expirácie a konfigurácie. Regresia pokrýva aj nasledujúci nový priamy zápis.
