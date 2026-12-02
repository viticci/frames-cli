"""Agent skills served over MCP: the io.modelcontextprotocol/skills extension.

An AI app on MCP 2026-07-28 finds them with `skills/list` or `skills/get`
and reads each file with `resources/read` at its `skill://` URI. Legacy
sessions are offered none of this.

The files live in the package, under `frames_mcp/skills/<name>/`, so the
installed client serves the bytes its release shipped. They are read once,
when this module is imported, and never change while the server runs.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .jsonrpc import INVALID_PARAMS, JsonRpcError
from .protocol import LIST_TTL_MS

SKILLS_DIR = Path(__file__).resolve().parent / "skills"
SKILL_NAMES = ("frames",)
SKILL_SCHEME = "skill://"


@dataclass(frozen=True)
class Skill:
    """One skill: its SKILL.md URI and text, and the frontmatter as JSON."""

    uri: str
    text: str
    frontmatter: dict[str, str]

    def entry(self) -> dict[str, Any]:
        """The skill as `skills/list` and `skills/get` describe it."""
        raw = self.text.encode("utf-8")
        return {
            "uri": self.uri,
            "frontmatter": dict(self.frontmatter),
            "resources": [
                {"uri": self.uri, "digest": "sha256:" + hashlib.sha256(raw).hexdigest(), "size": len(raw)}
            ],
        }


def parse_frontmatter(text: str) -> dict[str, str]:
    """The `key: value` lines between a SKILL.md's opening and closing `---`.

    A host shows the listed frontmatter as the file's own, so a served skill
    keeps to one-line, unquoted values. Anything else fails at import, in
    the tests, instead of reaching an AI app as different fields.
    """
    lines = text.split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("SKILL.md must open with a --- frontmatter block")
    fields: dict[str, str] = {}
    for line in lines[1 : lines.index("---", 1)]:
        key, separator, value = line.partition(": ")
        value = value.strip()
        if not separator or key != key.strip() or not value or value[0] in "\"'>|[{&*!%@`#":
            raise ValueError(f"SKILL.md frontmatter line is not a plain key: value: {line!r}")
        fields[key] = value
    return fields


def load_skill(name: str, directory: Path = SKILLS_DIR) -> Skill:
    text = (directory / name / "SKILL.md").read_bytes().decode("utf-8")
    frontmatter = parse_frontmatter(text)
    if frontmatter.get("name") != name or not frontmatter.get("description"):
        raise ValueError(f"skills/{name}/SKILL.md must be named {name!r} and have a description")
    return Skill(f"{SKILL_SCHEME}{name}/SKILL.md", text, frontmatter)


SKILLS = {skill.uri: skill for skill in map(load_skill, SKILL_NAMES)}


def skills_list() -> dict[str, Any]:
    return {"skills": [skill.entry() for skill in SKILLS.values()]}


def skill_get(uri: Any) -> dict[str, Any]:
    if not isinstance(uri, str) or not uri:
        raise JsonRpcError(INVALID_PARAMS, "skills/get requires uri")
    return {"skill": _served(uri).entry()}


def read_skill_file(uri: str) -> dict[str, Any]:
    """A `resources/read` result for a `skill://` URI.

    Skill text is the same for everyone and fixed for the server's life,
    so a client may keep it as long as a listing.
    """
    return {
        "contents": [{"uri": uri, "mimeType": "text/markdown", "text": _served(uri).text}],
        "ttlMs": LIST_TTL_MS,
        "cacheScope": "public",
    }


def _served(uri: str) -> Skill:
    skill = SKILLS.get(uri)
    if skill is None:
        raise JsonRpcError(INVALID_PARAMS, f"No skill is served at {uri}", data={"uri": uri})
    return skill
