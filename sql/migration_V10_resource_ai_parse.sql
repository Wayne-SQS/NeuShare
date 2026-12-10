-- NeuShare V10 · 资源「允许 AI 解析」授权字段（2026-12）
--
-- 为什么要有这个字段
--   课件正文可能涉及版权，是否交给 AI 解析（PDF 还会上传到 MinerU 云端）
--   必须由**发布者逐份决定**，平台不能替他决定。
--
-- 语义（二元：进不进知识库，不是「用什么解析」）
--   allow_ai_parse = 1 → 这份资料的正文可以解析并进入 RAG 知识库。
--                        PDF 走 MinerU 云端（还需 MINERU_ALLOW_REMOTE=true）；
--                        其余格式走本地解析。
--   allow_ai_parse = 0 → 正文**整份不进知识库**；智能体对它仍走原来的站内
--                        关键词检索（主后端 /api/resource/search）。
--
-- 默认 0：新上传资料一律不授权，直到发布者自己勾选。
-- 幂等：列已存在时执行 DO 0，可重复跑（本库是 init.sql 直接建的，没有迁移历史）。
-- 生效：增量索引按 manifest 签名比对，改这个字段后要调一次
--       POST /ai/index/refresh —— 授权进、撤回后移出。
USE neushare;

SET @col_exists := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'resource' AND COLUMN_NAME = 'allow_ai_parse'
);

SET @ddl := IF(@col_exists = 0,
  'ALTER TABLE `resource` ADD COLUMN `allow_ai_parse` TINYINT NOT NULL DEFAULT 0 COMMENT ''0-未授权AI解析（正文不入知识库）1-发布者授权'' AFTER `status`',
  'DO 0');

PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- 存量数据的处置：保持默认 0（= 全部不授权）。
-- 理由：这些资料上传于本功能之前，发布者从未做出同意表示，不能默认替他们同意。
-- 若某位发布者确认授权自己的存量资料，管理员按 upload_user_id 批量置 1 即可：
--   UPDATE resource SET allow_ai_parse = 1 WHERE upload_user_id = <id>;
-- 然后 POST /ai/index/refresh。
