"""Explicit configuration. No config means the offline local store in ./mft-data, never a remote board."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field


class ConfigError(Exception):
    pass


@dataclass
class Person:
    name: str
    aliases: list[str] = field(default_factory=list)

    def names(self) -> list[str]:
        return [self.name] + [a for a in self.aliases if a]


@dataclass
class Config:
    state_dir: str = "./mft-data"
    roster: list[Person] = field(default_factory=list)
    approvers: list[str] = field(default_factory=list)
    store: dict = field(default_factory=lambda: {"type": "local"})
    brief: dict = field(default_factory=dict)
    llm: dict = field(default_factory=dict)
    path: str | None = None

    # ---- roster helpers -------------------------------------------------
    def resolve_person(self, raw: str | None) -> str | None:
        """Map a name or alias to the roster's canonical name. Honorific-only or unknown -> None."""
        if not raw:
            return None
        key = re.sub(r"\s+", " ", raw).strip().lower()
        for p in self.roster:
            if key in (n.lower() for n in p.names()):
                return p.name
        return None

    def person(self, canonical: str) -> Person | None:
        for p in self.roster:
            if p.name == canonical:
                return p
        return None

    def is_approver(self, who: str | None) -> bool:
        canon = self.resolve_person(who) or who
        return bool(canon) and canon in self.approvers

    @property
    def max_per_section(self) -> int:
        return int(self.brief.get("max_per_section", 5))


def load_config(path: str | None) -> Config:
    if not path:
        return Config()
    if not os.path.exists(path):
        raise ConfigError(f"config not found: {path}")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    base = os.path.dirname(os.path.abspath(path))
    state_dir = raw.get("state_dir", "./mft-data")
    if not os.path.isabs(state_dir):
        state_dir = os.path.join(base, state_dir)
    roster = [Person(p["name"], list(p.get("aliases", []))) for p in raw.get("roster", [])]
    cfg = Config(state_dir=state_dir, roster=roster, approvers=list(raw.get("approvers", [])),
                 store=dict(raw.get("store", {"type": "local"})), brief=dict(raw.get("brief", {})),
                 llm=dict(raw.get("llm", {})), path=os.path.abspath(path))
    for a in cfg.approvers:
        if not cfg.person(a):
            raise ConfigError(f"approver {a!r} is not in the roster")
    st = cfg.store.get("type", "local")
    if st not in ("local", "notion"):
        raise ConfigError(f"unknown store type {st!r}")
    if st == "local" and cfg.store.get("path") and not os.path.isabs(cfg.store["path"]):
        cfg.store["path"] = os.path.join(base, cfg.store["path"])
    if st == "notion":
        if not cfg.store.get("data_source_id"):
            raise ConfigError("notion store needs data_source_id (run `mft notion bootstrap` or copy it from Notion)")
        cfg.store.setdefault("token_env", "NOTION_TOKEN")
        cfg.store.setdefault("allow_writes", False)
    return cfg
