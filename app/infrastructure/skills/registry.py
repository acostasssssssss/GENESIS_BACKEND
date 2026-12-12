import logging
from typing import Any

from google.genai import types

from app.domain.ports.skills import (
    BaseSkillPort,
    SkillContext,
    SkillDefinition,
    SkillRegistryPort,
)
from app.infrastructure.config.settings import settings
from app.infrastructure.skills.local_pc_skills import (
    OpenApplicationSkill,
    OpenUrlSkill,
    ReadLocalFileSkill,
)
from app.infrastructure.skills.memory_skill import (
    DeleteMemoryFactSkill,
    SaveMemoryFactSkill,
)
from app.infrastructure.skills.sandbox_fs_skills import (
    CreateSandboxItemSkill,
    ListSandboxDirectorySkill,
)
from app.infrastructure.skills.system_info_skill import SystemInfoSkill
from app.infrastructure.skills.web_search_skill import WebSearchSkill
from app.infrastructure.tools import (
    BrowserOpenUrlSkill,
    BrowserPlayYoutubeSkill,
    DevCliJobStatusSkill,
    DevGetLastOutputSkill,
    DevGitExecuteSkill,
    DevGitInspectSkill,
    DevListProjectsSkill,
    DevRegisterProjectSkill,
    DevRunCliAgentSkill,
    DevRunCommandSkill,
    OsCreateFolderSkill,
    OsDeletePathSkill,
    OsListDirectorySkill,
    OsOpenInExplorerSkill,
    OsRenameOrMoveSkill,
    ScreenCaptureAndAnalyzeSkill,
)

logger = logging.getLogger(__name__)


class SkillRegistry(SkillRegistryPort):
    def __init__(self) -> None:
        self._skills: dict[str, BaseSkillPort] = {}

    def register(self, skill: BaseSkillPort) -> None:
        if skill.name in self._skills:
            raise ValueError(f"La skill '{skill.name}' ya está registrada.")
        self._skills[skill.name] = skill

    def get(self, name: str) -> BaseSkillPort | None:
        return self._skills.get(name)

    def list_names(self) -> list[str]:
        return list(self._skills.keys())

    def list_definitions(self) -> list[SkillDefinition]:
        return [skill.get_definition() for skill in self._skills.values()]

    def get_gemini_tools(self) -> list[types.Tool]:
        if not self._skills:
            return []
        declarations = [
            types.FunctionDeclaration(
                name=defn.name,
                description=defn.description,
                parameters_json_schema=defn.parameters_schema,
            )
            for defn in self.list_definitions()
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


def build_default_registry(genesis_mode: str | None = None) -> SkillRegistry:
    registry = SkillRegistry()
    registry.register(SystemInfoSkill())
    registry.register(SaveMemoryFactSkill())
    registry.register(DeleteMemoryFactSkill())
    registry.register(WebSearchSkill())

    mode = (genesis_mode or settings.genesis_mode).strip().lower()
    if mode == "local":
        registry.register(OpenApplicationSkill())
        registry.register(ReadLocalFileSkill())
        registry.register(OpenUrlSkill())
        registry.register(ListSandboxDirectorySkill())
        registry.register(CreateSandboxItemSkill())
        registry.register(OsCreateFolderSkill())
        registry.register(OsListDirectorySkill())
        registry.register(OsRenameOrMoveSkill())
        registry.register(OsOpenInExplorerSkill())
        registry.register(OsDeletePathSkill())
        registry.register(BrowserOpenUrlSkill())
        registry.register(BrowserPlayYoutubeSkill())
        registry.register(DevRegisterProjectSkill())
        registry.register(DevListProjectsSkill())
        registry.register(DevRunCommandSkill())
        registry.register(DevRunCliAgentSkill())
        registry.register(DevCliJobStatusSkill())
        registry.register(DevGetLastOutputSkill())
        registry.register(DevGitInspectSkill())
        registry.register(DevGitExecuteSkill())
        registry.register(ScreenCaptureAndAnalyzeSkill())
        logger.info(
            "Skills de control local del PC activadas (GENESIS_MODE=local): "
            "os_files, browser_media, dev_console, git_local, screen_vision, open_application, open_url y sandbox_fs."
        )
    else:
        logger.info(
            "Skills de control local del PC omitidas por modo nube (GENESIS_MODE=%s).",
            mode,
        )

    return registry
