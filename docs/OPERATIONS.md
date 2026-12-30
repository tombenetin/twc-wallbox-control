# Prevádzka a diagnostika

## Ručný posuvník

Zvolený limit smie byť 6–16 A na fázu. Pri bežnej ručnej zmene sa držanie aktivuje posuvníkom. Home Assistant priebežne obnovuje poslednú hodnotu. Pri spracovaní predošlého príkazu sa uplatňuje najnovšie aktuálne nastavenie. „Odoslané“ vznikne po dokončení TX. Pre úspešnosť sleduj namerané `currentA_a`, `currentB_a` a `currentC_a` zo samostatnej telemetrie.

Keď sa obnova zastaví, v statuse pozri `link_state`, `control.reason`, `last_command.status` a vek posledného vyslaného limitu. Ak bol zápis nejasný, pred ďalšou zmenou treba vyriešiť pôvodný stav. Pri jednoduchej kolízii termínu sa neskúša znova nejasný zápis. Omeškané čítanie expirácie možno raz zopakovať.

## Nútený reštart

V HA použije správca tlačidlo **Nútený reštart ESP32** vedľa posuvníka. API `POST /api/v1/reboot/force` potrebuje overený Digest a aktuálne boot ID v `X-TWC-Boot`. Príkaz je určený pre poruchy regulácie aj evidovaný starý limit. Aktivita OTA alebo nepotvrdený slot má vlastnú ochranu. Úspech potvrdí až zmena boot ID po návrate HTTP. Reštart sa týka ESP, wallbox sa tým nevypne. Po výpadku ESP môže časovaný limit vypršať.

## Dynamika

Staršia Tesla BLE automatizácia zapisovala priamo do entity auta. Táto integrácia používa sieťový výkon, napätie a prúd na troch fázach a počíta strop pre Wall Connector v `power.py`. Pri nedostatku výkonu sa používa hranica 6 A a samostatná voľba minima zo siete. Vypnutie regulácie samo nezastaví nabíjanie.

Riadenie FVE nie je súčasťou priznania stability pre ručný posuvník. Pred jeho použitím over správanie pri prechode z ručného režimu a bez dostatočného prebytku.

## Akceptačný test ručného režimu

Pri nabíjaní zvoľ hodnotu pod súčasným odberom, over pokles na všetkých fázach, potom nechaj posuvník bez pohybu aspoň päť minút. Sleduj obnovy a odber. Nakoniec zmeň hodnotu opäť a over odoslanie a fyzickú zmenu. Tento postup pokrýva obnovu po viac ako jednom 60-sekundovom intervale.
