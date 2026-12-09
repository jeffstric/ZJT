"""
UserTokens Model - Database operations for user_tokens table
对应Go的models/user_tokens.go
"""
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from .database import execute_query, execute_update, execute_insert
from config.constant import USER_TOKEN_EXPIRE_DAYS, USER_TOKEN_RENEW_THRESHOLD_DAYS
import logging

logger = logging.getLogger(__name__)


class UserToken:
    """UserToken model class"""
    
    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.user_id = kwargs.get('user_id')
        self.token = kwargs.get('token')
        self.device_uuid = kwargs.get('device_uuid')
        self.expire_time = kwargs.get('expire_time')
        self.created_at = kwargs.get('created_at')
    
    def is_expired(self) -> bool:
        """检查token是否过期"""
        if self.expire_time:
            return datetime.now() > self.expire_time
        return True
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'token': self.token,
            'device_uuid': self.device_uuid,
            'expire_time': self.expire_time.isoformat() if self.expire_time else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class UserTokensModel:
    """UserTokens database operations"""
    
    @staticmethod
    def create(user_id: int, token: str, expire_time: datetime, device_uuid: Optional[str] = None) -> int:
        """创建用户token"""
        sql = """
            INSERT INTO user_tokens (user_id, token, expire_time, device_uuid)
            VALUES (%s, %s, %s, %s)
        """
        try:
            token_id = execute_insert(sql, (user_id, token, expire_time, device_uuid))
            logger.info(f"Created user token with ID: {token_id}")
            return token_id
        except Exception as e:
            logger.error(f"Failed to create user token: {e}")
            raise
    
    @staticmethod
    def get_by_token(token: str) -> Optional[UserToken]:
        """根据token获取记录"""
        sql = "SELECT * FROM user_tokens WHERE token = %s"
        try:
            result = execute_query(sql, (token,), fetch_one=True)
            if result:
                return UserToken(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get user token: {e}")
            raise
    
    @staticmethod
    def get_valid_token(token: str) -> Optional[UserToken]:
        """获取有效的token（未过期）"""
        sql = "SELECT * FROM user_tokens WHERE token = %s AND expire_time > NOW()"
        try:
            result = execute_query(sql, (token,), fetch_one=True)
            if result:
                return UserToken(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get valid token: {e}")
            raise
    
    @staticmethod
    def get_user_id_by_token(token: str) -> Optional[int]:
        """根据token获取用户ID（验证token有效性）

        滑动续期统一收口在此：本方法是所有 token 校验路径（resolve_authorization_user_id /
        resolve_request_auth_token / AuthService.verify_token）的公共咽喉。此前仅
        verify_token 一条路径续期，cookie 会话（阶段 3c）下的纯浏览/查询请求走其他
        路径时 token 永不续期，7 天后必然过期。剩余有效期低于
        USER_TOKEN_RENEW_THRESHOLD_DAYS 时顺延到完整有效期，续期失败只记日志，
        不影响本次校验结果。
        """
        sql = "SELECT user_id, expire_time FROM user_tokens WHERE token = %s AND expire_time > NOW()"
        try:
            result = execute_query(sql, (token,), fetch_one=True)
            if not result:
                return None
            expire_time = result.get('expire_time')
            threshold = datetime.now() + timedelta(days=USER_TOKEN_RENEW_THRESHOLD_DAYS)
            if expire_time and expire_time < threshold:
                try:
                    UserTokensModel.touch(
                        token, datetime.now() + timedelta(days=USER_TOKEN_EXPIRE_DAYS)
                    )
                except Exception as e:
                    logger.warning(f"token 滑动续期失败（不影响校验结果）: {e}")
            return result['user_id']
        except Exception as e:
            logger.error(f"Failed to get user_id by token: {e}")
            raise

    @staticmethod
    def get_latest_valid_token(user_id: int) -> Optional[str]:
        """取该用户当前最新的一条有效 token（未过期），无则返回 None。

        批次调度器专用：登录会 delete_by_user_id 全量轮换 user_tokens，
        批次 job 快照的 auth_token 可能在批次执行中途失效；调度器以
        job.user_id 为归属，提交前重新解析该用户当前有效 token。
        """
        sql = (
            "SELECT token FROM user_tokens "
            "WHERE user_id = %s AND expire_time > NOW() "
            "ORDER BY id DESC LIMIT 1"
        )
        try:
            result = execute_query(sql, (int(user_id),), fetch_one=True)
            return (result or {}).get('token')
        except Exception as e:
            logger.error(f"Failed to get latest valid token for user {user_id}: {e}")
            return None

    @staticmethod
    def touch(token: str, expire_time: datetime) -> int:
        """滑动续期：顺延指定 token 的过期时间（仅校验通过后的活跃 token 会触发）"""
        sql = "UPDATE user_tokens SET expire_time = %s WHERE token = %s"
        try:
            return execute_update(sql, (expire_time, token))
        except Exception as e:
            logger.error(f"Failed to touch user token: {e}")
            raise
    
    @staticmethod
    def delete_by_token(token: str) -> int:
        """删除token"""
        sql = "DELETE FROM user_tokens WHERE token = %s"
        try:
            return execute_update(sql, (token,))
        except Exception as e:
            logger.error(f"Failed to delete token: {e}")
            raise
    
    @staticmethod
    def delete_by_user_id(user_id: int) -> int:
        """删除用户的所有token"""
        sql = "DELETE FROM user_tokens WHERE user_id = %s"
        try:
            return execute_update(sql, (user_id,))
        except Exception as e:
            logger.error(f"Failed to delete tokens for user {user_id}: {e}")
            raise
    
    @staticmethod
    def delete_expired() -> int:
        """删除所有过期的token"""
        sql = "DELETE FROM user_tokens WHERE expire_time < NOW()"
        try:
            return execute_update(sql)
        except Exception as e:
            logger.error(f"Failed to delete expired tokens: {e}")
            raise
    
    @staticmethod
    def get_token_by_user_id(user_id: int) -> Optional[str]:
        """
        根据用户ID获取有效的token
        对应Go的models.GetTokenByUserID
        """
        sql = "SELECT token FROM user_tokens WHERE user_id = %s AND expire_time > NOW() ORDER BY created_at DESC LIMIT 1"
        try:
            result = execute_query(sql, (user_id,), fetch_one=True)
            return result['token'] if result else None
        except Exception as e:
            logger.error(f"Failed to get token by user_id {user_id}: {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `user_tokens` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `token` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL,
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `expire_time` timestamp NOT NULL,
  `device_uuid` varchar(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL,
  PRIMARY KEY (`id`) USING BTREE,
  UNIQUE KEY `idx_token` (`token`) USING BTREE,
  KEY `idx_user_id` (`user_id`) USING BTREE,
  KEY `idx_expire_time` (`expire_time`) USING BTREE,
  KEY `idx_device_uuid` (`device_uuid`) USING BTREE,
  CONSTRAINT `user_tokens_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""
