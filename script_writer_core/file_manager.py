"""
文件管理模块
用于管理角色卡和剧本文件的读取、保存
"""

import os
import re
import json
import shutil
import zipfile
import tempfile
import logging
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import List, Dict, Optional, Any, Set, Tuple
from urllib.parse import urlsplit
from config.constant import (
    FilePathConstants,
    StoryType,
    UploadPathConstants,
    ENTITY_PROTECTED_META_FIELDS,
    ENTITY_NAME_INVALID_CHARS_PATTERN,
    ENTITY_NAME_MAX_LENGTH,
    CHARACTER_IMAGE_HISTORY_FIELD,
    CHARACTER_IMAGE_HISTORY_MAX_ENTRIES,
    WORLD_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES,
    WORLD_IMPORT_MAX_ENTRY_UNCOMPRESSED_BYTES,
    LOCATION_SPATIAL_FIELDS,
    LOCATION_GLB_ZIP_DIR,
)
from utils.project_path import get_project_root
from model.location import LocationModel

logger = logging.getLogger(__name__)


class EntityNameValidationError(ValueError):
    """实体名称不满足跨平台文件名规则。"""


def validate_entity_name(name: str, label: str) -> str:
    """校验并返回去除首尾空格后的实体名称。"""
    if not isinstance(name, str) or not name.strip():
        raise EntityNameValidationError(f'{label}不能为空')
    if re.search(ENTITY_NAME_INVALID_CHARS_PATTERN, name):
        raise EntityNameValidationError(f'{label}不能包含 < > : " / \\ | ? * 或控制字符')
    stripped = name.strip()
    if name.endswith((' ', '.')) or stripped in ('.', '..'):
        raise EntityNameValidationError(f'{label}不能是 . 或 ..，也不能以空格或点号结尾')
    if len(stripped) > ENTITY_NAME_MAX_LENGTH:
        raise EntityNameValidationError(f'{label}不能超过 {ENTITY_NAME_MAX_LENGTH} 个字符')
    return stripped


class FileManager:
    """文件管理器，处理角色卡和剧本文件"""
    
    def __init__(self, base_dir: str = None):
        """
        初始化文件管理器
        
        Args:
            base_dir: 项目根目录，默认为当前文件所在目录
        """
        if base_dir is None:
            # 使用统一的项目根目录获取函数
            base_dir = get_project_root()
        
        self.base_dir = Path(base_dir)
    
    def _get_user_world_path(self, user_id: str, world_id: str) -> Path:
        """
        获取用户世界的基础路径

        Args:
            user_id: 用户ID
            world_id: 世界ID

        Returns:
            用户世界的基础路径

        Raises:
            EntityNameValidationError: user_id/world_id 含路径形状（分隔符、
                dot segment、绝对路径、盘符）——两个身份分量会直接拼入文件
                系统路径，任何一处不合法都足以逃出 per-user staging 沙箱
                （与 import_world 的分量校验同规则）。
        """
        # 安全校验必须在创建任何目录之前拦截（_ensure_directories 等调用方
        # 会沿该路径 mkdir(parents=True)，先建后校验会留下任意目录链）
        if not self._is_safe_path_component(str(user_id)) or not self._is_safe_path_component(str(world_id)):
            raise EntityNameValidationError(f'非法的 user_id/world_id: {user_id!r}/{world_id!r}')

        return self.base_dir / FilePathConstants._SCRIPT_WRITER_USER_DATA_SUBDIR / str(user_id) / str(world_id)
    
    def _ensure_directories(self, user_id: str, world_id: str):
        """
        确保用户世界的所有目录存在
        
        Args:
            user_id: 用户ID
            world_id: 世界ID
        """
        base_path = self._get_user_world_path(user_id, world_id)
        
        # 创建所有必要的子目录
        (base_path / "characters").mkdir(parents=True, exist_ok=True)
        (base_path / "locations").mkdir(parents=True, exist_ok=True)
        (base_path / "props").mkdir(parents=True, exist_ok=True)
        (base_path / "scripts").mkdir(parents=True, exist_ok=True)
        (base_path / "worlds").mkdir(parents=True, exist_ok=True)
        
        # 确保 script_problem.json 文件存在
        script_problem_file = base_path / "script_problem.json"
        if not script_problem_file.exists():
            default_data = {"verdict": True, "problem": ""}
            script_problem_file.write_text(json.dumps(default_data, ensure_ascii=False, indent=2), encoding='utf-8')

    # ==================== 实体文件安全写入工具函数 ====================

    def _merge_entity_meta(self, old_data: Optional[dict], new_data: dict) -> dict:
        """
        合并实体 JSON：业务字段以 new_data 为准，受保护元数据字段缺失时从 old_data 补回。

        - world_id/user_id/created_at/create_time：new 缺失则从 old 补；都没有则补 created_at=now
        - updated_at/update_time：始终刷新为当前时间
        """
        merged = dict(new_data)
        now_iso = datetime.now().isoformat()
        for field in ENTITY_PROTECTED_META_FIELDS:
            if field not in merged and isinstance(old_data, dict) and field in old_data:
                merged[field] = old_data[field]
        # 创建时间兜底
        if not ('created_at' in merged or 'create_time' in merged):
            merged['created_at'] = now_iso
        # 更新时间始终刷新
        if 'update_time' in merged:
            merged['update_time'] = now_iso
        elif 'updated_at' in merged:
            merged['updated_at'] = now_iso
        else:
            merged['updated_at'] = now_iso
        return merged

    def _safe_write_entity_json(self, entity_dir: Path, file_prefix: str,
                                name_arg: str, content: str,
                                name_field: str = "name",
                                user_id: str = "0", world_id: str = "0",
                                name_label: Optional[str] = None) -> bool:
        """
        安全写入实体 JSON 文件（character/location/prop 通用），保证文件名与内容 name 一致、
        元数据字段不丢失。调用前需确保 entity_dir 已存在。

        - 文件名以 content 内的 name 为准（由 name_field 指定字段名），保证"文件名 == 内容 name"；
        - 调用方传入的 name_arg 与内容 name 不一致时，自动清理旧名文件（安全重命名）；
        - 保留并补全 world_id/user_id/created_at/updated_at 等元数据字段；
        - content 非 JSON 时退化为原样写入（兼容历史非 JSON 调用）；
        - name_label 非空时，按对应实体的跨平台文件名规则校验名称。
        """
        # 1. 解析 content
        #    - 看起来像 JSON（以 { 或 [ 开头）但解析失败 → 拒绝写入（避免坏 JSON 落盘成垃圾文件）
        #    - 其它（纯文本/markdown 等非 JSON）→ 原样写入（兼容历史调用）
        stripped = content.strip() if isinstance(content, str) else ''
        data = None
        if stripped[:1] in ('{', '['):
            try:
                data = json.loads(content)
            except (json.JSONDecodeError, ValueError) as e:
                logger.error(f"实体内容JSON格式错误，拒绝写入 (prefix={file_prefix}, name={name_arg}): {e}")
                return False

        if not isinstance(data, dict):
            # 非 JSON：原样写入，文件名沿用 name_arg（兼容历史调用，不做一致性/元数据保护）
            safe_name_arg = validate_entity_name(name_arg, name_label) if name_label else name_arg
            file_path = entity_dir / f"{file_prefix}{safe_name_arg}.json"
            try:
                file_path.write_text(content, encoding='utf-8')
                logger.warning(f"非JSON内容按原样写入（未做一致性/元数据保护）: {file_path}")
                return True
            except Exception as e:
                logger.error(f"写入实体文件失败 {file_path}: {e}")
                return False

        # 2. 取真实 name（以内容为准），保证文件名 == 内容 name
        real_name = data.get(name_field)
        if not isinstance(real_name, str) or not real_name.strip():
            real_name = name_arg if isinstance(name_arg, str) else str(name_arg)
        real_name = validate_entity_name(real_name, name_label) if name_label else real_name.strip()
        data[name_field] = real_name

        file_path = entity_dir / f"{file_prefix}{real_name}.json"

        # 3. 元数据合并/补全（读旧文件，若存在）
        #    必须先 merge 再 setdefault：否则调用方传入的 str user_id/world_id
        #    会抢先写入，导致旧文件中 int 类型的 world_id/user_id 等元数据被覆盖丢失。
        old_data = None
        if file_path.exists():
            try:
                old_raw = file_path.read_text(encoding='utf-8')
                old_parsed = json.loads(old_raw)
                if isinstance(old_parsed, dict):
                    old_data = old_parsed
            except Exception:
                old_data = None
        data = self._merge_entity_meta(old_data, data)
        # 注入 user_id/world_id（仅在内容与旧文件均缺失时补全，确保删除时权限校验能通过）
        data.setdefault('user_id', user_id)
        data.setdefault('world_id', world_id)

        # 角色主形象图被替换时，旧图自动归档到 image_history（供前端「历史形象图」查看）
        if file_prefix == "character_":
            self._archive_character_image_history(old_data, data)

        # 4. 写入
        try:
            file_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        except Exception as e:
            logger.error(f"写入实体文件失败 {file_path}: {e}")
            return False

        # 5. 重命名清理：name_arg 与 real_name 不一致时删除旧名文件
        if name_arg and name_arg != real_name:
            old_file = entity_dir / f"{file_prefix}{name_arg}.json"
            if old_file.exists() and old_file != file_path:
                try:
                    old_file.unlink()
                    logger.info(f"已清理旧名文件（重命名）: {old_file.name} -> {file_path.name}")
                except Exception as e:
                    logger.warning(f"清理旧名文件失败 {old_file}: {e}")

        return True

    @staticmethod
    def _archive_character_image_history(old_data: Optional[Dict[str, Any]], new_data: Dict[str, Any]) -> None:
        """角色形象图历史维护（image_history，最新在前）。

        - 旧主图非空，且被替换或被删除/清空（新图缺失、为空或不同）：旧图归档到历史头部；
          历史基线优先取 new_data 显式携带的（编辑弹窗回存场景），
          否则继承 old_data 的（agent 重建 JSON 时不带该字段）；
        - 主图未变化：new_data 未显式携带历史时从 old_data 继承，
          避免前端/agent 重建 JSON 导致历史丢失；
        - 换回旧图场景：当前主图从历史中移出；
        - 去重并截断到上限；异常不影响主写入流程。
        """
        try:
            old_history = (old_data or {}).get(CHARACTER_IMAGE_HISTORY_FIELD)
            old_history = old_history if isinstance(old_history, list) else []

            old_ref = (old_data or {}).get('reference_image')
            new_ref = new_data.get('reference_image')
            new_ref = new_ref.strip() if isinstance(new_ref, str) else ''
            if not isinstance(old_ref, str) or not old_ref.strip() or new_ref == old_ref.strip():
                # 旧图为空（首次生成/删除后重建）或图片未变化：仅继承历史
                if (CHARACTER_IMAGE_HISTORY_FIELD not in new_data and old_history):
                    new_data[CHARACTER_IMAGE_HISTORY_FIELD] = old_history
                return
            old_ref = old_ref.strip()

            history = new_data.get(CHARACTER_IMAGE_HISTORY_FIELD)
            if not isinstance(history, list):
                history = old_history
            # 旧主图归档到头部；当前主图若曾在历史中（换回旧图场景）则移出
            history = [old_ref] + [u for u in history if u != old_ref and u != new_ref]

            seen: Set[str] = set()
            deduped: List[str] = []
            for url in history:
                if not isinstance(url, str):
                    continue
                url = url.strip()
                if url and url not in seen:
                    seen.add(url)
                    deduped.append(url)
            new_data[CHARACTER_IMAGE_HISTORY_FIELD] = deduped[:CHARACTER_IMAGE_HISTORY_MAX_ENTRIES]
        except Exception as e:
            logger.warning(f"归档角色历史形象图失败（忽略，不影响保存）: {e}")

    # ==================== 路径管理工具函数 ====================
    
    def get_content_dir_path(self, user_id: str, world_id: str, content_type: str) -> str:
        """
        获取指定内容类型的目录路径
        
        Args:
            user_id: 用户ID
            world_id: 世界ID
            content_type: 内容类型 ('characters', 'locations', 'props', 'scripts', 'worlds')
            
        Returns:
            完整的目录路径字符串
        """
        self._ensure_directories(user_id, world_id)
        content_dir = self._get_user_world_path(user_id, world_id) / content_type
        return str(content_dir)
    
    def get_content_file_path(self, user_id: str, world_id: str, content_type: str, filename: str) -> str:
        """
        获取指定内容文件的完整路径
        
        Args:
            user_id: 用户ID
            world_id: 世界ID
            content_type: 内容类型 ('characters', 'locations', 'props', 'scripts', 'worlds')
            filename: 文件名
            
        Returns:
            完整的文件路径字符串
        """
        content_dir = self.get_content_dir_path(user_id, world_id, content_type)
        return os.path.join(content_dir, filename)
    
    def save_json_content(self, user_id: str, world_id: str, content_type: str, filename: str, data: dict) -> bool:
        """
        保存JSON内容到指定路径
        
        Args:
            user_id: 用户ID
            world_id: 世界ID
            content_type: 内容类型 ('characters', 'locations', 'props', 'scripts', 'worlds')
            filename: 文件名
            data: 要保存的数据
            
        Returns:
            是否保存成功
        """
        try:
            file_path = self.get_content_file_path(user_id, world_id, content_type, filename)
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"保存JSON文件失败 {file_path}: {e}")
            return False
    
    # ==================== 剧本问题管理 ====================
    
    def get_script_problem(self, user_id: str = "0", world_id: str = "0") -> Dict[str, Any]:
        """
        获取剧本问题文件内容
        
        Args:
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            dict: 包含 verdict (bool) 和 problem (str) 的字典
                 verdict: True表示通过，False表示不通过
                 problem: 剧本问题文本内容
        """
        self._ensure_directories(user_id, world_id)
        script_problem_file = self._get_user_world_path(user_id, world_id) / "script_problem.json"
        
        try:
            if script_problem_file.exists():
                content = script_problem_file.read_text(encoding='utf-8')
                return json.loads(content)
            return {"verdict": True, "problem": ""}
        except Exception as e:
            print(f"读取剧本问题文件失败: {e}")
            return {"verdict": True, "problem": ""}
    
    def set_script_problem(self, verdict: bool, problem: str, user_id: str = "0", world_id: str = "0") -> bool:
        """
        设置剧本问题文件内容
        
        Args:
            verdict: 审核结果，True表示通过，False表示不通过
            problem: 剧本问题文本（通常是审核报告）
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            是否保存成功
        """
        self._ensure_directories(user_id, world_id)
        script_problem_file = self._get_user_world_path(user_id, world_id) / "script_problem.json"
        
        try:
            data = {
                "verdict": verdict,
                "problem": problem
            }
            script_problem_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            print(f"✓ 剧本问题已保存: {script_problem_file} (verdict: {verdict})")
            return True
        except Exception as e:
            print(f"✗ 保存剧本问题失败: {e}")
            return False
    
    # ==================== 角色卡管理 ====================
    
    def list_characters(self, user_id: str = "0", world_id: str = "0") -> List[Dict[str, str]]:
        """
        列出所有角色卡（JSON格式）
        
        Args:
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
        
        Returns:
            角色卡列表，每个元素包含 name, file_path, content
        """
        self._ensure_directories(user_id, world_id)
        characters_dir = self._get_user_world_path(user_id, world_id) / "characters"
        characters = []
        
        if not characters_dir.exists():
            return characters
        
        for file_path in characters_dir.glob("character_*.json"):
            try:
                json_content = file_path.read_text(encoding='utf-8')
                char_data = json.loads(json_content)
                
                # 从JSON数据生成可读的内容
                readable_content = self._format_character_json(char_data)
                
                characters.append({
                    'name': char_data.get('name', file_path.stem.replace('character_', '')),
                    'file_path': str(file_path),
                    'content': readable_content,
                    'size': len(readable_content),
                    'json_data': char_data
                })
            except Exception as e:
                print(f"读取角色卡失败 {file_path}: {e}")
        
        return characters
    
    def get_character(self, character_name: str, user_id: str = "0", world_id: str = "0") -> Optional[str]:
        """
        获取指定角色卡内容（格式化字符串）
        
        Args:
            character_name: 角色名称
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            角色卡内容，如果不存在返回 None
        """
        self._ensure_directories(user_id, world_id)
        characters_dir = self._get_user_world_path(user_id, world_id) / "characters"
        
        # 尝试多种文件名格式
        possible_files = [
            characters_dir / f"character_{character_name}.json",
            characters_dir / f"{character_name}.json"
        ]
        
        for file_path in possible_files:
            if file_path.exists():
                try:
                    json_content = file_path.read_text(encoding='utf-8')
                    char_data = json.loads(json_content)
                    return self._format_character_json(char_data)
                except Exception as e:
                    print(f"读取角色卡失败 {character_name}: {e}")
        
        return None
    
    def resolve_character_file_path(
        self, character_name: str, user_id: str = "0", world_id: str = "0"
    ) -> Optional[Path]:
        """
        解析角色 JSON 文件真实路径。

        查找顺序：
        1. character_{name}.json
        2. character_{sanitize(name)}.json（空格/特殊字符转下划线）
        3. {name}.json
        4. 扫描 characters/character_*.json，按 JSON 内 name 字段匹配
        """
        self._ensure_directories(user_id, world_id)
        characters_dir = self._get_user_world_path(user_id, world_id) / "characters"
        if not characters_dir.exists():
            return None

        name = (character_name or "").strip()
        if not name:
            return None

        # 候选 1/3 直接用原始 name 拼接文件名：含路径分隔符 / 盘符 / '..' 组件的
        # name 会把解析结果带出 characters/ 目录。character.name 来自 DB
        # （POST/PUT /api/characters 仅校验非空），delete_staging_asset 与
        # staging_file_exists 都以本函数为唯一文件出口，必须在此拒绝穿越。
        _np = Path(name)
        if '/' in name or '\\' in name or _np.is_absolute() or _np.drive or '..' in _np.parts:
            logger.warning(f"resolve_character_file_path: rejected suspicious character name {name!r}")
            return None

        # 与 mcp_tool._sanitize_filename 对齐的轻量清理（避免循环导入）
        safe_name = re.sub(r'[<>:"/\\|?*]', '_', name)
        safe_name = re.sub(r'\s+', '_', safe_name).strip('._')
        if len(safe_name) > 50:
            safe_name = safe_name[:50]

        candidates = [
            characters_dir / f"character_{name}.json",
            characters_dir / f"character_{safe_name}.json",
            characters_dir / f"{name}.json",
        ]
        # 去重但保序
        seen = set()
        unique_candidates = []
        for p in candidates:
            key = str(p)
            if key not in seen:
                seen.add(key)
                unique_candidates.append(p)

        for file_path in unique_candidates:
            if file_path.exists():
                return file_path

        # 回退：扫描 JSON 内 name 字段（兼容拼音/临时文件名）
        for file_path in characters_dir.glob("character_*.json"):
            try:
                char_data = json.loads(file_path.read_text(encoding='utf-8'))
                if isinstance(char_data, dict) and (char_data.get('name') or '').strip() == name:
                    return file_path
            except Exception as e:
                print(f"扫描角色卡失败 {file_path}: {e}")

        return None

    def get_character_json(self, character_name: str, user_id: str = "0", world_id: str = "0") -> Optional[dict]:
        """
        获取指定角色卡的原始JSON数据（用于数据库操作）
        
        Args:
            character_name: 角色名称
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            角色卡JSON字典，如果不存在返回 None
        """
        file_path = self.resolve_character_file_path(character_name, user_id, world_id)
        if not file_path:
            return None

        try:
            json_content = file_path.read_text(encoding='utf-8')
            return json.loads(json_content)
        except Exception as e:
            print(f"读取角色卡JSON失败 {character_name} ({file_path}): {e}")
            return None
    
    def save_character(self, character_name: str, content: str, user_id: str = "0", world_id: str = "0") -> bool:
        """
        保存角色卡（JSON格式）
        
        Args:
            character_name: 角色名称
            content: 角色卡内容（JSON字符串）
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
        
        Returns:
            是否保存成功
        """
        self._ensure_directories(user_id, world_id)
        characters_dir = self._get_user_world_path(user_id, world_id) / "characters"
        return self._safe_write_entity_json(
            characters_dir, "character_", character_name, content, "name", user_id, world_id,
            name_label="角色名称",
        )
    
    def delete_character(self, character_name: str, user_id: str = "0", world_id: str = "0") -> bool:
        """
        删除角色卡
        
        Args:
            character_name: 角色名称
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            是否删除成功
        """
        self._ensure_directories(user_id, world_id)
        characters_dir = self._get_user_world_path(user_id, world_id) / "characters"
        file_path = characters_dir / f"character_{character_name}.json"
        
        if not file_path.exists():
            return False
        
        try:
            file_path.unlink()
            print(f"✓ 角色卡已删除: {file_path}")
            return True
        except Exception as e:
            print(f"✗ 删除角色卡失败 {character_name}: {e}")
            return False
    
    def get_all_characters_content(self, user_id: str = "0", world_id: str = "0") -> str:
        """
        获取所有角色卡的内容，用于提供给 AI
        
        Args:
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
        
        Returns:
            所有角色卡内容的汇总字符串
        """
        characters = self.list_characters(user_id, world_id)
        
        if not characters:
            return "当前没有任何角色卡。"
        
        result = f"# 现有角色卡 (共 {len(characters)} 个)\n\n"
        
        for char in characters:
            result += f"## {char['name']}\n\n"
            result += f"```markdown\n{char['content']}\n```\n\n"
            result += "---\n\n"
        
        return result
    
    # ==================== 剧本管理 ====================
    
    def list_scripts(self, user_id: str = "0", world_id: str = "0") -> List[Dict[str, str]]:
        """
        列出所有剧本（JSON格式）
        
        Args:
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
        
        Returns:
            剧本列表，每个元素包含 name, file_path, content, episode_number
        """
        self._ensure_directories(user_id, world_id)
        scripts_dir = self._get_user_world_path(user_id, world_id) / "scripts"
        scripts = []
        
        if not scripts_dir.exists():
            return scripts
        
        for file_path in scripts_dir.glob("*.json"):
            try:
                content = file_path.read_text(encoding='utf-8')
                script_data = json.loads(content)

                # 从JSON数据中获取信息
                title = script_data.get('title', file_path.stem)
                episode_number = script_data.get('episode_number', None)
                script_content = script_data.get('content', '')

                # 生成展示名称：第x集：title
                if episode_number is not None:
                    display_name = f"第{episode_number}集：{title}"
                else:
                    display_name = title

                scripts.append({
                    'name': title,
                    'file_name': file_path.stem,  # 磁盘文件名（不含扩展名）
                    'display_name': display_name,
                    'file_path': str(file_path),
                    'content': script_content,
                    'size': len(script_content),
                    'episode': episode_number,
                    'episode_number': episode_number,  # 保持兼容性
                    'title': title,
                    'created_at': script_data.get('create_time', ''),
                    'updated_at': script_data.get('update_time', '')
                })
            except Exception as e:
                print(f"读取剧本失败 {file_path}: {e}")
        
        return scripts
    
    def get_script(self, script_name: str, user_id: str = "0", world_id: str = "0") -> Optional[Dict]:
        """
        获取指定剧本内容（JSON格式）
        
        Args:
            script_name: 剧本名称或文件名
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            剧本数据字典，如果不存在返回 None
        """
        self._ensure_directories(user_id, world_id)
        scripts_dir = self._get_user_world_path(user_id, world_id) / "scripts"
        
        # 尝试不同的文件名格式
        possible_files = [
            scripts_dir / f"{script_name}.json",
            scripts_dir / f"script_{script_name}.json",
            scripts_dir / script_name if script_name.endswith('.json') else None
        ]

        for file_path in possible_files:
            if file_path and file_path.exists():
                try:
                    content = file_path.read_text(encoding='utf-8')
                    return json.loads(content)
                except Exception as e:
                    print(f"读取剧本失败 {file_path}: {e}")
                    continue

        # 回退：遍历所有 json 文件，按 title 或 episode_number 匹配
        if scripts_dir.exists():
            for fp in scripts_dir.glob("*.json"):
                try:
                    data = json.loads(fp.read_text(encoding='utf-8'))
                    if data.get('title') == script_name or str(data.get('episode_number')) == script_name:
                        return data
                except Exception:
                    continue

        return None
    
    def save_script(self, script_name: str, content: str, user_id: str = "0", world_id: str = "0") -> bool:
        """
        保存剧本

        Args:
            script_name: 剧本名称或集数
            content: 剧本内容（JSON格式字符串）
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"

        Returns:
            是否保存成功
        """
        self._ensure_directories(user_id, world_id)
        scripts_dir = self._get_user_world_path(user_id, world_id) / "scripts"

        # 解析 content 获取 episode_number / title
        episode_number = None
        title = script_name
        content_data = None
        try:
            content_data = json.loads(content)
            episode_number = content_data.get('episode_number')
            # episode_number 参与输出文件名构造（filename = f"{episode_number}.json"），
            # 必须与 agent 路径 create_script_json（mcp_tool.py）保持同一不变量：正整数。
            # 拒绝字符串等任意类型，防止 "../" 路径穿越把文件写出 scripts 目录。
            if episode_number is not None and (
                isinstance(episode_number, bool)
                or not isinstance(episode_number, int)
                or episode_number < 1
            ):
                raise EntityNameValidationError('集数(episode_number)必须为正整数')
            title = content_data.get('title', script_name)
        except (json.JSONDecodeError, AttributeError, TypeError):
            pass

        if isinstance(content_data, dict):
            title = validate_entity_name(title, '剧本标题')
            content_data['title'] = title
            if episode_number is None:
                script_name = validate_entity_name(script_name, '剧本标题')
        else:
            script_name = validate_entity_name(script_name, '剧本标题')

        # 确定文件名：优先使用 episode_number
        if episode_number is not None:
            filename = f"{episode_number}.json"
        else:
            filename = f"script_{script_name}.json"

        file_path = scripts_dir / filename

        # 清理旧格式文件：如果旧 script_{title}.json 存在且与新文件名不同，删除旧文件
        if episode_number is not None:
            old_file = scripts_dir / f"script_{title}.json"
            if old_file.exists() and old_file != file_path:
                try:
                    old_file.unlink()
                    print(f"✓ 已清理旧格式文件: {old_file}")
                except Exception as e:
                    print(f"⚠ 清理旧文件失败: {e}")

        # 写入：JSON 内容做元数据合并/补全，避免 world_id/user_id/时间戳 等被覆盖丢失
        if isinstance(content_data, dict):
            old_data = None
            if file_path.exists():
                try:
                    old_parsed = json.loads(file_path.read_text(encoding='utf-8'))
                    if isinstance(old_parsed, dict):
                        old_data = old_parsed
                except Exception:
                    old_data = None
            # 先 merge 再 setdefault，避免 str 形参覆盖旧文件中的 int 元数据
            merged = self._merge_entity_meta(old_data, content_data)
            merged.setdefault('user_id', user_id)
            merged.setdefault('world_id', world_id)
            write_text = json.dumps(merged, ensure_ascii=False, indent=2)
        else:
            write_text = content

        try:
            file_path.write_text(write_text, encoding='utf-8')
            print(f"✓ 剧本已保存: {file_path}")
            return True
        except Exception as e:
            print(f"✗ 保存剧本失败 {script_name}: {e}")
            return False
    
    def delete_script(self, script_name: str, user_id: str = "0", world_id: str = "0") -> bool:
        """
        删除剧本

        Args:
            script_name: 剧本名称或集数
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"

        Returns:
            是否删除成功
        """
        self._ensure_directories(user_id, world_id)
        scripts_dir = self._get_user_world_path(user_id, world_id) / "scripts"

        # 尝试不同的文件名格式
        possible_files = [
            scripts_dir / f"{script_name}.json",
            scripts_dir / f"script_{script_name}.json",
            scripts_dir / script_name if script_name.endswith('.json') else None
        ]

        for file_path in possible_files:
            if file_path and file_path.exists():
                try:
                    file_path.unlink()
                    print(f"✓ 剧本已删除: {file_path}")
                    return True
                except Exception as e:
                    print(f"✗ 删除剧本失败 {script_name}: {e}")
                    continue

        # 回退：遍历所有 json 文件，按 title 或 episode_number 匹配
        if scripts_dir.exists():
            for fp in scripts_dir.glob("*.json"):
                try:
                    data = json.loads(fp.read_text(encoding='utf-8'))
                    if data.get('title') == script_name or str(data.get('episode_number')) == script_name:
                        fp.unlink()
                        print(f"✓ 剧本已删除: {fp}")
                        return True
                except Exception:
                    continue

        return False
    
    # ==================== 场景管理 ====================
    
    def list_locations(self, user_id: str = "0", world_id: str = "0") -> List[Dict[str, str]]:
        """列出所有场景"""
        self._ensure_directories(user_id, world_id)
        locations_dir = self._get_user_world_path(user_id, world_id) / "locations"
        locations = []
        
        if not locations_dir.exists():
            return locations
        
        for file_path in locations_dir.glob("location_*.json"):
            try:
                json_content = file_path.read_text(encoding='utf-8')
                loc_data = json.loads(json_content)
                readable_content = self._format_location_json(loc_data)
                
                locations.append({
                    'name': loc_data.get('name', file_path.stem.replace('location_', '')),
                    'file_path': str(file_path),
                    'content': readable_content,
                    'size': len(readable_content),
                    'json_data': loc_data
                })
            except Exception as e:
                print(f"读取场景文件失败 {file_path}: {e}")
        
        return sorted(locations, key=lambda x: x['name'])
    
    def get_location(self, location_name: str, user_id: str = "0", world_id: str = "0") -> Optional[str]:
        """读取场景内容"""
        self._ensure_directories(user_id, world_id)
        locations_dir = self._get_user_world_path(user_id, world_id) / "locations"
        
        # 尝试多种文件名格式
        possible_files = [
            locations_dir / f"location_{location_name}.json",
            locations_dir / f"{location_name}.json"
        ]
        
        for file_path in possible_files:
            if file_path.exists():
                try:
                    json_content = file_path.read_text(encoding='utf-8')
                    loc_data = json.loads(json_content)
                    return self._format_location_json(loc_data)
                except Exception as e:
                    print(f"读取场景失败 {location_name}: {e}")
        
        return None
    
    def get_location_json(self, location_name: str, user_id: str = "0", world_id: str = "0") -> Optional[dict]:
        """
        获取指定场景的原始JSON数据（用于数据库操作）
        
        Args:
            location_name: 场景名称
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            场景JSON字典，如果不存在返回 None
        """
        self._ensure_directories(user_id, world_id)
        locations_dir = self._get_user_world_path(user_id, world_id) / "locations"
        
        # 尝试多种文件名格式
        possible_files = [
            locations_dir / f"location_{location_name}.json",
            locations_dir / f"{location_name}.json"
        ]
        
        for file_path in possible_files:
            if file_path.exists():
                try:
                    json_content = file_path.read_text(encoding='utf-8')
                    loc_data = json.loads(json_content)
                    return loc_data  # 直接返回JSON字典
                except Exception as e:
                    print(f"读取场景JSON失败 {location_name}: {e}")
        
        return None
    
    def save_location(self, location_name: str, content: str, user_id: str = "0", world_id: str = "0") -> bool:
        """保存场景"""
        self._ensure_directories(user_id, world_id)
        locations_dir = self._get_user_world_path(user_id, world_id) / "locations"
        return self._safe_write_entity_json(
            locations_dir, "location_", location_name, content, "name", user_id, world_id,
            name_label="场景名称",
        )
    
    def delete_location(self, location_name: str, user_id: str = "0", world_id: str = "0") -> bool:
        """删除场景"""
        self._ensure_directories(user_id, world_id)
        locations_dir = self._get_user_world_path(user_id, world_id) / "locations"
        file_path = locations_dir / f"location_{location_name}.json"
        
        if not file_path.exists():
            return False
        
        try:
            file_path.unlink()
            print(f"✓ 场景已删除: {file_path}")
            return True
        except Exception as e:
            print(f"✗ 删除场景失败 {location_name}: {e}")
            return False
    
    # ==================== 世界管理 ====================
    
    def get_world_json(self, user_id: str = "0", world_id: str = "0") -> Optional[dict]:
        """
        获取世界信息的JSON数据
        
        Args:
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            世界JSON字典，如果不存在返回 None
        """
        self._ensure_directories(user_id, world_id)
        worlds_dir = self._get_user_world_path(user_id, world_id) / "worlds"
        file_path = worlds_dir / f"world_{world_id}.json"
        
        if file_path.exists():
            try:
                json_content = file_path.read_text(encoding='utf-8')
                world_data = json.loads(json_content)
                world_data['story_type'] = StoryType.normalize(world_data.get('story_type'))
                return world_data
            except Exception as e:
                print(f"读取世界JSON失败 world_id={world_id}: {e}")
        
        return None
    
    def save_world(self, world_data: dict, user_id: str = "0", world_id: str = "0") -> bool:
        """
        保存世界信息（JSON格式）
        
        Args:
            world_data: 世界数据字典
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
        
        Returns:
            是否保存成功
        """
        self._ensure_directories(user_id, world_id)
        worlds_dir = self._get_user_world_path(user_id, world_id) / "worlds"
        file_path = worlds_dir / f"world_{world_id}.json"
        
        try:
            world_data['story_type'] = StoryType.normalize(world_data.get('story_type'))
            world_json = json.dumps(world_data, ensure_ascii=False, indent=2)
            file_path.write_text(world_json, encoding='utf-8')
            print(f"✓ 世界信息已保存: {file_path}")
            return True
        except Exception as e:
            print(f"✗ 保存世界信息失败 world_id={world_id}: {e}")
            return False
    
    # ==================== 道具管理 ====================
    
    def list_props(self, user_id: str = "0", world_id: str = "0") -> List[Dict[str, str]]:
        """列出所有道具"""
        self._ensure_directories(user_id, world_id)
        props_dir = self._get_user_world_path(user_id, world_id) / "props"
        props = []
        
        if not props_dir.exists():
            return props
        
        for file_path in props_dir.glob("prop_*.json"):
            try:
                json_content = file_path.read_text(encoding='utf-8')
                prop_data = json.loads(json_content)
                readable_content = self._format_prop_json(prop_data)
                
                props.append({
                    'name': prop_data.get('name', file_path.stem.replace('prop_', '')),
                    'file_path': str(file_path),
                    'content': readable_content,
                    'size': len(readable_content),
                    'json_data': prop_data
                })
            except Exception as e:
                print(f"读取道具文件失败 {file_path}: {e}")
        
        return sorted(props, key=lambda x: x['name'])
    
    def get_prop(self, prop_name: str, user_id: str = "0", world_id: str = "0") -> Optional[str]:
        """读取道具内容"""
        self._ensure_directories(user_id, world_id)
        props_dir = self._get_user_world_path(user_id, world_id) / "props"
        
        # 尝试多种文件名格式
        possible_files = [
            props_dir / f"prop_{prop_name}.json",
            props_dir / f"{prop_name}.json"
        ]
        
        for file_path in possible_files:
            if file_path.exists():
                try:
                    json_content = file_path.read_text(encoding='utf-8')
                    prop_data = json.loads(json_content)
                    return self._format_prop_json(prop_data)
                except Exception as e:
                    print(f"读取道具失败 {prop_name}: {e}")
        
        return None
    
    def get_prop_json(self, prop_name: str, user_id: str = "0", world_id: str = "0") -> Optional[dict]:
        """
        获取指定道具的原始JSON数据（用于数据库操作）
        
        Args:
            prop_name: 道具名称
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
            
        Returns:
            道具JSON字典，如果不存在返回 None
        """
        self._ensure_directories(user_id, world_id)
        props_dir = self._get_user_world_path(user_id, world_id) / "props"
        
        # 尝试多种文件名格式
        possible_files = [
            props_dir / f"prop_{prop_name}.json",
            props_dir / f"{prop_name}.json"
        ]
        
        for file_path in possible_files:
            if file_path.exists():
                try:
                    json_content = file_path.read_text(encoding='utf-8')
                    prop_data = json.loads(json_content)
                    return prop_data  # 直接返回JSON字典
                except Exception as e:
                    print(f"读取道具JSON失败 {prop_name}: {e}")
        
        return None
    
    def save_prop(self, prop_name: str, content: str, user_id: str = "0", world_id: str = "0") -> bool:
        """保存道具"""
        self._ensure_directories(user_id, world_id)
        props_dir = self._get_user_world_path(user_id, world_id) / "props"
        return self._safe_write_entity_json(props_dir, "prop_", prop_name, content, "name", user_id, world_id)
    
    def delete_prop(self, prop_name: str, user_id: str = "0", world_id: str = "0") -> bool:
        """删除道具"""
        self._ensure_directories(user_id, world_id)
        props_dir = self._get_user_world_path(user_id, world_id) / "props"
        file_path = props_dir / f"prop_{prop_name}.json"
        
        if not file_path.exists():
            return False
        
        try:
            file_path.unlink()
            print(f"✓ 道具已删除: {file_path}")
            return True
        except Exception as e:
            print(f"✗ 删除道具失败 {prop_name}: {e}")
            return False
    
    # ==================== JSON格式化方法 ====================
    
    def _format_character_json(self, char_data: Dict) -> str:
        """将角色JSON数据格式化为可读的文本"""
        content = f"# {char_data.get('name', '未知角色')}\n\n"
        
        if char_data.get('age'):
            content += f"**年龄**: {char_data['age']}\n\n"
        
        if char_data.get('identity'):
            content += f"**身份**: {char_data['identity']}\n\n"
        
        if char_data.get('appearance'):
            content += f"## 外貌\n{char_data['appearance']}\n\n"
        
        if char_data.get('personality'):
            content += f"## 性格\n{char_data['personality']}\n\n"
        
        if char_data.get('behavior'):
            content += f"## 行为习惯\n{char_data['behavior']}\n\n"
        
        if char_data.get('other_info'):
            content += f"## 其他信息\n{char_data['other_info']}\n\n"
        
        if char_data.get('reference_image'):
            content += f"**参考图片**: {char_data['reference_image']}\n\n"
        
        return content
    
    def _format_location_json(self, loc_data: Dict) -> str:
        """将场景JSON数据格式化为可读的文本"""
        content = f"# {loc_data.get('name', '未知场景')}\n\n"
        
        if loc_data.get('parent_id'):
            content += f"**父级场景**: {loc_data['parent_id']}\n\n"
        
        if loc_data.get('description'):
            content += f"## 场景描述\n{loc_data['description']}\n\n"
        
        if loc_data.get('reference_image'):
            content += f"**参考图片**: {loc_data['reference_image']}\n\n"
        
        return content
    
    def _format_prop_json(self, prop_data: Dict) -> str:
        """将道具JSON数据格式化为可读的文本"""
        content = f"# {prop_data.get('name', '未知道具')}\n\n"
        
        if prop_data.get('type'):
            content += f"**类型**: {prop_data['type']}\n\n"
        
        if prop_data.get('description'):
            content += f"## 道具描述\n{prop_data['description']}\n\n"
        
        if prop_data.get('reference_image'):
            content += f"**参考图片**: {prop_data['reference_image']}\n\n"
        
        return content

    # ==================== 辅助方法 ====================
    
    def get_context_for_ai(self, user_id: str = "0", world_id: str = "0", summary_only: bool = False) -> str:
        """
        获取完整的上下文信息供 AI 使用
        包括世界信息、角色卡、剧本、场景和道具的完整内容
        
        Args:
            user_id: 用户ID，默认为 "7"
            world_id: 世界ID，默认为 "1"
            summary_only: 是否只返回摘要（200字符），默认False返回完整内容
        
        Returns:
            格式化的上下文字符串，包含所有文件的完整内容或摘要
        """
        context = "# 项目文件资源\n\n"
        
        # 世界信息
        world_data = self.get_world_json(user_id, world_id)
        if world_data:
            context += f"## 世界信息\n\n"
            context += f"**世界名称**: {world_data.get('name', '未命名')}\n\n"
            
            story_type = world_data.get('story_type') or 'dialogue'
            story_type_labels = {
                'dialogue': '对话剧情',
                'narration': '旁白解说',
                'music_mv': '音乐MV',
            }
            context += f"**故事类型**: {story_type_labels.get(story_type, '对话剧情')} ({story_type})\n\n"

            if world_data.get('story_outline'):
                context += f"**故事大纲**:\n{world_data.get('story_outline')}\n\n"
            
            if world_data.get('visual_style'):
                context += f"**画面风格**:\n{world_data.get('visual_style')}\n\n"
            
            if world_data.get('era_environment'):
                context += f"**时代环境**:\n{world_data.get('era_environment')}\n\n"
            
            if world_data.get('color_language'):
                context += f"**色彩语言**:\n{world_data.get('color_language')}\n\n"
            
            context += "---\n\n"
        
        # 角色卡信息
        characters = self.list_characters(user_id, world_id)
        context += f"## 角色卡 ({len(characters)} 个)\n\n"
        
        if characters:
            for char in characters:
                char_data = self.get_character(char['name'], user_id, world_id)
                if char_data:
                    context += f"### {char['name']}\n\n"
                    if summary_only:
                        # 只返回前200字符作为摘要
                        summary = char_data[:200]
                        context += f"```\n{summary}\n... (内容已截断，完整内容请使用read_character_json工具读取)\n```\n\n"
                    else:
                        context += f"```\n{char_data}\n```\n\n"
        else:
            context += "暂无角色卡\n\n"
        
        # 剧本信息
        scripts = self.list_scripts(user_id, world_id)
        context += f"## 剧本 ({len(scripts)} 个)\n\n"
        
        if scripts:
            for script in scripts:
                # 优先使用 file_name（集数）查找，回退到 title
                lookup_key = script.get('file_name', script['name'])
                script_data = self.get_script(lookup_key, user_id, world_id)
                if script_data:
                    content_str = script_data.get('content', '') if isinstance(script_data, dict) else str(script_data)
                    context += f"### {script['name']}\n\n"
                    if summary_only:
                        # 只返回前200字符作为摘要
                        summary = content_str[:200]
                        context += f"```\n{summary}\n... (内容已截断，完整内容请使用read_script_json工具读取)\n```\n\n"
                    else:
                        context += f"```\n{content_str}\n```\n\n"
        else:
            context += "暂无剧本\n\n"
        
        # 场景信息
        locations = self.list_locations(user_id, world_id)
        context += f"## 场景 ({len(locations)} 个)\n\n"
        
        if locations:
            for loc in locations:
                loc_data = self.get_location(loc['name'], user_id, world_id)
                if loc_data:
                    context += f"### {loc['name']}\n\n"
                    if summary_only:
                        # 只返回前200字符作为摘要
                        summary = loc_data[:200]
                        context += f"```\n{summary}\n... (内容已截断，完整内容请使用read_location_json工具读取)\n```\n\n"
                    else:
                        context += f"```\n{loc_data}\n```\n\n"
        else:
            context += "暂无场景\n\n"
        
        # 道具信息
        props = self.list_props(user_id, world_id)
        context += f"## 道具 ({len(props)} 个)\n\n"
        
        if props:
            for prop in props:
                prop_data = self.get_prop(prop['name'], user_id, world_id)
                if prop_data:
                    context += f"### {prop['name']}\n\n"
                    if summary_only:
                        # 只返回前200字符作为摘要
                        summary = prop_data[:200]
                        context += f"```\n{summary}\n... (内容已截断，完整内容请使用read_prop_json工具读取)\n```\n\n"
                    else:
                        context += f"```\n{prop_data}\n```\n\n"
        else:
            context += "暂无道具\n\n"
        
        return context
    
    def clear_user_world_directory(self, user_id: str, world_id: str) -> bool:
        """
        清空用户世界目录中的所有内容
        删除 characters, locations, props, scripts, worlds 目录及其内容
        以及 script_problem.json 和 agent_history 目录
        
        Args:
            user_id: 用户ID
            world_id: 世界ID
            
        Returns:
            是否清空成功
        """
        import shutil
        
        try:
            base_path = self._get_user_world_path(user_id, world_id)
            
            if not base_path.exists():
                print(f"目录不存在，无需清空: {base_path}")
                return True
            
            # 删除所有子目录和文件
            directories_to_clear = ['characters', 'locations', 'props', 'scripts', 'worlds', 'agent_history']
            files_to_clear = ['script_problem.json']
            
            deleted_count = 0
            
            # 删除目录
            for dir_name in directories_to_clear:
                dir_path = base_path / dir_name
                if dir_path.exists():
                    shutil.rmtree(dir_path)
                    deleted_count += 1
                    print(f"✓ 已删除目录: {dir_path}")
            
            # 删除文件
            for file_name in files_to_clear:
                file_path = base_path / file_name
                if file_path.exists():
                    file_path.unlink()
                    deleted_count += 1
                    print(f"✓ 已删除文件: {file_path}")
            
            print(f"✓ 用户世界目录已清空: {base_path} (删除了 {deleted_count} 项)")
            
            # 重新初始化目录结构
            self._ensure_directories(user_id, world_id)
            print(f"✓ 目录结构已重新初始化")
            
            return True
        except Exception as e:
            print(f"✗ 清空用户世界目录失败: {e}")
            return False

    # ==================== 导出/导入 ====================

    # 匹配 reference_image URL 的正则：{SERVER_HOST}/upload/{type}/pic/{filename}
    _IMAGE_URL_PATTERN = re.compile(r'/upload/(character|location|props)/pic/([^"\s\'}\]]+)')

    # 匹配 default_voice URL 的正则：{SERVER_HOST}/upload/character/voice/{filename}
    _VOICE_URL_PATTERN = re.compile(r'/upload/character/voice/([^"\s\'}\]]+)')

    # 音频扩展名白名单
    _AUDIO_EXTENSIONS = {'.mp3', '.wav', '.ogg', '.m4a', '.aac', '.flac'}

    # 导出时需要清除的数据库字段
    _DB_ID_FIELDS = {'id', 'world_id', 'user_id', 'create_time', 'update_time'}

    def _strip_db_ids(self, data: Any) -> Any:
        """
        清除 JSON 顶层 dict 中的数据库 ID 字段，避免跨世界导入时 ID 冲突。
        仅清除顶层字段，不递归处理嵌套 dict。
        """
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in self._DB_ID_FIELDS}
        return data

    def _collect_voice_from_url(self, url: str) -> Optional[Tuple[str, Path]]:
        """
        从音频 URL 中提取文件名和实际文件路径。

        Args:
            url: 音频 URL，如 http://host/upload/character/voice/voice_001.wav

        Returns:
            (filename, file_path) 或 None
        """
        if not url or not isinstance(url, str):
            return None
        match = self._VOICE_URL_PATTERN.search(url)
        if not match:
            return None
        filename = match.group(1)
        # 路径穿越防护：只允许纯文件名，拒绝目录分隔符/父目录引用/空字节，
        # 否则导出时可借此读取项目内任意文件
        if any(s in filename for s in ('/', '\\', '..', '\x00')):
            return None
        ext = os.path.splitext(filename)[1].lower()
        if ext not in self._AUDIO_EXTENSIONS:
            return None
        file_path = self.base_dir / UploadPathConstants.UPLOAD_ROOT / UploadPathConstants.CHARACTER_VOICE_DIR / filename
        if file_path.exists():
            return (filename, file_path)
        return None

    def _collect_image_from_url(self, url: str) -> Optional[Tuple[str, str, Path]]:
        """
        从图片 URL 中提取类型、文件名和实际文件路径

        Args:
            url: 图片 URL，如 http://host/upload/character/pic/uuid.png

        Returns:
            (image_type, filename, file_path) 或 None
        """
        if not url or not isinstance(url, str):
            return None
        match = self._IMAGE_URL_PATTERN.search(url)
        if not match:
            return None
        image_type = match.group(1)  # character / location / props
        filename = match.group(2)    # uuid.png
        # 路径穿越防护：只允许纯文件名，拒绝目录分隔符/父目录引用/空字节，
        # 否则导出时可借此读取项目内任意文件（如 /upload/character/pic/../../config/xxx）
        if any(s in filename for s in ('/', '\\', '..', '\x00')):
            return None
        file_path = self.base_dir / UploadPathConstants.UPLOAD_ROOT / image_type / "pic" / filename
        if file_path.exists():
            return (image_type, filename, file_path)
        return None

    def _rewrite_image_urls(self, data: Any, image_mapping: Dict[str, str], collected: Set[str],
                             zipf: Optional[zipfile.ZipFile] = None,
                             audio_mapping: Optional[Dict[str, str]] = None,
                             collected_audios: Optional[Set[str]] = None) -> Any:
        """
        递归扫描 JSON 数据，替换图片/音频 URL 为相对路径，并收集文件到 zip

        Args:
            data: JSON 数据（dict/list/str/其他）
            image_mapping: URL → 相对路径 的映射表（会被修改）
            collected: 已收集的图片文件名集合（会被修改）
            zipf: zipfile 对象，如果提供则将图片/音频写入 zip
            audio_mapping: 音频 filename → original_url_path 的映射表
            collected_audios: 已收集的音频文件名集合

        Returns:
            处理后的数据
        """
        if isinstance(data, dict):
            result = {}
            for key, value in data.items():
                if key == 'reference_image' and isinstance(value, str) and value.strip():
                    # 单张参考图
                    info = self._collect_image_from_url(value)
                    if info:
                        image_type, filename, file_path = info
                        rel_path = f"images/{filename}"
                        if filename not in collected and zipf:
                            zipf.write(file_path, rel_path)
                            collected.add(filename)
                        result[key] = rel_path
                        image_mapping[filename] = f"/upload/{image_type}/pic/{filename}"
                    else:
                        result[key] = value
                elif key == 'reference_images' and isinstance(value, list):
                    # 多角度参考图列表
                    new_list = []
                    for item in value:
                        if isinstance(item, dict) and 'url' in item:
                            info = self._collect_image_from_url(item['url'])
                            if info:
                                image_type, filename, file_path = info
                                rel_path = f"images/{filename}"
                                if filename not in collected and zipf:
                                    zipf.write(file_path, rel_path)
                                    collected.add(filename)
                                new_item = {**item, 'url': rel_path}
                                image_mapping[filename] = f"/upload/{image_type}/pic/{filename}"
                            else:
                                new_item = item
                            new_list.append(new_item)
                        else:
                            new_list.append(item)
                    result[key] = new_list
                elif key == 'default_voice' and isinstance(value, str) and value.strip():
                    # 角色默认音频
                    if audio_mapping is not None and collected_audios is not None:
                        info = self._collect_voice_from_url(value)
                        if info:
                            filename, file_path = info
                            rel_path = f"audios/{filename}"
                            if filename not in collected_audios and zipf:
                                zipf.write(file_path, rel_path)
                                collected_audios.add(filename)
                            result[key] = rel_path
                            audio_mapping[filename] = f"/upload/character/voice/{filename}"
                        else:
                            result[key] = value
                    else:
                        result[key] = value
                else:
                    result[key] = self._rewrite_image_urls(
                        value, image_mapping, collected, zipf,
                        audio_mapping=audio_mapping, collected_audios=collected_audios
                    )
            return result
        elif isinstance(data, list):
            return [self._rewrite_image_urls(
                item, image_mapping, collected, zipf,
                audio_mapping=audio_mapping, collected_audios=collected_audios
            ) for item in data]
        else:
            return data

    def _load_db_location_spatial_map(self, world_id: str) -> Dict[str, Dict[str, Any]]:
        try:
            result = LocationModel.list_by_world(int(world_id), page=1, page_size=1000)
            rows = result.get('data', []) if isinstance(result, dict) else []
            return {row['name']: row for row in rows if row.get('name')}
        except Exception as e:
            logger.warning(f"导出场景 3D 空间读取数据库失败 world_id={world_id}: {e}")
            return {}

    @staticmethod
    def _merge_location_spatial_fields(data: Dict[str, Any], db_row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        merged = dict(data)
        if db_row:
            for field in LOCATION_SPATIAL_FIELDS:
                value = db_row.get(field)
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                merged[field] = value
        return merged

    def _collect_glb_from_url(self, url: Any) -> Optional[Tuple[str, Path, str]]:
        if not url or not isinstance(url, str):
            return None
        try:
            path = urlsplit(url.strip()).path
        except ValueError:
            return None
        if not path.lower().endswith('.glb') or '/upload/' not in path:
            return None
        rel = path.split('/upload/', 1)[1]
        pure = PurePosixPath(rel)
        if pure.is_absolute() or not pure.parts or '..' in pure.parts or '\\' in rel:
            return None
        upload_root = (self.base_dir / UploadPathConstants.UPLOAD_ROOT).resolve()
        source = (upload_root / Path(*pure.parts)).resolve()
        if upload_root not in source.parents or not source.is_file():
            return None
        return source.name, source, f'/upload/{rel}'

    def export_world(self, user_id: str, world_id: str) -> str:
        """
        导出世界完整数据（含图片）为 zip 包

        Args:
            user_id: 用户ID
            world_id: 世界ID

        Returns:
            zip 文件的临时路径
        """
        base_path = self._get_user_world_path(user_id, world_id)
        if not base_path.exists():
            raise FileNotFoundError(f"世界目录不存在: {base_path}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        # 优先使用世界名称作为导出文件名，便于用户识别
        world_data = self.get_world_json(user_id, world_id)
        world_name = (world_data.get('name') or '').strip() if world_data else ''
        if world_name:
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', world_name)
            safe_name = re.sub(r'\s+', '_', safe_name).strip('._')
            if len(safe_name) > 50:
                safe_name = safe_name[:50]
            zip_name = f"{safe_name}_{timestamp}.zip" if safe_name else f"world_export_{world_id}_{timestamp}.zip"
        else:
            zip_name = f"world_export_{world_id}_{timestamp}.zip"
        zip_path = Path(tempfile.gettempdir()) / zip_name

        collected_images: Set[str] = set()
        image_mapping: Dict[str, str] = {}  # filename → original_url_path
        collected_audios: Set[str] = set()
        audio_mapping: Dict[str, str] = {}  # filename → original_url_path
        collected_glbs: Set[str] = set()
        glb_mapping: Dict[str, str] = {}  # filename → original_url_path
        spatial_map = self._load_db_location_spatial_map(world_id)

        export_subdirs = ['characters', 'locations', 'props', 'scripts', 'worlds']

        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            # 1. 打包各子目录的 JSON 文件（重写图片/音频 URL，清除数据库 ID）
            for subdir in export_subdirs:
                subdir_path = base_path / subdir
                if not subdir_path.exists():
                    continue
                for json_file in sorted(subdir_path.glob('*.json')):
                    try:
                        json_content = json_file.read_text(encoding='utf-8')
                        data = json.loads(json_content)
                        # 重写 URL 并收集图片和音频
                        data = self._rewrite_image_urls(
                            data, image_mapping, collected_images, zipf,
                            audio_mapping=audio_mapping, collected_audios=collected_audios
                        )
                        # 清除数据库 ID 字段
                        data = self._strip_db_ids(data)
                        if subdir == 'locations' and isinstance(data, dict):
                            data = self._merge_location_spatial_fields(
                                data, spatial_map.get(data.get('name')),
                            )
                            glb_info = self._collect_glb_from_url(data.get('glb_url'))
                            if glb_info:
                                glb_filename, glb_file_path, glb_url_path = glb_info
                                if glb_filename not in collected_glbs:
                                    zipf.write(glb_file_path, f"{LOCATION_GLB_ZIP_DIR}/{glb_filename}")
                                    collected_glbs.add(glb_filename)
                                glb_mapping[glb_filename] = glb_url_path
                                data['glb_url'] = f"{LOCATION_GLB_ZIP_DIR}/{glb_filename}"
                        zipf.writestr(
                            f"{subdir}/{json_file.name}",
                            json.dumps(data, ensure_ascii=False, indent=2)
                        )
                    except Exception as e:
                        logger.warning(f"导出文件失败 {json_file}: {e}")

            # 2. 打包 script_problem.json
            problem_file = base_path / "script_problem.json"
            if problem_file.exists():
                zipf.write(problem_file, "script_problem.json")

            # 3. 写入 image_mapping.json（导入时用于还原 URL）
            if image_mapping:
                zipf.writestr(
                    "image_mapping.json",
                    json.dumps(image_mapping, ensure_ascii=False, indent=2)
                )

            # 3.5 写入 audio_mapping.json（导入时用于还原音频 URL）
            if audio_mapping:
                zipf.writestr(
                    "audio_mapping.json",
                    json.dumps(audio_mapping, ensure_ascii=False, indent=2)
                )

            # 3.6 写入 glb_mapping.json（导入时用于还原场景 3D 环境 GLB URL）
            if glb_mapping:
                zipf.writestr(
                    "glb_mapping.json",
                    json.dumps(glb_mapping, ensure_ascii=False, indent=2)
                )

            # 4. 写入 metadata.json
            metadata = {
                "export_version": "1.0",
                "export_time": datetime.now().isoformat(),
                "world_id": str(world_id),
                "user_id": str(user_id),
                "image_count": len(collected_images),
                "audio_count": len(collected_audios),
                "glb_count": len(collected_glbs),
                "subdirs": export_subdirs
            }
            zipf.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2))

        logger.info(f"世界导出完成: {zip_path} (图片 {len(collected_images)} 张, 音频 {len(collected_audios)} 个)")
        return str(zip_path)

    def export_world_docx(self, user_id: str, world_id: str) -> str:
        """
        将世界完整数据（大纲/剧本/角色/场景/道具 + 图片）生成为 Word 文档

        与 export_world 共用同一套磁盘 JSON 数据源；图片通过
        _collect_image_from_url 解析到本地路径后直接嵌入 docx。

        Args:
            user_id: 用户ID
            world_id: 世界ID

        Returns:
            docx 文件的临时路径
        """
        base_path = self._get_user_world_path(user_id, world_id)
        if not base_path.exists():
            raise FileNotFoundError(f"世界目录不存在: {base_path}")

        # 延迟导入：python-docx 仅导出 Word 时需要，避免影响 file_manager 主链路
        from script_writer_core.world_docx import build_world_docx

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        world_data = self.get_world_json(user_id, world_id)
        world_name = (world_data.get('name') or '').strip() if world_data else ''
        if world_name:
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', world_name)
            safe_name = re.sub(r'\s+', '_', safe_name).strip('._')
            if len(safe_name) > 50:
                safe_name = safe_name[:50]
            doc_name = f"{safe_name}_{timestamp}.docx" if safe_name else f"world_doc_{world_id}_{timestamp}.docx"
        else:
            doc_name = f"world_doc_{world_id}_{timestamp}.docx"
        doc_path = Path(tempfile.gettempdir()) / doc_name

        def _read_subdir(subdir: str) -> List[dict]:
            subdir_path = base_path / subdir
            items: List[dict] = []
            if not subdir_path.exists():
                return items
            for json_file in sorted(subdir_path.glob('*.json')):
                try:
                    items.append(json.loads(json_file.read_text(encoding='utf-8')))
                except Exception as e:
                    logger.warning(f"读取 {json_file} 失败: {e}")
            return items

        characters = _read_subdir('characters')
        locations = _read_subdir('locations')
        props = _read_subdir('props')
        scripts = _read_subdir('scripts')

        # 收集各实体的图片 URL → 本地路径
        images: Dict[str, str] = {}

        def _entity_image_urls(entity: dict) -> List[str]:
            urls: List[str] = []
            ref = entity.get('reference_image')
            if isinstance(ref, str) and ref:
                urls.append(ref)
            rimgs = entity.get('reference_images')
            if isinstance(rimgs, list):
                for ri in rimgs:
                    if isinstance(ri, dict) and isinstance(ri.get('url'), str) and ri['url']:
                        urls.append(ri['url'])
            return urls

        for entity in characters + locations + props:
            for url in _entity_image_urls(entity):
                if url in images:
                    continue
                collected = self._collect_image_from_url(url)
                if collected:
                    images[url] = str(collected[2])

        build_world_docx({
            "world": world_data,
            "characters": characters,
            "locations": locations,
            "props": props,
            "scripts": scripts,
            "images": images,
        }, str(doc_path))

        logger.info(f"世界 Word 文档导出完成: {doc_path} (图片 {len(images)} 张)")
        return str(doc_path)

    def _restore_image_urls(self, data: Any, reverse_mapping: Dict[str, str],
                              uploaded: Dict[str, str], upload_base: Path,
                              audio_mapping: Optional[Dict[str, str]] = None,
                              glb_mapping: Optional[Dict[str, str]] = None) -> Any:
        """
        递归扫描 JSON 数据，将相对路径还原为完整 URL，并复制图片到 upload 目录

        Args:
            data: JSON 数据
            reverse_mapping: 相对路径(filename) → 原始 URL路径 的映射
            uploaded: filename → 新的完整URL路径 的映射（会被修改）
            upload_base: upload 根目录
            audio_mapping: 音频 filename → 原始 URL路径 的映射

        Returns:
            处理后的数据
        """
        if isinstance(data, dict):
            result = {}
            for key, value in data.items():
                if key == 'reference_image' and isinstance(value, str):
                    filename = value.replace('images/', '') if value.startswith('images/') else None
                    if filename and filename in reverse_mapping:
                        # 复制图片到 upload 目录
                        src_path = filename  # zip 内路径
                        url_path = reverse_mapping[filename]
                        result[key] = url_path
                        uploaded[filename] = url_path
                    else:
                        result[key] = value
                elif key == 'reference_images' and isinstance(value, list):
                    new_list = []
                    for item in value:
                        if isinstance(item, dict) and 'url' in item:
                            url_val = item['url']
                            filename = url_val.replace('images/', '') if url_val.startswith('images/') else None
                            if filename and filename in reverse_mapping:
                                url_path = reverse_mapping[filename]
                                new_item = {**item, 'url': url_path}
                                uploaded[filename] = url_path
                            else:
                                new_item = item
                            new_list.append(new_item)
                        else:
                            new_list.append(item)
                    result[key] = new_list
                elif key == 'default_voice' and isinstance(value, str) and audio_mapping:
                    # 还原角色音频 URL
                    audio_filename = value.replace('audios/', '') if value.startswith('audios/') else None
                    if audio_filename and audio_filename in audio_mapping:
                        result[key] = audio_mapping[audio_filename]
                    else:
                        result[key] = value
                elif key == 'glb_url' and isinstance(value, str) and value.startswith(f'{LOCATION_GLB_ZIP_DIR}/') and glb_mapping:
                    glb_filename = value[len(f'{LOCATION_GLB_ZIP_DIR}/'):]
                    if glb_filename in glb_mapping:
                        result[key] = glb_mapping[glb_filename]
                    else:
                        result[key] = value
                else:
                    result[key] = self._restore_image_urls(
                        value, reverse_mapping, uploaded, upload_base,
                        audio_mapping=audio_mapping, glb_mapping=glb_mapping
                    )
            return result
        elif isinstance(data, list):
            return [self._restore_image_urls(
                item, reverse_mapping, uploaded, upload_base,
                audio_mapping=audio_mapping, glb_mapping=glb_mapping
            ) for item in data]
        else:
            return data

    @staticmethod
    def _is_safe_path_component(value: str) -> bool:
        """
        校验路径分量（user_id / world_id 等）是否安全。

        拒绝空值、"."、".."、含目录分隔符（/ 或 \\）、绝对路径及 Windows 盘符前缀，
        防止将分量拼入路径时发生目录位移。
        """
        if not value or value in ('.', '..'):
            return False
        if '/' in value or '\\' in value:
            return False
        if PurePosixPath(value).is_absolute():
            return False
        if re.match(r'^[A-Za-z]:', value):
            return False
        return True

    @staticmethod
    def _safe_zip_entry_file(dest_dir: Path, entry_filename: str) -> Optional[Path]:
        """
        校验 zip entry 文件名并返回目标文件路径（Zip Slip 防护）。

        拒绝空名、目录名（/ 结尾）、反斜杠分隔（zip 规范分隔符为 /）、
        绝对路径、含 ".." 段及 Windows 盘符前缀的文件名；
        解析 realpath 后用 commonpath 做最终边界校验
        （参照 api/storyboard.py _remove_deleted_storyboard_asset_file 的实现）。

        Args:
            dest_dir: 预期落盘目录
            entry_filename: zip entry 中剥离前缀后的文件名

        Returns:
            安全的目标文件路径；非法时返回 None
        """
        if not entry_filename or entry_filename.endswith('/'):
            return None
        if '\\' in entry_filename:
            return None
        p = PurePosixPath(entry_filename)
        if p.is_absolute() or '..' in p.parts:
            return None
        if re.match(r'^[A-Za-z]:', entry_filename):
            return None
        dest_file = dest_dir / entry_filename
        try:
            resolved = Path(os.path.realpath(dest_file))
            allowed_dir = Path(os.path.realpath(dest_dir))
            if os.path.commonpath([str(resolved), str(allowed_dir)]) != str(allowed_dir):
                return None
        except (ValueError, OSError):
            return None
        return dest_file

    def import_world(self, user_id: str, world_id: str, zip_path: str) -> Dict[str, Any]:
        """
        从 zip 包导入世界数据

        Args:
            user_id: 用户ID
            world_id: 世界ID
            zip_path: zip 文件路径

        Returns:
            导入结果统计
        """
        result = {
            "scripts": 0, "characters": 0, "locations": 0, "props": 0,
            "worlds": 0, "images": 0, "audios": 0, "errors": []
        }

        # 0. 安全预检：user_id / world_id 不允许携带路径分量（须在创建目录前拦截）
        if not self._is_safe_path_component(str(user_id)) or not self._is_safe_path_component(str(world_id)):
            result["errors"].append(f"非法的 user_id/world_id: {user_id!r}/{world_id!r}")
            logger.warning(f"世界导入拒绝：非法 user_id/world_id {user_id!r}/{world_id!r}")
            return result

        base_path = self._get_user_world_path(user_id, world_id)
        self._ensure_directories(user_id, world_id)
        for stale_file in ('world_full_v3.json', 'world_full.json'):
            try:
                (base_path / stale_file).unlink(missing_ok=True)
            except OSError as e:
                logger.warning(f"清理旧全量快照标记失败 {stale_file}: {e}")
        for stale_dir in ('snapshot', 'full_assets'):
            shutil.rmtree(base_path / stale_dir, ignore_errors=True)

        upload_base = self.base_dir / UploadPathConstants.UPLOAD_ROOT

        with zipfile.ZipFile(zip_path, 'r') as zipf:
            # 0.5 安全预检：解压总量与单 entry 上限（防 zip 炸弹写满磁盘）
            infolist = zipf.infolist()
            total_uncompressed = sum(zi.file_size for zi in infolist)
            if total_uncompressed > WORLD_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES:
                result["errors"].append(
                    f"zip 解压总量 {total_uncompressed} 字节超过上限 "
                    f"{WORLD_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES} 字节，已拒绝导入"
                )
                logger.warning(f"世界导入拒绝：zip 解压总量超限 {total_uncompressed}")
                return result
            oversized = [zi.filename for zi in infolist
                         if zi.file_size > WORLD_IMPORT_MAX_ENTRY_UNCOMPRESSED_BYTES]
            if oversized:
                result["errors"].append(
                    f"zip 内 {len(oversized)} 个 entry 超过单文件上限 "
                    f"{WORLD_IMPORT_MAX_ENTRY_UNCOMPRESSED_BYTES} 字节: {oversized[:5]}，已拒绝导入"
                )
                logger.warning(f"世界导入拒绝：单 entry 超限 {oversized[:5]}")
                return result

            # 1. 读取 image_mapping.json
            image_mapping = {}
            if "image_mapping.json" in zipf.namelist():
                try:
                    image_mapping = json.loads(zipf.read("image_mapping.json").decode('utf-8'))
                except Exception as e:
                    logger.warning(f"读取 image_mapping.json 失败: {e}")

            # 1.5 读取 audio_mapping.json
            audio_mapping = {}
            if "audio_mapping.json" in zipf.namelist():
                try:
                    audio_mapping = json.loads(zipf.read("audio_mapping.json").decode('utf-8'))
                except Exception as e:
                    logger.warning(f"读取 audio_mapping.json 失败: {e}")

            # 1.6 读取 glb_mapping.json
            glb_mapping = {}
            if "glb_mapping.json" in zipf.namelist():
                try:
                    glb_mapping = json.loads(zipf.read("glb_mapping.json").decode('utf-8'))
                except Exception as e:
                    logger.warning(f"读取 glb_mapping.json 失败: {e}")

            # 2. 复制图片到 upload 目录
            uploaded_images: Dict[str, str] = {}  # filename → url_path
            for zip_name in zipf.namelist():
                if not zip_name.startswith('images/'):
                    continue
                filename = zip_name[len('images/'):]
                if filename not in image_mapping:
                    continue

                url_path = image_mapping[filename]  # /upload/{type}/pic/{filename}
                # 从 url_path 解析目标目录
                match = self._IMAGE_URL_PATTERN.search(url_path)
                if not match:
                    continue
                image_type = match.group(1)
                dest_dir = upload_base / image_type / "pic"
                # Zip Slip 防护：拒绝越界文件名
                dest_file = self._safe_zip_entry_file(dest_dir, filename)
                if dest_file is None:
                    result["errors"].append(f"图片导入失败 {filename}: 非法文件路径")
                    continue
                dest_dir.mkdir(parents=True, exist_ok=True)

                if not dest_file.exists():
                    try:
                        image_data = zipf.read(zip_name)
                        dest_file.write_bytes(image_data)
                        result["images"] += 1
                    except Exception as e:
                        result["errors"].append(f"图片导入失败 {filename}: {e}")

                uploaded_images[filename] = url_path

            # 2.5 复制音频到 upload 目录
            for zip_name in zipf.namelist():
                if not zip_name.startswith('audios/'):
                    continue
                audio_filename = zip_name[len('audios/'):]
                if audio_filename not in audio_mapping:
                    continue

                dest_dir = upload_base / UploadPathConstants.CHARACTER_VOICE_DIR
                # Zip Slip 防护：拒绝越界文件名
                dest_file = self._safe_zip_entry_file(dest_dir, audio_filename)
                if dest_file is None:
                    result["errors"].append(f"音频导入失败 {audio_filename}: 非法文件路径")
                    continue
                dest_dir.mkdir(parents=True, exist_ok=True)

                if not dest_file.exists():
                    try:
                        audio_data = zipf.read(zip_name)
                        dest_file.write_bytes(audio_data)
                        result["audios"] += 1
                    except Exception as e:
                        result["errors"].append(f"音频导入失败 {audio_filename}: {e}")

            # 2.6 复制场景 3D 环境 GLB 到 upload 目录（目标路径由 glb_mapping 中的 url_path 决定）
            for zip_name in zipf.namelist():
                if not zip_name.startswith(f'{LOCATION_GLB_ZIP_DIR}/') or zip_name.endswith('/'):
                    continue
                glb_filename = zip_name[len(f'{LOCATION_GLB_ZIP_DIR}/'):]
                if not glb_filename or '/' in glb_filename or '\\' in glb_filename:
                    continue
                url_path = glb_mapping.get(glb_filename)
                if not isinstance(url_path, str) or '/upload/' not in url_path:
                    continue
                rel_target = url_path.split('/upload/', 1)[1]
                pure_target = PurePosixPath(rel_target)
                if pure_target.is_absolute() or not pure_target.parts or '..' in pure_target.parts:
                    result["errors"].append(f"GLB 导入失败 {glb_filename}: 非法目标路径")
                    continue
                dest_dir = upload_base / Path(*pure_target.parts[:-1])
                dest_file = self._safe_zip_entry_file(dest_dir, pure_target.name)
                if dest_file is None:
                    result["errors"].append(f"GLB 导入失败 {glb_filename}: 非法文件路径")
                    continue
                dest_dir.mkdir(parents=True, exist_ok=True)
                if not dest_file.exists():
                    try:
                        dest_file.write_bytes(zipf.read(zip_name))
                    except Exception as e:
                        result["errors"].append(f"GLB 导入失败 {glb_filename}: {e}")

            # 3. 导入各子目录的 JSON 文件
            subdir_map = {
                'characters': 'characters',
                'locations': 'locations',
                'props': 'props',
                'scripts': 'scripts',
                'worlds': 'worlds'
            }

            for zip_name in zipf.namelist():
                # 匹配 subdir/filename.json 模式
                parts = zip_name.split('/', 1)
                if len(parts) != 2:
                    continue
                subdir, filename = parts
                if subdir not in subdir_map or not filename.endswith('.json'):
                    continue

                try:
                    content = zipf.read(zip_name).decode('utf-8')
                    data = json.loads(content)

                    # 还原图片、音频和场景 GLB URL
                    data = self._restore_image_urls(
                        data, image_mapping, uploaded_images, upload_base,
                        audio_mapping=audio_mapping, glb_mapping=glb_mapping
                    )

                    # 写入文件
                    dest_dir = base_path / subdir
                    # 对于 worlds 子目录，重写文件名为目标世界 ID
                    actual_filename = filename
                    if subdir == 'worlds':
                        actual_filename = f"world_{world_id}.json"
                    # Zip Slip 防护：basename 强制截断目录部分，再校验越界
                    actual_filename = os.path.basename(actual_filename.replace('\\', '/'))
                    dest_file = self._safe_zip_entry_file(dest_dir, actual_filename)
                    if dest_file is None:
                        result["errors"].append(f"导入失败 {zip_name}: 非法文件路径")
                        continue
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest_file.write_text(
                        json.dumps(data, ensure_ascii=False, indent=2),
                        encoding='utf-8'
                    )
                    result[subdir_map[subdir]] += 1
                except Exception as e:
                    result["errors"].append(f"导入失败 {zip_name}: {e}")

            # 4. 导入 script_problem.json
            if "script_problem.json" in zipf.namelist():
                try:
                    content = zipf.read("script_problem.json").decode('utf-8')
                    (base_path / "script_problem.json").write_text(content, encoding='utf-8')
                except Exception as e:
                    result["errors"].append(f"导入 script_problem.json 失败: {e}")
        logger.info(f"世界导入完成: {result}")
        return result

    def get_stats(self, user_id: str = "0", world_id: str = "0") -> Dict:
        """
        获取统计信息
        
        Args:
            user_id: 用户ID，默认为 "0"
            world_id: 世界ID，默认为 "0"
        
        Returns:
            包含统计数据的字典
        """
        characters = self.list_characters(user_id, world_id)
        scripts = self.list_scripts(user_id, world_id)
        locations = self.list_locations(user_id, world_id)
        props = self.list_props(user_id, world_id)
        
        return {
            'characters_count': len(characters),
            'scripts_count': len(scripts),
            'locations_count': len(locations),
            'props_count': len(props),
            'characters_dir': str(self.characters_dir),
            'locations_dir': str(self.locations_dir),
            'props_dir': str(self.props_dir),
            'characters': [c['name'] for c in characters],
            'scripts': [s['name'] for s in scripts],
            'locations': [l['name'] for l in locations],
            'props': [p['name'] for p in props]
        }


# 测试代码
if __name__ == "__main__":
    fm = FileManager()
    
    print("\n=== 统计信息 ===")
    stats = fm.get_stats()
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    
    print("\n=== 角色卡列表 ===")
    characters = fm.list_characters()
    for char in characters:
        print(f"- {char['name']}: {char['size']} 字符")
    
    print("\n=== 剧本列表 ===")
    scripts = fm.list_scripts()
    for script in scripts:
        print(f"- {script['name']}: {script['size']} 字符")
