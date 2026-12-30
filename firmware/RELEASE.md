# Kandidát ESP 0.1.17 a HA 0.2.29

Pri živej skúške 0.1.16 sa posledná obnova 10 A odoslala o 13:57:46. HA zastavil reguláciu o 13:58:25 po prechode ESP do zotavenia. Krátko po 13:58:46 dočasný limit vypršal a odber sa vrátil približne na 15,5 A na fázu. Počítadlo UART bolo nulové. Diagnostika zobrazila `poll_sequence`; neuchovala prvú príčinu prechodu do karantény.

0.1.17 rozlišuje ticho na linke od neprítomnosti správne časovaného páru. Ak ESP priebežne prijíma jednotlivé očakávané CRC-validné rámce, zmeškaný pár iba odoberie vysielacie okno. Na zápis je stále potrebný úplný očakávaný pár v pôvodnom časovaní a zdravý stav. Skutočné ticho, UART chyba, neočakávaný rámec aj rozbitá sekvencia počas zbierania dôkazu zotavenia majú naďalej vlastné blokovacie podmienky.

Hostiteľský scenár overuje priebežný príjem bez páru, nulový TX bez páru a následné skutočné ticho. Živý test dlhodobej obnovy zatiaľ neprebehol. HA 0.2.29 pridáva podporu identifikátora 0.1.17. Nútený reštart a tlačidlo ostávajú k dispozícii.
