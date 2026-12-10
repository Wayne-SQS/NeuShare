-- ============================================================
-- NeuShare V9 · 学习资料清洗（2026-12-08）
-- 幂等：可重复执行。执行前建议备份：
--   mysqldump -u root -p neushare > neushare_before_v9.sql
-- 关联改动：sql/init.sql、entry/src/main/ets/data/resources.json、docs/08
-- 执行后需重建 FAISS 索引：POST /ai/index/rebuild（管理员）
-- ============================================================
USE neushare;

-- ① 换成已实测可访问的真实资料
UPDATE `resource` SET `content_url` = 'test-math-notes.pdf' WHERE `id` = 1;
UPDATE `resource` SET `content_url` = 'test-dsa-notes.txt' WHERE `id` = 2;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1YE411D7nH' WHERE `id` = 4;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1c4411d7jb' WHERE `id` = 5;
UPDATE `resource` SET `content_url` = 'test-sql-exercise.sql' WHERE `id` = 6;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1ys411472E' WHERE `id` = 7;
UPDATE `resource` SET `content_url` = 'test-student-manager.java' WHERE `id` = 8;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1ex411x7Em' WHERE `id` = 9;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1t4411e7LH' WHERE `id` = 11;
UPDATE `resource` SET `content_url` = 'https://cn.vuejs.org/guide/introduction.html' WHERE `id` = 12;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV17F411T7Ao' WHERE `id` = 21;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV14z4y1N7pg' WHERE `id` = 22;
UPDATE `resource` SET `content_url` = 'https://leetcode.cn/' WHERE `id` = 23;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1ps4y1d73V' WHERE `id` = 25;
UPDATE `resource` SET `content_url` = 'https://developer.mozilla.org/zh-CN/docs/Web/HTTP' WHERE `id` = 29;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV12b411K7Zu' WHERE `id` = 30;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1G4411c7N4' WHERE `id` = 32;
UPDATE `resource` SET `content_url` = 'https://www.atlassian.com/agile/scrum' WHERE `id` = 33;
UPDATE `resource` SET `content_url` = 'https://d2l.ai/' WHERE `id` = 35;
UPDATE `resource` SET `content_url` = 'https://developer.mozilla.org/zh-CN/docs/Learn_web_development' WHERE `id` = 36;
UPDATE `resource` SET `content_url` = 'https://www.hello-algo.com/' WHERE `id` = 40;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1d7wAzsE8V' WHERE `id` = 53;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1os411h77o' WHERE `id` = 56;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV17F411T7Ao' WHERE `id` = 60;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1nJ411V7bd' WHERE `id` = 63;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV12b411K7Zu' WHERE `id` = 74;
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1ex411x7Em' WHERE `id` = 80;
UPDATE `resource` SET `content_url` = 'https://cn.vuejs.org/guide/introduction.html' WHERE `id` = 83;
UPDATE `resource` SET `content_url` = 'https://developer.mozilla.org/zh-CN/docs/Learn_web_development' WHERE `id` = 84;
UPDATE `resource` SET `content_url` = 'https://github.com/github/github-mcp-server' WHERE `id` = 96;
UPDATE `resource` SET `content_url` = 'https://github.com/microsoft/playwright-mcp' WHERE `id` = 97;

-- ② 无真实替代：下架（status=2，前端不再展示；数据保留可恢复）
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 3;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 10;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 13;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 14;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 16;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 18;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 20;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 44;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 45;
UPDATE `resource` SET `status` = 2, `content_url` = '' WHERE `id` = 58;

-- ③ 首页推荐卡片：改跳站内资源详情，不再指向 example.com 死链
UPDATE `form_card` SET `content_url` = '/resource/2' WHERE `id` = 1;
UPDATE `form_card` SET `content_url` = '/resource/9' WHERE `id` = 2;
UPDATE `form_card` SET `content_url` = '/resource/8' WHERE `id` = 3;

-- ④ 清洗完成。占位文件已移入 uploads/_quarantine_20261208/，
--    AI 服务需重建索引：POST /ai/index/rebuild
