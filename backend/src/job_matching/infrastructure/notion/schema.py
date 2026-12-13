"""The card database schema (lab/docs/notion-card-design.md §3, v3) and checks (§7).

Fifteen properties: thirteen automatic, two owned by HR. Initialisation is
compare → dry-run → (explicit approval) add what is missing → compare again.
Nothing is ever deleted or retyped: a property with the wrong type is
reported and blocks the apply step for a person to resolve.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

Owner = Literal["auto", "hr"]

HR_DECISION_DEFAULT = "미검토"


@dataclass(frozen=True)
class PropertySpec:
    name: str
    type: str
    owner: Owner
    options: tuple[str, ...] = ()


CARD_PROPERTIES: tuple[PropertySpec, ...] = (
    PropertySpec("이름", "title", "auto"),
    PropertySpec("트랙", "select", "auto", ("신입", "경력")),
    PropertySpec("순위 범위", "select", "auto", ("신입", "경력", "전체")),
    PropertySpec("순위", "number", "auto"),
    PropertySpec("대표 점수", "number", "auto"),
    PropertySpec("기준 확인율", "number", "auto"),
    PropertySpec("포트폴리오", "checkbox", "auto"),
    # Drive file ID for now; becomes url once the reference format is decided (§8).
    PropertySpec("이력서 원본", "rich_text", "auto"),
    PropertySpec("현재 선별", "checkbox", "auto"),
    PropertySpec(
        "HR 결정", "select", "hr", (HR_DECISION_DEFAULT, "면접 진행", "보류", "미진행")
    ),
    PropertySpec("HR 결정 사유", "rich_text", "hr"),
    PropertySpec("배치 ID", "rich_text", "auto"),
    PropertySpec("지원서 ID", "rich_text", "auto"),
    PropertySpec("자동 내용 해시", "rich_text", "auto"),
    PropertySpec("발행 갱신일", "date", "auto"),
)
BY_NAME = {p.name: p for p in CARD_PROPERTIES}
AUTOMATIC = frozenset(p.name for p in CARD_PROPERTIES if p.owner == "auto")
HR_OWNED = frozenset(p.name for p in CARD_PROPERTIES if p.owner == "hr")
SELECTION = frozenset({"현재 선별", "발행 갱신일"})
BATCH_ID = "배치 ID"
APPLICATION_ID = "지원서 ID"
CONTENT_HASH = "자동 내용 해시"
CURRENT_SELECTION = "현재 선별"


@dataclass
class SchemaDiff:
    missing: list[str] = field(default_factory=list)
    wrong_type: dict[str, tuple[str, str]] = field(default_factory=dict)
    missing_options: dict[str, list[str]] = field(default_factory=dict)
    existing_options: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    title_name: str | None = None  # the data source's current title property

    @property
    def ok(self) -> bool:
        return not (self.missing or self.wrong_type or self.missing_options)

    @property
    def appliable(self) -> bool:
        """Only additions are needed; a wrong type needs a person."""
        return not self.wrong_type

    def summary(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "missing": self.missing,
            "wrong_type": {
                k: {"expected": e, "actual": a} for k, (e, a) in self.wrong_type.items()
            },
            "missing_options": self.missing_options,
        }


def compare(properties: dict[str, Any]) -> SchemaDiff:
    """Compare a data source's ``properties`` (GET /data_sources/{id}) to the spec."""
    diff = SchemaDiff()
    for name, prop in properties.items():
        if isinstance(prop, dict) and prop.get("type") == "title":
            diff.title_name = name
    for spec in CARD_PROPERTIES:
        actual = properties.get(spec.name)
        if spec.type == "title" and actual is None and diff.title_name:
            # A data source has exactly one title; it must be renamed by hand.
            diff.wrong_type[spec.name] = ("title", f"title named {diff.title_name!r}")
            continue
        if not isinstance(actual, dict):
            diff.missing.append(spec.name)
            continue
        if actual.get("type") != spec.type:
            diff.wrong_type[spec.name] = (spec.type, str(actual.get("type")))
            continue
        if spec.options:
            have = actual.get(spec.type, {}).get("options", []) or []
            names = {o.get("name") for o in have if isinstance(o, dict)}
            if lacking := [o for o in spec.options if o not in names]:
                diff.missing_options[spec.name] = lacking
                diff.existing_options[spec.name] = [
                    {"name": o["name"]}
                    for o in have
                    if isinstance(o, dict) and "name" in o
                ]
    return diff


def _definition(spec: PropertySpec) -> dict[str, Any]:
    if spec.options:
        return {spec.type: {"options": [{"name": o} for o in spec.options]}}
    return {spec.type: {}}


def update_payload(diff: SchemaDiff, *, add_options: bool = True) -> dict[str, Any]:
    """PATCH /data_sources/{id} body that only adds properties and options.

    With ``add_options=False`` only missing properties are added and existing
    properties are left exactly as they are (the schema CLI's mode).
    """
    if not diff.appliable:
        raise ValueError("Schema has properties of the wrong type; fix them by hand")
    properties: dict[str, Any] = {
        name: _definition(BY_NAME[name]) for name in diff.missing
    }
    if not add_options:
        return {"properties": properties}
    for name, lacking in diff.missing_options.items():
        spec = BY_NAME[name]
        keep = diff.existing_options.get(name, [])  # existing options are re-sent
        properties[name] = {
            spec.type: {"options": keep + [{"name": o} for o in lacking]}
        }
    return {"properties": properties}


PlanAction = Literal["add", "blocked", "manual"]


@dataclass(frozen=True)
class PlanItem:
    """One line of the schema plan: names and types only, never values or IDs."""

    action: PlanAction  # add: new property · blocked: wrong type · manual: options
    name: str
    type: str
    detail: str = ""


def plan(diff: SchemaDiff) -> list[PlanItem]:
    """What an additive apply would do, in card design order.

    ``add`` creates a missing property (with its options). ``blocked`` is a
    wrong type or a differently named title: it stops the apply step and needs
    a person. ``manual`` is an existing select that lacks options; the schema
    CLI does not change existing properties, so a person adds them.
    """
    items: list[PlanItem] = []
    for spec in CARD_PROPERTIES:
        if spec.name in diff.wrong_type:
            _, actual = diff.wrong_type[spec.name]
            items.append(PlanItem("blocked", spec.name, spec.type, f"actual: {actual}"))
        elif spec.name in diff.missing:
            detail = f"options: {', '.join(spec.options)}" if spec.options else ""
            items.append(PlanItem("add", spec.name, spec.type, detail))
        elif spec.name in diff.missing_options:
            lacking = ", ".join(diff.missing_options[spec.name])
            items.append(
                PlanItem("manual", spec.name, spec.type, f"missing options: {lacking}")
            )
    return items
