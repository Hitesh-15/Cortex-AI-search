"""Declarative agent enrollment registry and strict pure-Python YAML policy loader."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from aegis.costs import MODEL_TIER_ORDER, normalize_tier, tier_rank


ALLOWED_POLICY_SCOPES: frozenset[str] = frozenset({"private", "public", "both"})
_AGENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-_]{1,48}$")


class PolicyValidationError(ValueError):
    """Raised when an agent policy YAML or field fails schema validation."""


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"') and len(val) >= 2) or (
        val.startswith("'") and val.endswith("'") and len(val) >= 2
    ):
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in inner.split(",") if part.strip()]
    lower = val.lower()
    if lower in ("true", "yes", "on"):
        return True
    if lower in ("false", "no", "off"):
        return False
    if lower in ("null", "none", "~"):
        return None
    if re.fullmatch(r"[+-]?\d+", val):
        return int(val)
    if re.fullmatch(r"[+-]?\d+\.\d+", val):
        return float(val)
    return val


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Parse a deterministic subset of YAML (mappings, 1-level nested maps, block/inline lists)."""
    raw_lines: list[tuple[int, str]] = []
    for line_no, orig in enumerate(text.splitlines(), 1):
        if "\t" in orig:
            raise PolicyValidationError(f"Line {line_no}: tabs are forbidden in policy YAML.")
        stripped_comment = _strip_comment(orig).rstrip()
        if not stripped_comment.strip():
            continue
        indent = len(stripped_comment) - len(stripped_comment.lstrip(" "))
        raw_lines.append((indent, stripped_comment.lstrip(" ")))

    root: dict[str, Any] = {}
    i = 0
    while i < len(raw_lines):
        indent, content = raw_lines[i]
        if indent != 0 or ":" not in content:
            raise PolicyValidationError(f"Malformed top-level policy YAML entry: `{content}`")
        key, rest = content.split(":", 1)
        key = key.strip()
        rest = rest.strip()
        if not key:
            raise PolicyValidationError("Empty key in policy YAML.")
        if rest:
            root[key] = _parse_scalar(rest)
            i += 1
            continue

        # Expect nested mapping or block list
        j = i + 1
        nested_list: list[Any] = []
        nested_map: dict[str, Any] = {}
        mode: str | None = None
        while j < len(raw_lines) and raw_lines[j][0] > indent:
            _, sub = raw_lines[j]
            if sub.startswith("- "):
                if mode == "map":
                    raise PolicyValidationError(f"Mixed list and mapping under key `{key}`.")
                mode = "list"
                nested_list.append(_parse_scalar(sub[2:]))
            elif ":" in sub:
                if mode == "list":
                    raise PolicyValidationError(f"Mixed list and mapping under key `{key}`.")
                mode = "map"
                sk, sv = sub.split(":", 1)
                sk = sk.strip()
                if not sk:
                    raise PolicyValidationError(f"Empty nested key under `{key}`.")
                nested_map[sk] = _parse_scalar(sv)
            else:
                raise PolicyValidationError(f"Invalid indented YAML line under `{key}`: `{sub}`")
            j += 1

        root[key] = nested_list if mode == "list" else nested_map
        i = j

    return root


@dataclass(frozen=True)
class AgentPolicy:
    """Control-plane enrollment policy governing an autonomous AI agent."""

    id: str
    owner: str
    allowed_tools: tuple[str, ...]
    allowed_data_scope: str
    model_tier: str
    monthly_budget_usd: float
    rate_limit_max_requests: int
    rate_limit_window_seconds: float
    max_retries: int = 2
    kill_switch: bool = True
    allowed_model_tiers: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        clean_id = (self.id or "").strip().lower()
        if not _AGENT_ID_RE.fullmatch(clean_id):
            raise PolicyValidationError(f"Invalid agent id `{self.id}`.")
        object.__setattr__(self, "id", clean_id)

        clean_owner = (self.owner or "").strip()
        if not clean_owner:
            raise PolicyValidationError(f"Agent `{clean_id}` requires a non-empty owner.")
        object.__setattr__(self, "owner", clean_owner)

        scope = (self.allowed_data_scope or "").strip().lower()
        if scope not in ALLOWED_POLICY_SCOPES:
            raise PolicyValidationError(f"Agent `{clean_id}` has invalid allowed_data_scope `{self.allowed_data_scope}`.")
        object.__setattr__(self, "allowed_data_scope", scope)

        try:
            norm_tier = normalize_tier(self.model_tier)
        except ValueError as exc:
            raise PolicyValidationError(str(exc)) from exc
        object.__setattr__(self, "model_tier", norm_tier)

        tools = tuple(sorted({str(t).strip() for t in (self.allowed_tools or ()) if str(t).strip()}))
        object.__setattr__(self, "allowed_tools", tools)

        budget = float(self.monthly_budget_usd)
        if budget < 0.0:
            raise PolicyValidationError(f"Agent `{clean_id}` monthly_budget_usd must be >= 0.")
        object.__setattr__(self, "monthly_budget_usd", round(budget, 4))

        max_req = int(self.rate_limit_max_requests)
        win_sec = float(self.rate_limit_window_seconds)
        if max_req < 1 or win_sec < 1.0:
            raise PolicyValidationError(f"Agent `{clean_id}` rate_limit must have max_requests >= 1 and window_seconds >= 1.")
        object.__setattr__(self, "rate_limit_max_requests", max_req)
        object.__setattr__(self, "rate_limit_window_seconds", win_sec)

        retries = int(self.max_retries)
        if retries < 0 or retries > 5:
            raise PolicyValidationError(f"Agent `{clean_id}` max_retries must be between 0 and 5.")
        object.__setattr__(self, "max_retries", retries)
        object.__setattr__(self, "kill_switch", bool(self.kill_switch))

        ceil_rank = tier_rank(norm_tier)
        if self.allowed_model_tiers:
            norm_allowed = tuple(sorted({normalize_tier(t) for t in self.allowed_model_tiers}, key=tier_rank))
            for t in norm_allowed:
                if tier_rank(t) > ceil_rank:
                    raise PolicyValidationError(f"Agent `{clean_id}` allowed_model_tier `{t}` exceeds ceiling `{norm_tier}`.")
        else:
            norm_allowed = tuple(t for t in MODEL_TIER_ORDER if tier_rank(t) <= ceil_rank)
        object.__setattr__(self, "allowed_model_tiers", norm_allowed)

        hosts = tuple(sorted({str(h).strip().lower().rstrip(".") for h in (self.allowed_hosts or ()) if str(h).strip()}))
        object.__setattr__(self, "allowed_hosts", hosts)

    def cheapest_allowed_tier(self) -> str:
        """Return the lowest-cost tier explicitly allowed by this policy."""
        return min(self.allowed_model_tiers, key=tier_rank)

    def is_scope_allowed(self, classified_scope: str) -> bool:
        norm = (classified_scope or "private").strip().lower()
        if self.allowed_data_scope == "both":
            return True
        return self.allowed_data_scope == norm

    def is_tool_allowed(self, tool_name: str) -> bool:
        return (tool_name or "").strip() in self.allowed_tools

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentPolicy":
        if not isinstance(data, dict):
            raise PolicyValidationError("Policy document must be a mapping.")
        rl = data.get("rate_limit")
        if isinstance(rl, dict):
            max_req = int(rl.get("max_requests") or 0)
            win_sec = float(rl.get("window_seconds") or 60)
        else:
            max_req = int(data.get("rate_limit_max_requests") or 0)
            win_sec = float(data.get("rate_limit_window_seconds") or 60)

        return cls(
            id=str(data.get("id") or ""),
            owner=str(data.get("owner") or ""),
            allowed_tools=tuple(data.get("allowed_tools") or ()),
            allowed_data_scope=str(data.get("allowed_data_scope") or ""),
            model_tier=str(data.get("model_tier") or "local"),
            monthly_budget_usd=float(data.get("monthly_budget_usd") if data.get("monthly_budget_usd") is not None else 0.0),
            rate_limit_max_requests=max_req,
            rate_limit_window_seconds=win_sec,
            max_retries=int(data.get("max_retries") if data.get("max_retries") is not None else 2),
            kill_switch=bool(True if "kill_switch" not in data else data.get("kill_switch")),
            allowed_model_tiers=tuple(data.get("allowed_model_tiers") or ()),
            allowed_hosts=tuple(data.get("allowed_hosts") or ()),
            description=str(data.get("description") or "").strip(),
        )


def load_policy_file(path: Path | str) -> AgentPolicy:
    p = Path(path)
    if not p.exists():
        raise PolicyValidationError(f"Policy file does not exist: {p}")
    parsed = parse_simple_yaml(p.read_text(encoding="utf-8"))
    return AgentPolicy.from_dict(parsed)


class PolicyRegistry:
    """In-memory enrolled agent policy registry with kill-switch control."""

    def __init__(self, policies: list[AgentPolicy] | None = None):
        self._policies: dict[str, AgentPolicy] = {}
        for pol in policies or ():
            self.enroll(pol)

    def enroll(self, policy: AgentPolicy) -> AgentPolicy:
        if not isinstance(policy, AgentPolicy):
            raise PolicyValidationError("Expected AgentPolicy instance.")
        self._policies[policy.id] = policy
        return policy

    def enroll_file(self, path: Path | str) -> AgentPolicy:
        return self.enroll(load_policy_file(path))

    def get(self, agent_id: str) -> AgentPolicy | None:
        return self._policies.get((agent_id or "").strip().lower())

    def list_agents(self) -> list[AgentPolicy]:
        return [self._policies[k] for k in sorted(self._policies)]

    def set_kill_switch(self, agent_id: str, active: bool) -> AgentPolicy:
        key = (agent_id or "").strip().lower()
        existing = self._policies.get(key)
        if existing is None:
            raise PolicyValidationError(f"Cannot toggle kill_switch: agent `{agent_id}` is not enrolled.")
        updated = replace(existing, kill_switch=bool(active))
        self._policies[key] = updated
        return updated

    @classmethod
    def load_from_directory(cls, directory: Path | str | None = None) -> "PolicyRegistry":
        target = Path(directory) if directory is not None else (Path(__file__).resolve().parent / "policies")
        reg = cls()
        if not target.exists():
            return reg
        for yml in sorted(target.glob("*.y*ml")):
            if yml.suffix.lower() in (".yaml", ".yml"):
                reg.enroll_file(yml)
        return reg
