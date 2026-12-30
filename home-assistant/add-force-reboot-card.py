import json
import os
from pathlib import Path
import sys
import tempfile

ENTITY = "button.wallbox_esp_force_restart"
SLIDER = "input_number.wallbox_prud"
PACKAGE_ANCHOR = "          - action: twc_manual.reboot_esp\n"


def install_button(package, dashboard, fragment):
    if ENTITY not in package:
        if package.count(PACKAGE_ANCHOR) != 1:
            raise ValueError("Expected one existing Wallbox restart button")
        package = package.replace(PACKAGE_ANCHOR, PACKAGE_ANCHOR + fragment.rstrip() + "\n")

    sections = [
        section["cards"]
        for view in dashboard["data"]["config"]["views"]
        for section in view.get("sections", [])
        if any(card.get("entity") == SLIDER for card in section.get("cards", []))
    ]
    if len(sections) != 1:
        raise ValueError("Expected one Wallbox slider section")
    cards = sections[0]
    if not any(card.get("entity") == ENTITY for card in cards):
        index = next(i for i, card in enumerate(cards) if card.get("entity") == SLIDER)
        cards.insert(index + 1, {
            "type": "tile",
            "entity": ENTITY,
            "name": "Nútený reštart ESP32",
            "icon": "mdi:restart-alert",
            "tap_action": {
                "action": "perform-action",
                "perform_action": "twc_manual.force_reboot_esp",
                "confirmation": {"text": "Reštartovať ESP32 wallboxu?"},
            },
        })
    return package, dashboard


def write_atomic(path, content):
    stat = path.stat()
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as handle:
        handle.write(content)
        os.fchmod(handle.fileno(), stat.st_mode & 0o777)
        os.fchown(handle.fileno(), stat.st_uid, stat.st_gid)
    Path(handle.name).replace(path)


if __name__ == "__main__":
    package, dashboard, fragment = map(Path, sys.argv[1:])
    yaml, data = install_button(package.read_text(), json.loads(dashboard.read_text()), fragment.read_text())
    write_atomic(package, yaml)
    write_atomic(dashboard, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
