"""The bundled generation default is qwen3:4b-instruct-2507-q4_K_M everywhere (#331).

A fresh install must pull and use the same model from every surface that names a
default: the app config, both compose files, .env.example and the first entry of
the frontend Ollama dropdown. If one surface drifts, a fresh install pulls one
model and asks for another.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = "qwen3:4b-instruct-2507-q4_K_M"


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_app_config_default():
    match = re.search(r'GEN_MODEL = os\.getenv\("GEN_MODEL", "([^"]+)"\)', _read("app/core/config.py"))
    assert match and match.group(1) == DEFAULT


def test_compose_and_env_defaults():
    for rel in ("docker-compose.app.yml", "docker-compose.ollama.yml"):
        defaults = re.findall(r"\$\{GEN_MODEL:-([^}]+)\}", _read(rel))
        assert defaults and all(d == DEFAULT for d in defaults), rel
    match = re.search(r"^GEN_MODEL=(\S+)$", _read(".env.example"), re.M)
    assert match and match.group(1) == DEFAULT


def test_frontend_dropdown_first_entry_is_the_default():
    js = _read("frontend/src/compat/runtime/controllers/06-configuration.js")
    ollama_list = js.split("ollama: [", 1)[1]
    first_id = re.search(r'id: "([^"]+)"', ollama_list)
    assert first_id and first_id.group(1) == DEFAULT
    # The previous default stays selectable as the lighter option.
    assert 'id: "qwen2.5:3b"' in ollama_list
