# Stable · ESP 0.1.17 a HA 0.2.29

Živý test potvrdil 13 A nastavených o 17:40:33 s obnovami aj po viac než piatich minútach bez pohybu. Potom boli odoslané nové požiadavky 7 → 15 → 7 A. Meraný odber na fázach reagoval približne 12,6 → 6,6 → 14,6 → 6,6 A. Diagnostika pri overení ukázala zdravú linku a nulový počet UART chýb. Firmware beží ako potvrdený obraz v app1.

Priamy režim označí rámec ako odoslaný po lokálnom TX. HA dočasný limit obnovuje, kým regulácia beží. Dynamická automatizácia nebola súčasťou živého overenia. Nútený reštart zostal súčasťou firmware, živý návrat po jeho použití bol samostatne overený v predchádzajúcej 0.1.16.

Táto lokálna záloha obsahuje presný podpísaný obraz a zdroje, bez prevádzkových hesiel a podpisového súkromného kľúča. Z koreňa pracovného projektu súbory overíš príkazom `sha256sum -c backups/twc-known-good-017-direct-0229/SHA256SUMS`.
