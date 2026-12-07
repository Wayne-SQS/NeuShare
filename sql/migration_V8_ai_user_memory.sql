-- ============================================================
-- V8: 跨会话长期记忆（ai_user_memory）
-- 执行：mysql -h 127.0.0.1 -P 3307 -u root -p neushare < migration_V8_ai_user_memory.sql
--
-- 背景：原来 Agent 只靠 checkpointer 记住「当前会话」，换一个会话就忘干净。
-- 本表保存用户的稳定信息（目标/偏好/进度/基本信息），
-- 每轮对话开始时由 AI 服务读出并注入 system prompt，实现跨会话记忆。
--
-- 本脚本只加表，不改任何现有表；可重复执行。
-- ============================================================

USE neushare;

CREATE TABLE IF NOT EXISTS `ai_user_memory` (
  `id`                    BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
  `user_id`               BIGINT       NOT NULL COMMENT '用户 ID',
  `category`              VARCHAR(20)  NOT NULL DEFAULT 'preference'
                          COMMENT 'goal=学习目标 / preference=偏好习惯 / progress=学习进度 / fact=基本信息',
  `content`               VARCHAR(500) NOT NULL COMMENT '记忆内容，陈述句',
  `source_conversation_id` BIGINT      DEFAULT NULL COMMENT '来源会话 ID；手动添加为 NULL',
  `enabled`               TINYINT      NOT NULL DEFAULT 1 COMMENT '1=参与召回 0=停用但保留',
  `created_at`            DATETIME     DEFAULT CURRENT_TIMESTAMP,
  `updated_at`            DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_user_enabled`  (`user_id`, `enabled`),
  KEY `idx_user_category` (`user_id`, `category`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 跨会话长期记忆';
