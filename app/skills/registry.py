from typing import Any

from google.genai import types

from app.skills.base import BaseSkill, SkillContext
from app.skills.memory_skill import SaveMemoryFactSkill
from app.skills.system_info import SystemInfoSkill


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, BaseSkill] = {}

    def register(self, skill: BaseSkill) -> None:
        if skill.name in self._skills:
            raise ValueError(f"La skill '{skill.name}' ya está registrada.")
        self._skills[skill.name] = skill

    def get(self, name: str) -> BaseSkill | None:
        return self._skills.get(name)

    def list_names(self) -> list[str]:
        return list(self._skills.keys())

    def get_gemini_tools(self) -> list[types.Tool]:
        if not self._skills:
            return []
        declarations = [
            skill.to_gemini_declaration() for skill in self._skills.values()
        ]
        return [types.Tool(function_declarations=declarations)]

    async def execute(
        self,
        name: str,
        context: SkillContext,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        skill = self.get(name)
        if skill is None:
            return {"error": f"Skill '{name}' no encontrada"}
        return await skill.execute(context, **(arguments or {}))


def build_default_registry() -> SkillRegistry:
    registry = SkillRegistry()
    registry.register(SystemInfoSkill())
    registry.register(SaveMemoryFactSkill())
    return registry
