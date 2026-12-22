from datetime import datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from mindavatar.core.commands import CommandRefused
from mindavatar.core.settings import Settings

DEFAULT_QUERIES = [
    "{name} interview",
    "{name} keynote",
    "{name} talk",
    "{name} fireside chat",
    "{name} podcast",
    "{name} conversation",
    "{name} speech",
    "{name} commencement",
    "{name} Q&A",
    "{name} panel",
]
YEAR_TEMPLATES = ["{name} {year}", "{name} interview {year}"]
YEARS_BACK = 20


class SearchPlan(BaseModel):
    name: str
    aliases: list[str] = []
    queries: list[str] = DEFAULT_QUERIES
    year_queries: bool = True
    first_year: int
    last_year: int
    channels: list[str] = []
    playlists: list[str] = []
    max_per_query: int = 100


def find_dir(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / avatar_id / "find"


def sort_dir(settings: Settings, avatar_id: str) -> Path:
    return find_dir(settings, avatar_id) / "sort"


def plan_path(settings: Settings, avatar_id: str) -> Path:
    return find_dir(settings, avatar_id) / "plan.yaml"


def avatar_name(settings: Settings, avatar_id: str) -> str:
    path = settings.avatars_dir / avatar_id / "avatar.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise CommandRefused(f"{path} has no name", hint="add a 'name:' line to avatar.yaml")
    return name.strip()


def avatar_summary(settings: Settings, avatar_id: str) -> str | None:
    path = settings.avatars_dir / avatar_id / "avatar.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    summary = data.get("summary") if isinstance(data, dict) else None
    return summary.strip() if isinstance(summary, str) and summary.strip() else None


def default_plan(name: str, now: datetime) -> SearchPlan:
    return SearchPlan(name=name, first_year=now.year - YEARS_BACK + 1, last_year=now.year)


def load_plan(settings: Settings, avatar_id: str, now: datetime, *, create: bool) -> SearchPlan:
    """Read plan.yaml. A missing one is made from defaults (written only when `create`)."""
    path = plan_path(settings, avatar_id)
    if path.is_file():
        try:
            return SearchPlan.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (yaml.YAMLError, ValidationError) as err:
            raise CommandRefused(
                f"{path} is not a valid search plan: {err}",
                hint="fix the file by hand, or delete it to get the defaults back",
            ) from err
    plan = default_plan(avatar_name(settings, avatar_id), now)
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = yaml.safe_dump(plan.model_dump(), sort_keys=False, allow_unicode=True)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    return plan


def planned_queries(plan: SearchPlan) -> list[str]:
    """Every query text of the plan, once, in a fixed order. Aliases get the same templates."""
    templates = list(plan.queries)
    texts: list[str] = []
    for name in [plan.name, *plan.aliases]:
        for template in templates:
            texts.append(template.replace("{name}", name))
        if plan.year_queries:
            for year in range(plan.first_year, plan.last_year + 1):
                for year_template in YEAR_TEMPLATES:
                    texts.append(year_template.replace("{name}", name).replace("{year}", str(year)))
    return list(dict.fromkeys(texts))
