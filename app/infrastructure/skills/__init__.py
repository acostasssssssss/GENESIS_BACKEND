from app.infrastructure.skills.local_pc_skills import (
    OpenApplicationSkill,
    OpenUrlSkill,
)
from app.infrastructure.skills.memory_skill import (
    DeleteMemoryFactSkill,
    SaveMemoryFactSkill,
)
from app.infrastructure.skills.registry import SkillRegistry, build_default_registry
from app.infrastructure.skills.sandbox_fs_skills import (
    CreateSandboxItemSkill,
    ListSandboxDirectorySkill,
)
from app.infrastructure.skills.system_info_skill import SystemInfoSkill
from app.infrastructure.skills.web_search_skill import WebSearchSkill

default_skill_registry = build_default_registry()

__all__ = [
    "SkillRegistry",
    "SystemInfoSkill",
    "SaveMemoryFactSkill",
    "DeleteMemoryFactSkill",
    "WebSearchSkill",
    "OpenApplicationSkill",
    "OpenUrlSkill",
    "ListSandboxDirectorySkill",
    "CreateSandboxItemSkill",
    "build_default_registry",
    "default_skill_registry",
]
