"""
Auto-discovery of generator plugins.

Priority order:
  1. Python BaseGenerator subclasses in src/generators/*.py  (built-in, code-defined)
  2. Configs from Lakebase generator_configs table           (primary source when DB available)
  3. Fallback: JSON files in src/generators/configs/        (used when DB not available)
"""
from __future__ import annotations

import importlib
import inspect
import json
import pkgutil
from pathlib import Path
from typing import Type

from src.generators.base import BaseGenerator

_registry: dict[str, Type[BaseGenerator]] = {}

_CONFIGS_DIR = Path(__file__).resolve().parent / "configs"
_SKIP_MODULES = {"base", "configurable", "distributions", "patterns"}


def _discover() -> None:
    from src.generators.configurable import ConfigurableGenerator
    from src import db

    package_dir = Path(__file__).resolve().parent

    # 1. Python class generators (always from disk — these are code, not data)
    for mod_info in pkgutil.iter_modules([str(package_dir)]):
        if mod_info.name in _SKIP_MODULES:
            continue
        module = importlib.import_module(f"src.generators.{mod_info.name}")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(obj, BaseGenerator)
                and obj not in (BaseGenerator, ConfigurableGenerator)
                and obj.__module__ == module.__name__
            ):
                instance = obj()
                _registry[instance.name] = type(instance)

    # 2. JSON configs — prefer Lakebase, fall back to disk
    if db.is_available():
        configs = db.load_all_configs()
    else:
        configs = _load_configs_from_disk()

    for config in configs:
        gen_name = config.get("name")
        if not gen_name:
            continue

        def _make_cls(cfg: dict) -> Type[ConfigurableGenerator]:
            class _Gen(ConfigurableGenerator):
                def __init__(self) -> None:
                    super().__init__(cfg)

            _Gen.__name__ = cfg["name"]
            return _Gen

        _registry[gen_name] = _make_cls(config)


def _load_configs_from_disk() -> list[dict]:
    configs = []
    if _CONFIGS_DIR.exists():
        for cfg_file in sorted(_CONFIGS_DIR.glob("*.json")):
            try:
                configs.append(json.loads(cfg_file.read_text()))
            except Exception:
                pass
    return configs


def get_registry() -> dict[str, Type[BaseGenerator]]:
    if not _registry:
        _discover()
    return _registry


def get_generator(name: str) -> BaseGenerator:
    reg = get_registry()
    cls = reg.get(name)
    if cls is None:
        raise KeyError(f"Unknown generator: {name!r}")
    return cls()


def invalidate_registry() -> None:
    """Clear the registry cache so it is re-discovered on next access."""
    global _registry
    _registry = {}
