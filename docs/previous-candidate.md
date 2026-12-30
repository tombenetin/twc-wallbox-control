# Kandidát · ESP 0.1.16 a HA 0.2.28

Používateľ potvrdil živé zmeny prúdu aj po dlhšej nečinnosti. Overený je tiež nútený reštart cez API bez zásahu do napájania, vrátane zmeny boot ID. Pri teste sa HTTP vrátilo po 181,7 s. Firmware 0.1.16 je potvrdený v slote app0. Predchádzajúci obraz bol v slote app1.

Priamy posuvník vzťahuje stavy na lokálne vyslanie RS485. Odoslaný limit má hardvérovú platnosť 60 s a HA ho obnovuje. Dynamická automatizácia nebola súčasťou živého overenia tejto stabilnej kombinácie.

Lokálna záloha obsahuje presný podpísaný obraz a príslušné zdroje, bez prevádzkových hesiel a podpisového súkromného kľúča. Z koreňa pracovného projektu over súbory príkazom `sha256sum -c backups/twc-candidate-016-direct-0228/SHA256SUMS`.
