"""
ComputingPower Model - Database operations for computing_power table
对应Go的models/computing_power.go
"""
from typing import Optional, Dict, Any, Tuple
from datetime import datetime

import pymysql

from .database import (
    execute_query,
    execute_update,
    execute_insert,
    transaction,
    execute_update_in_transaction,
    execute_query_in_transaction,
    execute_insert_in_transaction,
)
from .computing_power_log import ComputingPowerLogModel
import logging

logger = logging.getLogger(__name__)

# 用户间划转流水的插入语句（与 perseids_server 的算力服务同构；事务内必须用
# execute_insert_in_transaction，不能走 ComputingPowerLogModel.create 的独立连接）
_POWER_LOG_INSERT_SQL = """
    INSERT INTO computing_power_log
    (user_id, behavior, computing_power, `from`, `to`, message, note, transaction_id)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
"""
# 划转幂等重放时的返回文案（与算力服务的 ALREADY_PROCESSED_MESSAGE 同义）
TRANSFER_ALREADY_PROCESSED_MESSAGE = "该转移已处理，请勿重复提交"


def _is_duplicate_transaction_error(exc: BaseException) -> bool:
    """唯一索引冲突且落在 transaction_id 上，视为这笔划转已经入过账。"""
    if not isinstance(exc, pymysql.err.IntegrityError):
        return False
    if not exc.args or exc.args[0] != 1062:
        return False
    return "transaction_id" in str(exc.args[1] if len(exc.args) > 1 else exc)


class ComputingPower:
    """ComputingPower model class"""
    
    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.user_id = kwargs.get('user_id')
        self.computing_power = kwargs.get('computing_power', 0)
        self.expiration_time = kwargs.get('expiration_time')
        self.created_at = kwargs.get('created_at')
        self.updated_at = kwargs.get('updated_at')
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'computing_power': self.computing_power,
            'expiration_time': self.expiration_time.isoformat() if self.expiration_time else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class ComputingPowerModel:
    """ComputingPower database operations"""
    
    @staticmethod
    def get_by_user_id(user_id: int) -> Optional[ComputingPower]:
        """根据用户ID获取算力信息"""
        sql = "SELECT * FROM computing_power WHERE user_id = %s"
        try:
            result = execute_query(sql, (user_id,), fetch_one=True)
            if result:
                return ComputingPower(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get computing power for user {user_id}: {e}")
            raise
    
    @staticmethod
    def create(user_id: int, computing_power: int = 0, expiration_time: Optional[datetime] = None) -> int:
        """创建新的算力记录（如果已存在会抛出异常）"""
        sql = """
            INSERT INTO computing_power (user_id, computing_power, expiration_time)
            VALUES (%s, %s, %s)
        """
        try:
            record_id = execute_insert(sql, (user_id, computing_power, expiration_time))
            logger.info(f"Created computing power record with ID: {record_id}")
            return record_id
        except Exception as e:
            logger.error(f"Failed to create computing power record: {e}")
            raise

    @staticmethod
    def create_or_update(user_id: int, computing_power: int = 0, expiration_time: Optional[datetime] = None) -> int:
        """创建或更新算力记录（使用 INSERT ON DUPLICATE KEY UPDATE 避免重复插入）"""
        sql = """
            INSERT INTO computing_power (user_id, computing_power, expiration_time)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE
                computing_power = VALUES(computing_power),
                expiration_time = VALUES(expiration_time),
                updated_at = NOW()
        """
        try:
            record_id = execute_insert(sql, (user_id, computing_power, expiration_time))
            logger.info(f"Created or updated computing power record for user {user_id}")
            return record_id
        except Exception as e:
            logger.error(f"Failed to create or update computing power record: {e}")
            raise
    
    @staticmethod
    def update(user_id: int, computing_power: int) -> int:
        """更新用户算力"""
        sql = "UPDATE computing_power SET computing_power = %s, updated_at = NOW() WHERE user_id = %s"
        try:
            return execute_update(sql, (computing_power, user_id))
        except Exception as e:
            logger.error(f"Failed to update computing power for user {user_id}: {e}")
            raise
    
    @staticmethod
    def update_with_expiration(user_id: int, computing_power: int, expiration_time: Optional[datetime]) -> int:
        """更新用户算力和过期时间"""
        sql = """
            UPDATE computing_power 
            SET computing_power = %s, expiration_time = %s, updated_at = NOW() 
            WHERE user_id = %s
        """
        try:
            return execute_update(sql, (computing_power, expiration_time, user_id))
        except Exception as e:
            logger.error(f"Failed to update computing power with expiration for user {user_id}: {e}")
            raise
    
    @staticmethod
    def delete(user_id: int) -> int:
        """删除算力记录"""
        sql = "DELETE FROM computing_power WHERE user_id = %s"
        try:
            return execute_update(sql, (user_id,))
        except Exception as e:
            logger.error(f"Failed to delete computing power for user {user_id}: {e}")
            raise
    
    @staticmethod
    def exists(user_id: int) -> bool:
        """检查用户是否已有算力记录"""
        sql = "SELECT COUNT(*) as count FROM computing_power WHERE user_id = %s"
        try:
            result = execute_query(sql, (user_id,), fetch_one=True)
            return result['count'] > 0 if result else False
        except Exception as e:
            logger.error(f"Failed to check computing power exists for user {user_id}: {e}")
            raise
    
    @staticmethod
    def ensure_exists(user_id: int) -> ComputingPower:
        """确保用户有算力记录，没有则创建（使用 create_or_update 避免并发问题）"""
        power = ComputingPowerModel.get_by_user_id(user_id)
        if not power:
            ComputingPowerModel.create_or_update(user_id, 0, None)
            power = ComputingPowerModel.get_by_user_id(user_id)
        return power
    
    # ==================== 管理员方法 ====================
    
    @staticmethod
    def admin_adjust(user_id: int, amount: int, reason: str) -> Tuple[int, int]:
        """
        管理员调整用户算力
        
        Args:
            user_id: 用户ID
            amount: 调整数量（正数增加，负数扣减）
            reason: 调整原因
        
        Returns:
            (原算力值, 新算力值) 元组
        """
        # 确保用户有算力记录
        power = ComputingPowerModel.ensure_exists(user_id)
        old_value = power.computing_power if power else 0
        new_value = max(0, old_value + amount)  # 确保算力不为负数
        
        # 更新算力
        ComputingPowerModel.update(user_id, new_value)
        logger.info(f"Admin adjusted computing power for user {user_id}: {old_value} -> {new_value}, reason: {reason}")
        
        # 记录到 computing_power_log
        try:
            # behavior 字段只能是 'increase' 或 'deduct'
            behavior = 'increase' if amount > 0 else 'deduct'
            ComputingPowerLogModel.create(
                user_id=user_id,
                behavior=behavior,
                computing_power=abs(amount),  # 使用绝对值
                from_value=old_value,
                to_value=new_value,
                message='管理员调整算力',
                note=reason
            )
        except Exception as e:
            logger.error(f"Failed to create computing power log for user {user_id}: {e}")
            # 不影响主流程，继续执行
        
        return (old_value, new_value)

    # ==================== 用户间划转（分组管理员转移算力） ====================

    @staticmethod
    def transfer_between_users(
        from_user_id: int,
        to_user_id: int,
        amount: int,
        transaction_id: str,
        message: Optional[str] = None,
        from_note: Optional[str] = None,
        to_note: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        用户间算力划转：转出方扣减、接收方到账、双方流水在同一事务内完成。

        与 admin_adjust 的区别：行锁 + 幂等，且不做「不足时钳到 0」——余额不足
        直接拒绝。行锁按 user_id 升序获取（固定顺序，避免并发划转互相死锁）。
        幂等以转出方流水号 `<transaction_id>:out` 为准：重复提交返回
        already_processed；并发重复由 computing_power_log.uk_transaction_id 兜底回滚。

        Args:
            from_user_id: 转出方（扣减）
            to_user_id: 接收方（到账）
            amount: 划转数量（正整数）
            transaction_id: 划转单号（不含 :out / :in 后缀）
            message: 双方流水的 message
            from_note / to_note: 转出方 / 接收方流水的 note

        Returns:
            {
                'success': bool, 'message': str, 'already_processed': bool,
                'data': {'amount', 'from_before', 'from_after', 'to_before', 'to_after'}
            }
        """
        if amount <= 0:
            return {"success": False, "message": "算力值必须大于0", "already_processed": False}
        if from_user_id == to_user_id:
            return {"success": False, "message": "转出方与接收方不能相同", "already_processed": False}

        out_txn = f"{transaction_id}:out"
        in_txn = f"{transaction_id}:in"
        already_processed = {
            "success": False,
            "message": TRANSFER_ALREADY_PROCESSED_MESSAGE,
            "already_processed": True,
        }

        try:
            with transaction() as conn:
                # 幂等预检：快照读即可，并发重复由下方唯一索引兜底
                existing = execute_query_in_transaction(
                    conn,
                    "SELECT id FROM computing_power_log WHERE transaction_id = %s LIMIT 1",
                    (out_txn,),
                    fetch_one=True,
                )
                if existing:
                    return already_processed

                # 确保双方都有算力行并持有行锁。接收方可能是首次获得算力（行尚不存在），
                # 用 upsert 而非「先查后插」避免与并发首笔入账撞唯一键。
                for uid in sorted((from_user_id, to_user_id)):
                    execute_update_in_transaction(
                        conn,
                        """
                        INSERT INTO computing_power (user_id, computing_power, expiration_time)
                        VALUES (%s, 0, NULL)
                        ON DUPLICATE KEY UPDATE computing_power = computing_power
                        """,
                        (uid,),
                    )
                # 必须用当前读（FOR UPDATE）：事务的读视图在幂等预检时已建立，
                # 普通快照读会读到其他事务提交之前的旧余额。
                rows = execute_query_in_transaction(
                    conn,
                    "SELECT user_id, computing_power FROM computing_power "
                    "WHERE user_id IN (%s, %s) FOR UPDATE",
                    (from_user_id, to_user_id),
                )
                balance = {int(row["user_id"]): int(row["computing_power"] or 0) for row in rows}
                from_before = balance.get(from_user_id, 0)
                to_before = balance.get(to_user_id, 0)

                if from_before < amount:
                    return {
                        "success": False,
                        "message": "算力不足，无法转移",
                        "already_processed": False,
                        "data": {
                            "amount": amount,
                            "from_before": from_before,
                            "from_after": from_before,
                            "to_before": to_before,
                            "to_after": to_before,
                        },
                    }

                from_after = from_before - amount
                to_after = to_before + amount
                execute_update_in_transaction(
                    conn,
                    "UPDATE computing_power SET computing_power = %s, updated_at = NOW() WHERE user_id = %s",
                    (from_after, from_user_id),
                )
                execute_update_in_transaction(
                    conn,
                    "UPDATE computing_power SET computing_power = %s, updated_at = NOW() WHERE user_id = %s",
                    (to_after, to_user_id),
                )
                execute_insert_in_transaction(
                    conn,
                    _POWER_LOG_INSERT_SQL,
                    (from_user_id, "deduct", amount, from_before, from_after, message, from_note, out_txn),
                )
                execute_insert_in_transaction(
                    conn,
                    _POWER_LOG_INSERT_SQL,
                    (to_user_id, "increase", amount, to_before, to_after, message, to_note, in_txn),
                )
        except pymysql.err.IntegrityError as exc:
            if _is_duplicate_transaction_error(exc):
                return already_processed
            raise

        logger.info(
            "Computing power transferred: %s -> %s, amount=%s, %s -> %s / %s -> %s, txn=%s",
            from_user_id, to_user_id, amount,
            from_before, from_after, to_before, to_after, transaction_id,
        )
        return {
            "success": True,
            "message": "算力转移成功",
            "already_processed": False,
            "data": {
                "amount": amount,
                "from_before": from_before,
                "from_after": from_after,
                "to_before": to_before,
                "to_after": to_after,
            },
        }


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `computing_power` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `computing_power` int NOT NULL DEFAULT '0',
  `expiration_time` datetime DEFAULT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`) USING BTREE,
  UNIQUE KEY `user_id` (`user_id`) USING BTREE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci ROW_FORMAT=DYNAMIC;
"""
