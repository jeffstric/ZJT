"""
ComputingPowerLog Model - Database operations for computing_power_log table
对应Go的models/computing_power_log.go
"""
from typing import Optional, Dict, Any, List
from .database import execute_query, execute_insert
from config.constant import GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN
import logging

logger = logging.getLogger(__name__)


class ComputingPowerLog:
    """ComputingPowerLog model class"""
    
    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.user_id = kwargs.get('user_id')
        self.behavior = kwargs.get('behavior')
        self.message = kwargs.get('message')
        self.note = kwargs.get('note')
        self.computing_power = kwargs.get('computing_power')
        self.from_value = kwargs.get('from')
        self.to_value = kwargs.get('to')
        self.transaction_id = kwargs.get('transaction_id')
        self.created_at = kwargs.get('created_at')
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'behavior': self.behavior,
            'message': self.message,
            'note': self.note,
            'computing_power': self.computing_power,
            'from': self.from_value,
            'to': self.to_value,
            'transaction_id': self.transaction_id,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class ComputingPowerLogModel:
    """ComputingPowerLog database operations"""
    
    @staticmethod
    def create(
        user_id: int,
        behavior: str,
        computing_power: int,
        from_value: int,
        to_value: int,
        message: Optional[str] = None,
        note: Optional[str] = None,
        transaction_id: Optional[str] = None
    ) -> int:
        """创建算力日志记录"""
        sql = """
            INSERT INTO computing_power_log 
            (user_id, behavior, computing_power, `from`, `to`, message, note, transaction_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """
        try:
            log_id = execute_insert(sql, (user_id, behavior, computing_power, from_value, to_value, message, note, transaction_id))
            logger.info(f"Created computing power log with ID: {log_id}")
            return log_id
        except Exception as e:
            logger.error(f"Failed to create computing power log: {e}")
            raise
    
    @staticmethod
    def get_by_user_id(user_id: int, limit: int = 20, offset: int = 0) -> List[ComputingPowerLog]:
        """根据用户ID获取算力日志"""
        sql = """
            SELECT * FROM computing_power_log 
            WHERE user_id = %s 
            ORDER BY created_at DESC 
            LIMIT %s OFFSET %s
        """
        try:
            results = execute_query(sql, (user_id, limit, offset), fetch_all=True)
            return [ComputingPowerLog(**row) for row in results] if results else []
        except Exception as e:
            logger.error(f"Failed to get computing power logs for user {user_id}: {e}")
            raise
    
    @staticmethod
    def get_by_behavior(behavior: str, limit: int = 20, offset: int = 0) -> List[ComputingPowerLog]:
        """根据行为类型获取算力日志"""
        sql = """
            SELECT * FROM computing_power_log 
            WHERE behavior = %s 
            ORDER BY created_at DESC 
            LIMIT %s OFFSET %s
        """
        try:
            results = execute_query(sql, (behavior, limit, offset), fetch_all=True)
            return [ComputingPowerLog(**row) for row in results] if results else []
        except Exception as e:
            logger.error(f"Failed to get computing power logs by behavior {behavior}: {e}")
            raise
    
    @staticmethod
    def get_all(
        user_id: Optional[int] = None,
        behavior: Optional[str] = None,
        limit: int = 20,
        offset: int = 0
    ) -> List[ComputingPowerLog]:
        """获取算力日志（支持可选的userID和behavior筛选）"""
        sql = "SELECT * FROM computing_power_log WHERE 1=1"
        params = []
        
        if user_id is not None:
            sql += " AND user_id = %s"
            params.append(user_id)
        
        if behavior:
            sql += " AND behavior = %s"
            params.append(behavior)
        
        sql += " ORDER BY created_at DESC LIMIT %s OFFSET %s"
        params.extend([limit, offset])
        
        try:
            results = execute_query(sql, tuple(params), fetch_all=True)
            return [ComputingPowerLog(**row) for row in results] if results else []
        except Exception as e:
            logger.error(f"Failed to get computing power logs: {e}")
            raise
    
    @staticmethod
    def get_count(user_id: Optional[int] = None, behavior: Optional[str] = None) -> int:
        """获取算力日志总数"""
        sql = "SELECT COUNT(*) as count FROM computing_power_log WHERE 1=1"
        params = []
        
        if user_id is not None:
            sql += " AND user_id = %s"
            params.append(user_id)
        
        if behavior:
            sql += " AND behavior = %s"
            params.append(behavior)
        
        try:
            result = execute_query(sql, tuple(params), fetch_one=True)
            return result['count'] if result else 0
        except Exception as e:
            logger.error(f"Failed to get computing power logs count: {e}")
            raise
    
    @staticmethod
    def get_invitation_reward_stats(user_id: int) -> Dict[str, int]:
        """获取用户邀请奖励算力统计"""
        sql = """
            SELECT 
                COUNT(*) as count,
                COALESCE(SUM(computing_power), 0) as total_power
            FROM computing_power_log 
            WHERE user_id = %s 
            AND behavior = 'increase' 
            AND note LIKE '%%邀请奖励算力%%'
        """
        try:
            result = execute_query(sql, (user_id,), fetch_one=True)
            return {
                'count': int(result['count']) if result else 0,
                'total_power': int(result['total_power']) if result else 0
            }
        except Exception as e:
            logger.error(f"Failed to get invitation reward stats for user {user_id}: {e}")
            raise
    
    @staticmethod
    def check_transaction_exists(transaction_id: str) -> bool:
        """检查transaction_id是否已存在（幂等性检查）"""
        sql = "SELECT COUNT(*) as count FROM computing_power_log WHERE transaction_id = %s"
        try:
            result = execute_query(sql, (transaction_id,), fetch_one=True)
            return result['count'] > 0 if result else False
        except Exception as e:
            logger.error(f"Failed to check transaction exists: {e}")
            raise

    @staticmethod
    def get_increase_logs_by_transaction_ids(
        user_id: int,
        transaction_ids: List[str],
    ) -> Dict[str, Dict[str, Any]]:
        """按流水号批量查询当前用户的 increase 日志（用于给扣减行配对失败退回）。

        Returns:
            { transaction_id: { 'transaction_id', 'computing_power' } }；空入参返回 {}
        """
        if not user_id or not transaction_ids:
            return {}
        placeholders = ", ".join(["%s"] * len(transaction_ids))
        sql = f"""
            SELECT transaction_id, computing_power
            FROM computing_power_log
            WHERE user_id = %s
              AND behavior = 'increase'
              AND transaction_id IN ({placeholders})
        """
        try:
            results = execute_query(sql, tuple([user_id] + list(transaction_ids)), fetch_all=True)
            mapped = {}
            for row in results or []:
                txn = row.get('transaction_id')
                if not txn:
                    continue
                power = row.get('computing_power')
                mapped[txn] = {
                    'transaction_id': txn,
                    'computing_power': int(power) if power is not None else 0,
                }
            return mapped
        except Exception as e:
            logger.error(f"Failed to batch get increase logs by transaction_ids: {e}")
            raise

    @staticmethod
    def get_deducted_power_by_transaction(user_id: int, transaction_id: str) -> Optional[int]:
        """根据扣费流水ID查询实际扣减的算力（失败退费时原额退还）

        任务创建时 server.py 将扣费流水号写入 ai_tools.transaction_id（与
        computing_power_log.transaction_id 1:1 对应）。退费优先按此流水取
        实际扣减金额，避免供应商切换/价格热更新导致的扣返不一致。
        """
        if not transaction_id:
            return None
        sql = """
            SELECT computing_power FROM computing_power_log
            WHERE transaction_id = %s AND user_id = %s AND behavior = 'deduct'
            ORDER BY id DESC LIMIT 1
        """
        try:
            result = execute_query(sql, (transaction_id, user_id), fetch_one=True)
            if result and result.get('computing_power'):
                return int(result['computing_power'])
            return None
        except Exception as e:
            logger.error(f"Failed to get deducted power for transaction {transaction_id}: {e}")
            raise


    @staticmethod
    def count_monthly_active_users(year: int, month: int) -> int:
        """
        统计月活跃用户数（间隔超过3天且消耗算力的用户）
        活跃用户定义：在指定月份内有至少2条算力消耗记录，且最早和最晚记录间隔>=3天

        分组管理员转移算力的流水不计入（自有算力的组内划转不是使用行为）。
        """
        # 计算月份范围
        if month == 12:
            start_date = f"{year}-12-01"
            end_date = f"{year + 1}-01-01"
        else:
            start_date = f"{year}-{month:02d}-01"
            next_month = month + 1
            end_date = f"{year}-{next_month:02d}-01"

        sql = """
            WITH user_activity_range AS (
                SELECT
                    user_id,
                    MIN(created_at) AS first_log,
                    MAX(created_at) AS last_log,
                    DATEDIFF(MAX(created_at), MIN(created_at)) AS active_days_span
                FROM computing_power_log
                WHERE created_at >= %s
                  AND created_at < %s
                  AND (transaction_id IS NULL OR transaction_id NOT LIKE %s)
                GROUP BY user_id
                HAVING COUNT(*) >= 2
            )
            SELECT COUNT(*) as active_user_count
            FROM user_activity_range
            WHERE active_days_span >= 3
        """
        try:
            result = execute_query(
                sql,
                (start_date, end_date, GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN),
                fetch_one=True,
            )
            return result['active_user_count'] if result else 0
        except Exception as e:
            logger.error(f"Failed to count monthly active users: {e}")
            raise


    @staticmethod
    def get_daily_user_power_stats(
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        按日+用户聚合算力消耗（behavior='deduct'）统计。

        分组管理员转移算力的转出流水虽为 deduct，但不属于消耗，按流水号前缀排除。

        Args:
            start_date: 开始日期（含），格式 YYYY-MM-DD；为空表示不限制
            end_date: 结束日期（含），格式 YYYY-MM-DD；为空表示不限制

        Returns:
            [{stat_date, user_id, nickname, remark, total_power, record_count}]
            按日期升序、当日消耗降序排列
        """
        sql = """
            SELECT
                DATE(c.created_at) AS stat_date,
                c.user_id AS user_id,
                u.nickname AS nickname,
                u.remark AS remark,
                SUM(c.computing_power) AS total_power,
                COUNT(*) AS record_count
            FROM computing_power_log c
            LEFT JOIN users u ON u.id = c.user_id
            WHERE c.behavior = 'deduct'
              AND (c.transaction_id IS NULL OR c.transaction_id NOT LIKE %s)
        """
        params: List[Any] = [GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN]

        if start_date:
            sql += " AND c.created_at >= %s"
            params.append(start_date)
        if end_date:
            # end_date 为当日，右开区间取到次日零点
            sql += " AND c.created_at < DATE_ADD(%s, INTERVAL 1 DAY)"
            params.append(end_date)

        sql += " GROUP BY DATE(c.created_at), c.user_id, u.nickname, u.remark"
        sql += " ORDER BY stat_date ASC, total_power DESC"

        try:
            results = execute_query(sql, tuple(params), fetch_all=True)
            return results or []
        except Exception as e:
            logger.error(f"Failed to get daily user power stats: {e}")
            raise

    @staticmethod
    def get_monthly_group_power_stats(
        start_month: Optional[str] = None,
        end_month: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        按月+用户分组聚合算力消耗（behavior='deduct'）统计

        分组口径为用户的当前分组：未分组用户（users.group_id IS NULL）计入
        group_id=0 的"未分组"桶；历史消耗归属当月所在分组的现状快照，不回溯
        分组变动历史。

        分组管理员转移算力的转出流水虽为 deduct，但不属于消耗，按流水号前缀排除
        （否则分组管理员给成员分配算力会被算成本组/本人消耗）。

        Args:
            start_month: 起始月份（含），格式 YYYY-MM；为空表示不限制
            end_month: 结束月份（含），格式 YYYY-MM；为空表示不限制

        Returns:
            [{stat_month, group_id, group_name, total_power, record_count, user_count}]
            user_count 为该月该组内有消耗记录的去重用户数
        """
        sql = """
            SELECT
                DATE_FORMAT(c.created_at, '%%Y-%%m') AS stat_month,
                IFNULL(u.group_id, 0) AS group_id,
                ug.name AS group_name,
                SUM(c.computing_power) AS total_power,
                COUNT(*) AS record_count,
                COUNT(DISTINCT c.user_id) AS user_count
            FROM computing_power_log c
            LEFT JOIN users u ON u.id = c.user_id
            LEFT JOIN user_group ug ON ug.id = u.group_id
            WHERE c.behavior = 'deduct'
              AND (c.transaction_id IS NULL OR c.transaction_id NOT LIKE %s)
        """
        params: List[Any] = [GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN]

        if start_month:
            # 取起始月份 1 号零点（含）
            sql += " AND c.created_at >= STR_TO_DATE(CONCAT(%s, '-01'), '%%Y-%%m-%%d')"
            params.append(start_month)
        if end_month:
            # 结束月份的次月 1 号零点（不含），右开区间取整月
            sql += " AND c.created_at < DATE_ADD(STR_TO_DATE(CONCAT(%s, '-01'), '%%Y-%%m-%%d'), INTERVAL 1 MONTH)"
            params.append(end_month)

        sql += " GROUP BY stat_month, group_id, ug.name"
        sql += " ORDER BY stat_month ASC, total_power DESC"

        try:
            results = execute_query(sql, tuple(params), fetch_all=True)
            return results or []
        except Exception as e:
            logger.error(f"Failed to get monthly group power stats: {e}")
            raise

    @staticmethod
    def get_monthly_group_user_power_stats(
        month: str,
        group_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        指定月份、指定分组内各用户的算力消耗（behavior='deduct'）明细

        组内零消耗用户也返回（total_power=0）；group_id 为 None 时统计
        未分组用户（users.group_id IS NULL）。分组管理员转移算力的流水不计入
        （排除条件必须写在 ON 子句内，保证零消耗用户仍出现在结果里）。

        Args:
            month: 月份，格式 YYYY-MM
            group_id: 分组 id；None 表示未分组桶

        Returns:
            [{user_id, nickname, remark, total_power, record_count}]
            按当月消耗降序排列
        """
        month_start_sql = "STR_TO_DATE(CONCAT(%s, '-01'), '%%Y-%%m-%%d')"
        sql = f"""
            SELECT
                u.id AS user_id,
                u.nickname AS nickname,
                u.remark AS remark,
                COALESCE(SUM(c.computing_power), 0) AS total_power,
                COUNT(c.id) AS record_count
            FROM users u
            LEFT JOIN computing_power_log c
                ON c.user_id = u.id
                AND c.behavior = 'deduct'
                AND (c.transaction_id IS NULL OR c.transaction_id NOT LIKE %s)
                AND c.created_at >= {month_start_sql}
                AND c.created_at < DATE_ADD({month_start_sql}, INTERVAL 1 MONTH)
            WHERE {'u.group_id IS NULL' if group_id is None else 'u.group_id = %s'}
            GROUP BY u.id, u.nickname, u.remark
            ORDER BY total_power DESC, u.id ASC
        """
        # 占位符按 SQL 文本顺序绑定：排除模式 → 月份起止（各一个）→ 分组 id
        params: List[Any] = [GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN, month, month]
        if group_id is not None:
            params.append(group_id)

        try:
            results = execute_query(sql, tuple(params), fetch_all=True)
            return results or []
        except Exception as e:
            logger.error(f"Failed to get monthly group user power stats (month={month}, group_id={group_id}): {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `computing_power_log` (
  `id` int NOT NULL AUTO_INCREMENT,
  `computing_power` int DEFAULT NULL,
  `behavior` enum('increase','deduct') CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL,
  `message` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci,
  `user_id` int NOT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  `note` varchar(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL,
  `transaction_id` varchar(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL,
  `from` int DEFAULT NULL,
  `to` int DEFAULT NULL,
  PRIMARY KEY (`id`) USING BTREE,
  KEY `idx_user_created` (`user_id`,`created_at`) USING BTREE,
  KEY `idx_behavior_created` (`behavior`,`created_at`) USING BTREE,
  KEY `idx_user_behavior_note` (`user_id`,`behavior`,`note`(100)) USING BTREE,
  UNIQUE KEY `uk_transaction_id` (`transaction_id`) USING BTREE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci ROW_FORMAT=DYNAMIC;
"""

