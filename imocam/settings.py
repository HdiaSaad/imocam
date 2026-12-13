"""Settings the owner can change from the Paramètres tab.

config.toml stays the base (and the only place for the camera and access passwords);
changes made in the page are kept in data/settings.json and override it. To offer a
new setting, add one entry to SPECS: the page builds its form from describe().
"""
from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from .config import Config

log = logging.getLogger(__name__)


class SettingsError(Exception):
    """A change was refused (message shown to the owner)."""


@dataclass(frozen=True)
class Spec:
    label: str
    unit: str
    kind: type          # int, float or bool
    minimum: float = 0
    maximum: float = 0
    help: str = ""


SPECS: dict[str, Spec] = {
    "disk_cap_gb": Spec("Espace maximum pour les clips", "Go", float, 1, 2000,
                        "Au-delà, les clips les plus anciens sont supprimés de ce PC."),
    "poll_seconds": Spec("Vérifier les nouveaux clips toutes les", "secondes", int, 30, 3600,
                         "Plus court = clips visibles plus vite, un peu plus de travail pour la caméra."),
    "notify_on_detection": Spec("Notification sur ce PC à chaque détection", "", bool,
                                help="Une notification Windows environ une minute après chaque "
                                     "mouvement détecté. Rien ne sort de chez toi."),
    "lan_access": Spec("Accès depuis les autres appareils", "", bool),
}
NEEDS_LAN_IP = "définir lan_ip et web_password dans config.toml"


def _help(key: str, spec: Spec, cfg: Config) -> str:
    if key != "lan_access":
        return spec.help
    if not cfg.lan_ip:
        return f"Indisponible : {NEEDS_LAN_IP}."
    return (f"Les autres appareils ouvrent http://{cfg.lan_ip}:{cfg.web_port} "
            "(mot de passe demandé). Désactivé : seul ce PC voit la caméra.")


def _check(key: str, value) -> float | int:
    spec = SPECS.get(key)
    if spec is None:
        raise SettingsError(f"réglage inconnu : {key}")
    if spec.kind is bool:
        if not isinstance(value, bool):
            raise SettingsError(f"{spec.label} : oui ou non attendu")
        return value
    ok_type = (isinstance(value, (int, float)) if spec.kind is float else isinstance(value, int))
    if isinstance(value, bool) or not ok_type:
        raise SettingsError(f"{spec.label} : nombre {'entier ' if spec.kind is int else ''}attendu")
    if not spec.minimum <= value <= spec.maximum:
        raise SettingsError(f"{spec.label} : entre {spec.minimum:g} et {spec.maximum:g} {spec.unit}")
    return spec.kind(value)


class Settings:
    def __init__(self, base: Config):
        self._base = base
        self._file = Path(base.data_dir) / "settings.json"
        self._lock = threading.Lock()
        self._values = self._load()
        self._listeners: list[Callable[[dict], None]] = []

    def _load(self) -> dict:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        values = {}
        for key, value in (raw.items() if isinstance(raw, dict) else ()):
            try:
                values[key] = _check(key, value)
            except SettingsError as e:  # edited by hand: ignore that line only
                log.warning("settings.json: ignored %s (%s)", key, e)
        return values

    def config(self) -> Config:
        with self._lock:
            return replace(self._base, **self._values)

    def describe(self) -> list[dict]:
        cfg = self.config()
        return [{"key": k, "label": s.label, "unit": s.unit, "help": _help(k, s, cfg),
                 "kind": s.kind.__name__, "integer": s.kind is int, "min": s.minimum, "max": s.maximum,
                 "value": getattr(cfg, k), "default": getattr(self._base, k)}
                for k, s in SPECS.items()]

    def update(self, changes: dict) -> None:
        if not isinstance(changes, dict) or not changes:
            raise SettingsError("aucun réglage reçu")
        checked = {k: _check(k, v) for k, v in changes.items()}  # all or nothing
        if checked.get("lan_access") and not self._base.lan_ip:
            raise SettingsError(f"Accès depuis les autres appareils : {NEEDS_LAN_IP}")
        with self._lock:
            values = {**self._values, **checked}
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._file.with_suffix(".tmp")
            tmp.write_text(json.dumps(values, indent=2), encoding="utf-8")
            os.replace(tmp, self._file)
            self._values = values
        log.info("settings changed: %s", checked)
        for listener in list(self._listeners):
            try:
                listener(checked)
            except Exception:  # a listener must not undo a saved change
                log.exception("settings listener failed")

    def on_change(self, callback: Callable[[dict], None]) -> None:
        """callback(changes) after each saved update (called outside the lock)."""
        self._listeners.append(callback)
