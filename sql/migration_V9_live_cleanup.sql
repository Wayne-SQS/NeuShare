-- NeuShare V9-live · 在线库按实测脏值清洗（2026-12-08）
-- 幂等：WHERE 带原脏值条件，已修好的记录不会被覆盖；可重复执行。
-- 备份：NeuShare数据库清洗备份.csv
USE neushare;

UPDATE `resource` SET `content_url` = 'test-math-notes.pdf' WHERE `id` = 1 AND `content_url` = 'gaoshu-shang-notes.md';
UPDATE `resource` SET `content_url` = 'test-dsa-notes.txt' WHERE `id` = 2 AND `content_url` = 'shujujiegou-kejian.md';
UPDATE `resource` SET `status` = 2, `content_url` = NULL WHERE `id` = 3 AND `content_url` = 'java-lab-report.md';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1YE411D7nH' WHERE `id` = 4 AND `content_url` = 'os-process-scheduling.md';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1c4411d7jb' WHERE `id` = 5 AND `content_url` = 'cn-final-notes.md';
UPDATE `resource` SET `content_url` = 'test-sql-exercise.sql' WHERE `id` = 6 AND `content_url` = 'db-sql-exercises.sql';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1ys411472E' WHERE `id` = 7 AND `content_url` = 'xianxingdaishu-notes.md';
UPDATE `resource` SET `content_url` = 'test-student-manager.java' WHERE `id` = 8 AND `content_url` = 'c-student-manager.c';
UPDATE `resource` SET `status` = 2, `content_url` = NULL WHERE `id` = 10 AND `content_url` = 'ruanjian-requirements.md';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1t4411e7LH' WHERE `id` = 11 AND `content_url` = 'coa-lab-report.md';
UPDATE `resource` SET `status` = 2, `content_url` = NULL WHERE `id` = 13 AND `content_url` = 'gaoshu-xia-notes.md';
UPDATE `resource` SET `status` = 2, `content_url` = NULL WHERE `id` = 16 AND `content_url` = 'gaoshu-formulas.md';
UPDATE `resource` SET `status` = 2, `content_url` = NULL WHERE `id` = 18 AND `content_url` = 'xianxingdaishu-kaoyan.md';
UPDATE `resource` SET `status` = 2, `content_url` = NULL WHERE `id` = 20 AND `content_url` = 'c-primer-solutions.md';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV17F411T7Ao' WHERE `id` = 21 AND `content_url` = 'java-core-notes.md';
UPDATE `resource` SET `content_url` = 'https://developer.mozilla.org/zh-CN/docs/Web/HTTP' WHERE `id` = 29 AND `content_url` = 'http-illustrated.md';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV12b411K7Zu' WHERE `id` = 30 AND `content_url` = 'mysql-crash.md';
UPDATE `resource` SET `content_url` = 'https://www.atlassian.com/agile/scrum' WHERE `id` = 33 AND `content_url` = 'scrum-guide.md';
UPDATE `resource` SET `content_url` = 'https://d2l.ai/' WHERE `id` = 35 AND `content_url` = 'https://www.bilibili.com/video/BV1xBgaeJEwN';
UPDATE `resource` SET `content_url` = 'https://www.hello-algo.com/' WHERE `id` = 40 AND `content_url` = 'clrs-notes.md';
UPDATE `resource` SET `status` = 2, `content_url` = NULL WHERE `id` = 44 AND `content_url` = 'neu-courses-guide.md';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV17F411T7Ao' WHERE `id` = 60 AND `content_url` = 'https://www.bilibili.com/video/BV1Kb411W75J';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1nJ411V7bd' WHERE `id` = 63 AND `content_url` = 'https://www.bilibili.com/video/BV1JW411i731';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV12b411K7Zu' WHERE `id` = 74 AND `content_url` = 'https://www.bilibili.com/video/BV1Vy4y1z7EX';
UPDATE `resource` SET `content_url` = 'https://www.bilibili.com/video/BV1ex411x7Em' WHERE `id` = 80 AND `content_url` = 'https://www.bilibili.com/video/BV1xs411Q799';
UPDATE `resource` SET `content_url` = 'https://cn.vuejs.org/guide/introduction.html' WHERE `id` = 83 AND `content_url` = 'https://www.bilibili.com/video/BV1Zp4y1S7of';
UPDATE `resource` SET `content_url` = 'https://github.com/github/github-mcp-server' WHERE `id` = 96 AND `content_url` = 'https://github.com/github/github-mcp';
UPDATE `resource` SET `content_url` = 'https://github.com/microsoft/playwright-mcp' WHERE `id` = 97 AND `content_url` = 'https://github.com/playwright/mcp';

-- 首页推荐卡片：改跳站内资源详情
UPDATE `form_card` SET `content_url` = '/resource/2' WHERE `id` = 1 AND `content_url` LIKE '%example.com%';
UPDATE `form_card` SET `content_url` = '/resource/9' WHERE `id` = 2 AND `content_url` LIKE '%example.com%';
UPDATE `form_card` SET `content_url` = '/resource/8' WHERE `id` = 3 AND `content_url` LIKE '%example.com%';

-- 执行后重建 AI 索引：POST /ai/index/rebuild
