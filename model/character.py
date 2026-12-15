"""
Character Model - Database operations for character table
"""
import json
from typing import Optional, Dict, Any, List
from .database import execute_query, execute_update, execute_insert
from config.constant import CharacterConstants, Edition
import logging

logger = logging.getLogger(__name__)

# 名字匹配键表达式：去掉所有非「字母/数字」字符（间隔号、句点、空格、下划线、零宽
# 字符以及任何没见过的分隔符）后的完整值；空键（纯符号/emoji 名）退回原名。
# ⚠️ 与 alembic/versions/no_178_20261211_add_character_name_key.py 里 name_key
# 生成列的表达式必须同口径：查库时入参也用这个表达式计算，库里不会存在第二套归一化。
_NAME_KEY_SQL = (
    "IF(REGEXP_REPLACE(%s, '[^\\\\p{L}\\\\p{N}]', '') = '', %s, "
    "REGEXP_REPLACE(%s, '[^\\\\p{L}\\\\p{N}]', ''))"
)


class Character:
    """Character model class"""
    
    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.world_id = kwargs.get('world_id')
        self.name = kwargs.get('name')
        # 生成列（改名自动重算），仅供按名查库使用，不进 to_dict/接口响应
        self.name_key = kwargs.get('name_key')
        self.age = kwargs.get('age')
        self.identity = kwargs.get('identity')
        self.appearance = kwargs.get('appearance')
        self.personality = kwargs.get('personality')
        self.behavior = kwargs.get('behavior')
        self.other_info = kwargs.get('other_info')
        self.reference_image = kwargs.get('reference_image')
        self.reference_images = kwargs.get('reference_images')
        self.appearance_anchor = kwargs.get('appearance_anchor')
        self.default_voice = kwargs.get('default_voice')
        self.voice_desc = kwargs.get('voice_desc')
        self.emotion_voices = kwargs.get('emotion_voices')
        self.sora_character = kwargs.get('sora_character')
        self.source = kwargs.get('source')
        self.user_id = kwargs.get('user_id')
        self.create_time = kwargs.get('create_time')
        self.update_time = kwargs.get('update_time')
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        emotion_voices = self.emotion_voices
        if isinstance(emotion_voices, str):
            try:
                emotion_voices = json.loads(emotion_voices)
            except:
                pass

        reference_images = self.reference_images
        if isinstance(reference_images, str):
            try:
                reference_images = json.loads(reference_images)
            except:
                pass

        appearance_anchor = self.appearance_anchor
        if isinstance(appearance_anchor, str):
            try:
                appearance_anchor = json.loads(appearance_anchor)
            except:
                pass

        return {
            'id': self.id,
            'world_id': self.world_id,
            'name': self.name,
            'age': self.age,
            'identity': self.identity,
            'appearance': self.appearance,
            'personality': self.personality,
            'behavior': self.behavior,
            'other_info': self.other_info,
            'reference_image': self.reference_image,
            'reference_images': reference_images,
            'appearance_anchor': appearance_anchor,
            'default_voice': self.default_voice,
            'voice_desc': self.voice_desc,
            'emotion_voices': emotion_voices,
            'sora_character': self.sora_character,
            'source': self.source,
            'user_id': self.user_id,
            'create_time': self.create_time.isoformat() if self.create_time else None,
            'update_time': self.update_time.isoformat() if self.update_time else None
        }


class CharacterModel:
    """Character database operations"""
    
    @staticmethod
    def count_by_world(world_id: int) -> int:
        """
        Count characters under a specific world
        """
        sql = "SELECT COUNT(*) AS total FROM `character` WHERE world_id = %s"
        try:
            result = execute_query(sql, (world_id,), fetch_one=True)
            return result['total'] if result and 'total' in result else 0
        except Exception as e:
            logger.error(f"Failed to count characters for world {world_id}: {e}")
            raise
    
    @staticmethod
    def create(
        world_id: int,
        name: str,
        user_id: int,
        age: Optional[str] = None,
        identity: Optional[str] = None,
        appearance: Optional[str] = None,
        personality: Optional[str] = None,
        behavior: Optional[str] = None,
        other_info: Optional[str] = None,
        reference_image: Optional[str] = None,
        reference_images: Optional[List[Dict]] = None,
        default_voice: Optional[str] = None,
        voice_desc: Optional[str] = None,
        emotion_voices: Optional[Dict] = None,
        sora_character: Optional[str] = None,
        source: Optional[str] = None
    ) -> int:
        """
        Create a new character record

        Args:
            world_id: World ID
            name: Character name (max 255 chars)
            user_id: User ID
            age: Age (max 50 chars, optional)
            identity: Identity (optional)
            appearance: Appearance description (optional)
            personality: Personality traits (optional)
            behavior: Behavior (optional)
            other_info: Other information (optional)
            reference_image: Reference image path (optional)
            reference_images: Multiple reference images list (optional)
            default_voice: Default voice file path (optional)
            voice_desc: 音色描述（声学指纹文本，optional）
            emotion_voices: Emotion voices dict (optional)
            sora_character: Sora character ID (optional)
            source: 角色来源（CharacterConstants.SOURCE_*，缺省 manual）

        Returns:
            Inserted record ID
        """
        # 长度限制验证
        if len(name) > 255:
            logger.warning(f"Character name truncated from {len(name)} to 255 chars: {name[:50]}...")
            name = name[:255]
        if age and len(age) > 50:
            logger.warning(f"Character age truncated from {len(age)} to {len(age)} chars")
            age = age[:50]
        if voice_desc and len(voice_desc) > 1000:
            logger.warning("Character voice_desc truncated from %d to 1000 chars", len(voice_desc))
            voice_desc = voice_desc[:1000]

        sql = """
            INSERT INTO `character`
            (world_id, name, age, identity, appearance, personality, behavior, other_info,
             reference_image, reference_images, default_voice, voice_desc, emotion_voices, sora_character,
             source, user_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        emotion_voices_str = json.dumps(emotion_voices, ensure_ascii=False) if emotion_voices else None
        reference_images_str = json.dumps(reference_images, ensure_ascii=False) if reference_images else None
        params = (world_id, name, age, identity, appearance, personality, behavior, other_info, reference_image,
                 reference_images_str, default_voice, voice_desc, emotion_voices_str, sora_character,
                 source or CharacterConstants.SOURCE_MANUAL, user_id)

        try:
            record_id = execute_insert(sql, params)
            logger.info(f"Created character record with ID: {record_id}")
            return record_id
        except Exception as e:
            logger.error(f"Failed to create character record: {e}")
            raise

    @staticmethod
    def create_or_update(
        world_id: int,
        name: str,
        user_id: int,
        age: Optional[str] = None,
        identity: Optional[str] = None,
        appearance: Optional[str] = None,
        personality: Optional[str] = None,
        behavior: Optional[str] = None,
        other_info: Optional[str] = None,
        reference_image: Optional[str] = None,
        reference_images: Optional[List[Dict]] = None,
        default_voice: Optional[str] = None,
        voice_desc: Optional[str] = None,
        emotion_voices: Optional[Dict] = None,
        sora_character: Optional[str] = None,
        source: Optional[str] = None
    ) -> int:
        """
        Create a new character record or update if exists (based on world_id, name unique constraint)
        Uses INSERT ... ON DUPLICATE KEY UPDATE to handle race conditions

        只差标点/空白的近重复角色（匹配键相同、name 不同）复用既有行并更新资料，
        不改名、不新建——否则会多出一个无参考图的同名空壳，遮住真角色。

        资产字段口径（2026-12-14 reference_images 入库覆盖修复）：
        - reference_image / reference_images / default_voice：草稿没给值（None / ''）
          不覆盖库值，清空必须显式给出（reference_images 传 [] 即清空）；
        - emotion_voices / sora_character：草稿（文件仓）不持有这两个字段，本函数
          永不触碰库值（INSERT 初值为 NULL，更新分支从更新列表移除）；
        - 与 LocationModel.update / CharacterModel.update 的 "传 None = 清空" 契约
          无关——那是显式调用点的语义，本函数的 None 表示"草稿没给值"。

        Returns:
            Record ID (inserted or existing)

        注意：ON DUPLICATE KEY UPDATE 的更新分支必须保留 `id = LAST_INSERT_ID(id)`。
        MySQL 在更新已有行时不刷新 LAST_INSERT_ID()，execute_insert() 取到的
        lastrowid 会是连接上一次的值——本项目用 DBUtils 连接池（连接复用），
        实测恒为 0。调用方把 0 当实体 ID 用会引发连锁故障：2026-12-11 事故中
        角色 entity_id 恒为 0，CDN mapping 按 (entity_type, source_id, label)
        互相「删旧建新」，同一批图片/语音被反复上传七牛云。写法与
        model/chat_messages.py 的幂等插入一致。
        """
        # 长度限制验证
        if len(name) > 255:
            logger.warning(f"Character name truncated from {len(name)} to 255 chars: {name[:50]}...")
            name = name[:255]
        if age and len(age) > 50:
            logger.warning(f"Character age truncated from {len(age)} to 50 chars: {age}")
            age = age[:50]
        if voice_desc and len(voice_desc) > 1000:
            logger.warning("Character voice_desc truncated from %d to 1000 chars", len(voice_desc))
            voice_desc = voice_desc[:1000]

        # 只差标点/空白的近重复角色：复用既有行（不改名，避免破坏分镜里已有的名字
        # 引用），不再插一个同名空壳。完全同名仍走下方 ON DUPLICATE KEY UPDATE 兜并发。
        existing = CharacterModel.get_by_name(world_id, name)
        if existing is not None and existing.name != name:
            logger.warning(
                "角色 '%s' 与世界 %s 既有角色 id=%s name=%r 匹配键相同，复用该行（不改名）",
                name, world_id, existing.id, existing.name,
            )
            update_fields = {
                'age': age,
                'identity': identity,
                'appearance': appearance,
                'personality': personality,
                'behavior': behavior,
                'other_info': other_info,
            }
            # 资产字段与 ON DUPLICATE 分支同口径：草稿没给值就不动库值
            if reference_image:
                update_fields['reference_image'] = reference_image
            if isinstance(reference_images, list):
                update_fields['reference_images'] = reference_images
            if default_voice:
                update_fields['default_voice'] = default_voice
            # sora_character / emotion_voices：草稿不持有，入库不触碰
            if voice_desc is not None:
                update_fields['voice_desc'] = voice_desc
            CharacterModel.update(existing.id, **update_fields)
            return existing.id

        emotion_voices_str = json.dumps(emotion_voices, ensure_ascii=False) if emotion_voices else None
        # [] 必须序列化成 '[]'：资产字段的清空要显式，折叠成 None 会变成"不覆盖"
        reference_images_str = (
            json.dumps(reference_images, ensure_ascii=False)
            if isinstance(reference_images, list) else None
        )
        sql = """
            INSERT INTO `character`
            (world_id, name, age, identity, appearance, personality, behavior, other_info,
             reference_image, reference_images, default_voice, voice_desc, emotion_voices, sora_character,
             source, user_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                id = LAST_INSERT_ID(id),
                age = VALUES(age),
                identity = VALUES(identity),
                appearance = VALUES(appearance),
                personality = VALUES(personality),
                behavior = VALUES(behavior),
                other_info = VALUES(other_info),
                -- 资产字段：草稿没给值（NULL / ''）就保留库值；清空必须显式给出
                reference_image  = IF(NULLIF(VALUES(reference_image), '') IS NULL, reference_image, VALUES(reference_image)),
                reference_images = IF(VALUES(reference_images) IS NULL, reference_images, VALUES(reference_images)),
                default_voice    = IF(NULLIF(VALUES(default_voice), '') IS NULL, default_voice, VALUES(default_voice)),
                voice_desc       = IF(VALUES(voice_desc) IS NULL, voice_desc, VALUES(voice_desc)),
                -- emotion_voices / sora_character：草稿不持有，从更新列表移除（发布永不触碰）
                user_id = VALUES(user_id)
        """
        params = (world_id, name, age, identity, appearance, personality, behavior, other_info, reference_image,
                 reference_images_str, default_voice, voice_desc, emotion_voices_str, sora_character,
                 source or CharacterConstants.SOURCE_MANUAL, user_id)
        
        try:
            record_id = execute_insert(sql, params)
            logger.info(f"Created or updated character record for world_id={world_id}, name={name}")
            return record_id
        except Exception as e:
            logger.error(f"Failed to create or update character record: {e}")
            raise
    
    @staticmethod
    def get_by_id(record_id: int) -> Optional[Character]:
        """
        Get character record by ID
        
        Args:
            record_id: Record ID
        
        Returns:
            Character object or None
        """
        sql = "SELECT * FROM `character` WHERE id = %s"
        
        try:
            result = execute_query(sql, (record_id,), fetch_one=True)
            if result:
                return Character(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get character record by ID {record_id}: {e}")
            raise
    
    @staticmethod
    def list_by_name_key(world_id: int, name: str) -> List[Character]:
        """按匹配键查世界角色（完整匹配，不做子段/前缀匹配）。

        匹配键 = 去掉空白与标点后的完整值（``name_key`` 生成列，见迁移
        no_178_20261211_add_character_name_key）。「伊诺克.德雷伯」与
        「伊诺克·德雷伯」键相同、命中同一行；「张三」与「张三丰」键不同、互不命中。

        排序即冲突优先级：有参考图 > 手动创建 > id 小。只差标点的重复角色并存时
        调用方取第一条（主行），其余行见返回值。

        Args:
            world_id: World ID
            name: 角色名（任意分隔符写法）

        Returns:
            命中的角色列表（按优先级排序）；无命中返回空列表
        """
        sql = (
            "SELECT * FROM `character` WHERE world_id = %s AND name_key = "
            + _NAME_KEY_SQL +
            " ORDER BY (reference_image IS NOT NULL AND reference_image <> '') DESC, "
            "(reference_images IS NOT NULL AND reference_images NOT IN ('', '[]', 'null')) DESC, "
            "(source = %s) DESC, id ASC"
        )
        try:
            rows = execute_query(
                sql,
                (world_id, name, name, name, CharacterConstants.SOURCE_MANUAL),
                fetch_all=True,
            ) or []
            return [Character(**row) for row in rows]
        except Exception as e:
            logger.error(f"Failed to list characters by name key '{name}' for world {world_id}: {e}")
            raise

    @staticmethod
    def get_by_name(world_id: int, name: str) -> Optional[Character]:
        """按名查世界角色：完整匹配（``name_key``），不返回只匹配子段的结果。

        历史实现是 ``name = %s`` 精确匹配，只差一个分隔符的同名角色互相查不到
        （「伊诺克.德雷伯」U+002E vs 「伊诺克·德雷伯」U+00B7），导致生图参考图
        静默丢失，并被自动入库成无参考图的空壳角色。现改为按匹配键完整匹配；
        一键多行（重复角色）时按固定优先级取主行并记 warning。

        Args:
            world_id: World ID
            name: Character name

        Returns:
            Character object or None
        """
        matches = CharacterModel.list_by_name_key(world_id, name)
        if not matches:
            return None
        if len(matches) > 1:
            logger.warning(
                "角色名 '%s' 在世界 %s 命中 %d 个只差标点/空白的重复角色 %s，取主行 id=%s",
                name, world_id, len(matches),
                [(c.id, c.name) for c in matches], matches[0].id,
            )
        return matches[0]

    @staticmethod
    def list_names_by_world(world_id: int) -> List[str]:
        """世界角色全名列表。只取 name，供提示词括号归一化，不拉整行。"""
        sql = (
            "SELECT name FROM `character` "
            "WHERE world_id = %s AND name IS NOT NULL AND name <> ''"
        )
        try:
            rows = execute_query(sql, (world_id,), fetch_all=True) or []
        except Exception as e:
            logger.error(f"Failed to list character names for world {world_id}: {e}")
            raise
        names: List[str] = []
        for row in rows:
            name = str((row or {}).get("name") or "").strip()
            if name and name not in names:
                names.append(name)
        return names

    @staticmethod
    def list_by_world(
        world_id: int,
        page: int = 1,
        page_size: int = 10,
        order_by: str = 'create_time',
        order_direction: str = 'DESC',
        keyword: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get character records list by world ID with pagination
        
        Args:
            world_id: World ID
            page: Page number (starting from 1)
            page_size: Number of records per page (default: 10)
            order_by: Order by field (create_time, update_time, id, name)
            order_direction: Order direction (ASC, DESC)
            keyword: Search keyword for name
        
        Returns:
            Dictionary with 'total', 'page', 'page_size', 'data' keys
        """
        valid_order_fields = ['id', 'create_time', 'update_time', 'name']
        valid_directions = ['ASC', 'DESC']
        
        if order_by not in valid_order_fields:
            order_by = 'create_time'
        if order_direction.upper() not in valid_directions:
            order_direction = 'DESC'
        
        where_conditions = ["world_id = %s"]
        params = [world_id]
        
        if keyword:
            where_conditions.append("name LIKE %s")
            params.append(f"%{keyword}%")
        
        where_clause = " AND ".join(where_conditions)
        
        count_sql = f"SELECT COUNT(*) as total FROM `character` WHERE {where_clause}"
        count_result = execute_query(count_sql, tuple(params), fetch_one=True)
        total = count_result['total'] if count_result else 0
        
        offset = (page - 1) * page_size
        data_sql = f"""
            SELECT * FROM `character` 
            WHERE {where_clause}
            ORDER BY {order_by} {order_direction}
            LIMIT %s OFFSET %s
        """
        
        params.extend([page_size, offset])
        
        try:
            results = execute_query(data_sql, tuple(params), fetch_all=True)
            characters = [Character(**row).to_dict() for row in results] if results else []
            
            return {
                'total': total,
                'page': page,
                'page_size': page_size,
                'data': characters
            }
        except Exception as e:
            logger.error(f"Failed to list characters for world {world_id}: {e}")
            raise
    
    @staticmethod
    def list_by_user(
        user_id: int,
        page: int = 1,
        page_size: int = 10,
        order_by: str = 'create_time',
        order_direction: str = 'DESC',
        keyword: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get character records list by user ID with pagination
        
        Args:
            user_id: User ID
            page: Page number (starting from 1)
            page_size: Number of records per page (default: 10)
            order_by: Order by field (create_time, update_time, id, name)
            order_direction: Order direction (ASC, DESC)
            keyword: Search keyword for name
        
        Returns:
            Dictionary with 'total', 'page', 'page_size', 'data' keys
        """
        valid_order_fields = ['id', 'create_time', 'update_time', 'name']
        valid_directions = ['ASC', 'DESC']
        
        if order_by not in valid_order_fields:
            order_by = 'create_time'
        if order_direction.upper() not in valid_directions:
            order_direction = 'DESC'
        
        where_conditions = []
        params = []
        
        # 独立空间模式才按 user_id 过滤
        if Edition.is_space_isolated():
            where_conditions.append("user_id = %s")
            params.append(user_id)
        
        if keyword:
            where_conditions.append("name LIKE %s")
            params.append(f"%{keyword}%")
        
        where_clause = " AND ".join(where_conditions) if where_conditions else "1=1"
        
        count_sql = f"SELECT COUNT(*) as total FROM `character` WHERE {where_clause}"
        count_result = execute_query(count_sql, tuple(params), fetch_one=True)
        total = count_result['total'] if count_result else 0
        
        offset = (page - 1) * page_size
        data_sql = f"""
            SELECT * FROM `character` 
            WHERE {where_clause}
            ORDER BY {order_by} {order_direction}
            LIMIT %s OFFSET %s
        """
        
        params.extend([page_size, offset])
        
        try:
            results = execute_query(data_sql, tuple(params), fetch_all=True)
            characters = [Character(**row).to_dict() for row in results] if results else []
            
            return {
                'total': total,
                'page': page,
                'page_size': page_size,
                'data': characters
            }
        except Exception as e:
            logger.error(f"Failed to list characters for user {user_id}: {e}")
            raise
    
    @staticmethod
    def update(
        record_id: int,
        **kwargs
    ) -> int:
        """
        Update character record
        
        Args:
            record_id: Record ID
            **kwargs: Fields to update
        
        Returns:
            Number of affected rows
        """
        allowed_fields = ['world_id', 'name', 'age', 'identity',
                         'appearance', 'personality', 'behavior', 'other_info',
                         'reference_image', 'reference_images', 'default_voice', 'voice_desc', 'emotion_voices', 'sora_character',
                         'source']
        
        update_fields = []
        params = []
        
        for field, value in kwargs.items():
            if field in allowed_fields:
                if field == 'emotion_voices' and isinstance(value, dict):
                    value = json.dumps(value)
                elif field == 'reference_images' and isinstance(value, list):
                    value = json.dumps(value, ensure_ascii=False)
                update_fields.append(f"{field} = %s")
                params.append(value)
        
        if not update_fields:
            logger.warning("No valid fields to update")
            return 0
        
        params.append(record_id)
        sql = f"UPDATE `character` SET {', '.join(update_fields)} WHERE id = %s"
        
        try:
            affected_rows = execute_update(sql, tuple(params))
            logger.info(f"Updated character record {record_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to update character record {record_id}: {e}")
            raise
    
    @staticmethod
    def update_appearance_anchor(record_id: int, anchor: Optional[Dict[str, Any]]) -> int:
        """写入/清空角色生图外观锚点（JSON）。

        锚点只由 services/character_appearance_anchor_service 维护，故不放进
        update() 的 allowed_fields，避免被角色编辑接口误改。
        anchor 为 None 时清空（例如参考图被删、提取失败需要重算）。
        """
        payload = json.dumps(anchor, ensure_ascii=False) if anchor else None
        sql = "UPDATE `character` SET `appearance_anchor` = %s WHERE id = %s"
        try:
            return execute_update(sql, (payload, record_id))
        except Exception as e:
            logger.error(f"Failed to update appearance_anchor for character {record_id}: {e}")
            raise

    @staticmethod
    def list_appearance_anchors_by_world(world_id: int) -> Dict[str, Dict[str, Any]]:
        """世界下全部角色的外观锚点，name → 解析后的 JSON（无锚点的角色不出现在结果里）。

        供生成分镜图时按角色名取锚点；只取 name + appearance_anchor 两列，
        不拉整行，避免把角色设定带进提示词拼装路径。
        """
        sql = (
            "SELECT name, appearance_anchor FROM `character` "
            "WHERE world_id = %s AND appearance_anchor IS NOT NULL"
        )
        try:
            rows = execute_query(sql, (world_id,), fetch_all=True) or []
        except Exception as e:
            logger.error(f"Failed to list appearance anchors for world {world_id}: {e}")
            return {}
        anchors: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            name = str((row or {}).get('name') or '').strip()
            raw = (row or {}).get('appearance_anchor')
            if not name or not raw:
                continue
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except Exception:
                    continue
            if isinstance(raw, dict) and str(raw.get('features') or '').strip():
                anchors[name] = raw
        return anchors

    @staticmethod
    def delete(record_id: int) -> int:
        """
        Delete character record by ID
        
        Args:
            record_id: Record ID
        
        Returns:
            Number of affected rows
        """
        sql = "DELETE FROM `character` WHERE id = %s"
        
        try:
            affected_rows = execute_update(sql, (record_id,))
            logger.info(f"Deleted character record {record_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to delete character record {record_id}: {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `character` (
  `id` int unsigned NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `world_id` int unsigned NOT NULL COMMENT '所属世界ID',
  `name` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '' COMMENT '角色姓名',
  `name_key` varchar(255) COLLATE utf8mb4_unicode_ci GENERATED ALWAYS AS (IF(REGEXP_REPLACE(`name`, '[^\\\\p{L}\\\\p{N}]', '') = '', `name`, REGEXP_REPLACE(`name`, '[^\\\\p{L}\\\\p{N}]', ''))) STORED COMMENT '角色名匹配键：去掉空白与标点后的完整值（生成列，改名自动重算）；按名查库用完整匹配',
  `age` varchar(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '年龄',
  `identity` text CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT '身份/职业',
  `appearance` text CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT '外貌描述',
  `personality` text CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT '性格特征',
  `behavior` text CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT '行为习惯',
  `other_info` text CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT '其他信息',
  `reference_image` varchar(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '参考图片地址',
  `default_voice` varchar(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '默认声音文件路径',
  `voice_desc` varchar(1000) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '音色描述（声学指纹文本，AI 按角色人设生成、用户可改，仅 MiniMax H3 提示词使用）',
  `emotion_voices` json DEFAULT NULL COMMENT '感情色彩声音(JSON格式)',
  `sora_character` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT 'Sora角色卡任务ID',
  `source` varchar(32) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'manual' COMMENT '角色来源: manual=手动创建, script_split=剧本拆分自动入库',
  `user_id` int unsigned NOT NULL COMMENT '创建者用户ID',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `reference_images` text COLLATE utf8mb4_unicode_ci COMMENT 'Multiple reference images JSON array',
  `appearance_anchor` text COLLATE utf8mb4_unicode_ci COMMENT '生图外观锚点(JSON)：features/source_url/model/extracted_at；由 VL 读角色参考图自动提取，生图提示词按本镜图号拼装',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_world_name` (`world_id`,`name`),
  KEY `idx_world_name_key` (`world_id`,`name_key`),
  KEY `idx_world_id` (`world_id`),
  KEY `idx_user_id` (`user_id`),
  KEY `idx_name` (`name`),
  KEY `idx_create_time` (`create_time`),
  CONSTRAINT `fk_character_world` FOREIGN KEY (`world_id`) REFERENCES `world` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='角色表';
"""
