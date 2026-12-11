"""Runtime settings, resolved once from the environment.

All knobs are environment variables so that the CLI, the HTTP server, the MCP
server and notebooks share one configuration surface.

==========================  =====================================================
Variable                    Meaning (default)
==========================  =====================================================
TUIQIAO_LLM_BACKEND         ``auto`` | ``claude`` | ``local`` (``auto``: Claude when
                            the ``anthropic`` SDK and credentials are present,
                            otherwise the deterministic offline backend)
TUIQIAO_MODEL               default Claude model (``claude-opus-5-5``)
TUIQIAO_MODEL_<ROLE>        per-role model override, ROLE ∈ BRIEF, CONCEIVE,
                            DRAFT, REVISE, CRITIC, AGENT, JUDGE
TUIQIAO_EFFORT_<ROLE>       per-role effort (low … max); see ``DEFAULT_EFFORT``
TUIQIAO_MAX_TOKENS_<ROLE>   per-role ``max_tokens``
TUIQIAO_FALLBACKS           ``default`` (server-side refusal fallbacks) | ``off``
TUIQIAO_LLM_MAX_RETRIES     SDK retries for 429/5xx/connection errors (4)
TUIQIAO_LLM_TIMEOUT         per-request timeout in seconds (600)
TUIQIAO_BUDGET_USD          estimated-cost ceiling per composition run (0 = none)
TUIQIAO_CANDIDATES          number of independent conceptions to draft (3)
TUIQIAO_MAX_REVISIONS       verifier-guided revision rounds per candidate (2)
TUIQIAO_HERMES_ROOT         path to a CNPoetry-Hermes checkout (auto-detected)
TUIQIAO_CACHE_DIR           derived-index cache (``$XDG_CACHE_HOME/tuiqiao``)
TUIQIAO_RUN_LOG_DIR         if set, every composition run is logged as JSONL here
TUIQIAO_SERVER_TOKEN        bearer token required by the HTTP server when set
==========================  =====================================================
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

APP_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_MODEL = "claude-opus-5-5"

#: Pipeline roles that call a language model.
#: ``judge`` is used only by the evaluation bench (``tuiqiao bench --judge``).
ROLES = ("brief", "conceive", "draft", "revise", "critic", "agent", "judge")

#: Effort is the main quality/cost lever on current Claude models (sampling
#: parameters such as temperature are no longer accepted).  Drafting and
#: revising poems is where depth pays off; parsing a request does not need it.
DEFAULT_EFFORT: Dict[str, str] = {
    "brief": "low",
    "conceive": "medium",
    "draft": "high",
    "revise": "high",
    "critic": "medium",
    "agent": "medium",
    "judge": "medium",
}

DEFAULT_MAX_TOKENS: Dict[str, int] = {
    "brief": 4000,
    "conceive": 8000,
    "draft": 16000,
    "revise": 16000,
    "critic": 8000,
    "agent": 16000,
    "judge": 4000,
}

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class RoleConfig:
    model: str
    effort: str
    max_tokens: int


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name, "")
    try:
        value = int(raw) if raw.strip() else default
    except ValueError:
        value = default
    return max(lo, min(hi, value))


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    raw = os.environ.get(name, "")
    try:
        value = float(raw) if raw.strip() else default
    except ValueError:
        value = default
    return max(lo, min(hi, value))


def _cache_dir() -> Path:
    explicit = os.environ.get("TUIQIAO_CACHE_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    base = os.environ.get("XDG_CACHE_HOME", "").strip() or str(Path.home() / ".cache")
    return Path(base).expanduser() / "tuiqiao"


def anthropic_credentials_present() -> bool:
    """Best-effort check that the Anthropic SDK will find a credential.

    The SDK resolves, in order: ``ANTHROPIC_API_KEY``, ``ANTHROPIC_AUTH_TOKEN``,
    a profile from ``ant auth login`` (optionally selected by
    ``ANTHROPIC_PROFILE``) and workload-identity federation variables.
    """
    env = os.environ
    if env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_PROFILE"):
        return True
    if env.get("ANTHROPIC_FEDERATION_RULE_ID") and env.get("ANTHROPIC_ORGANIZATION_ID"):
        return True
    config_home = env.get("XDG_CONFIG_HOME", "").strip() or str(Path.home() / ".config")
    return (Path(config_home) / "anthropic").is_dir()


def anthropic_sdk_available() -> bool:
    try:
        import anthropic  # noqa: F401
    except Exception:
        return False
    return True


@dataclass
class Settings:
    backend: str = "auto"
    default_model: str = DEFAULT_MODEL
    roles: Dict[str, RoleConfig] = field(default_factory=dict)
    fallbacks: str = "default"
    candidates: int = 3
    max_revisions: int = 2
    hermes_root: Optional[Path] = None
    cache_dir: Path = field(default_factory=_cache_dir)
    run_log_dir: Optional[Path] = None
    server_token: str = ""
    llm_max_retries: int = 4
    llm_timeout: float = 600.0
    budget_usd: float = 0.0

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ
        default_model = env.get("TUIQIAO_MODEL", "").strip() or DEFAULT_MODEL
        roles: Dict[str, RoleConfig] = {}
        for role in ROLES:
            key = role.upper()
            effort = env.get(f"TUIQIAO_EFFORT_{key}", "").strip().lower() or DEFAULT_EFFORT[role]
            if effort not in EFFORT_LEVELS:
                effort = DEFAULT_EFFORT[role]
            roles[role] = RoleConfig(
                model=env.get(f"TUIQIAO_MODEL_{key}", "").strip() or default_model,
                effort=effort,
                max_tokens=_env_int(f"TUIQIAO_MAX_TOKENS_{key}", DEFAULT_MAX_TOKENS[role], 1024, 128000),
            )
        hermes = env.get("TUIQIAO_HERMES_ROOT", "").strip()
        run_log = env.get("TUIQIAO_RUN_LOG_DIR", "").strip()
        fallbacks = env.get("TUIQIAO_FALLBACKS", "default").strip().lower()
        return cls(
            backend=(env.get("TUIQIAO_LLM_BACKEND", "auto").strip().lower() or "auto"),
            default_model=default_model,
            roles=roles,
            fallbacks="off" if fallbacks in ("off", "0", "false", "no", "none") else "default",
            candidates=_env_int("TUIQIAO_CANDIDATES", 3, 1, 8),
            max_revisions=_env_int("TUIQIAO_MAX_REVISIONS", 2, 0, 5),
            hermes_root=Path(hermes).expanduser() if hermes else None,
            cache_dir=_cache_dir(),
            run_log_dir=Path(run_log).expanduser() if run_log else None,
            server_token=env.get("TUIQIAO_SERVER_TOKEN", "").strip(),
            llm_max_retries=_env_int("TUIQIAO_LLM_MAX_RETRIES", 4, 0, 10),
            llm_timeout=float(_env_int("TUIQIAO_LLM_TIMEOUT", 600, 30, 3600)),
            budget_usd=_env_float("TUIQIAO_BUDGET_USD", 0.0, 0.0, 1000.0),
        )

    def role(self, name: str) -> RoleConfig:
        if name in self.roles:
            return self.roles[name]
        return RoleConfig(self.default_model, DEFAULT_EFFORT.get(name, "medium"),
                          DEFAULT_MAX_TOKENS.get(name, 16000))

    def resolve_backend(self) -> str:
        """Return the concrete backend name: ``claude`` or ``local``."""
        b = self.backend
        if b in ("claude", "local", "scripted"):
            return b
        if anthropic_sdk_available() and anthropic_credentials_present():
            return "claude"
        return "local"


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_env()
        for role in ROLES:
            _settings.roles.setdefault(role, _settings.role(role))
    return _settings


def set_settings(settings: Optional[Settings]) -> None:
    """Override process-wide settings (tests, embedding applications)."""
    global _settings
    _settings = settings
