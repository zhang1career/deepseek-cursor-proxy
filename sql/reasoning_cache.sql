CREATE DATABASE IF NOT EXISTS `ds-proxy`
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE `ds-proxy`;

CREATE TABLE IF NOT EXISTS `reasoning_cache` (
  `cache_key`    VARCHAR(768)  NOT NULL COMMENT 'lookup key: scope/signature/tool_call_id 等',
  `reasoning`    MEDIUMTEXT    NOT NULL COMMENT 'DeepSeek reasoning_content 原文',
  `message_json` MEDIUMTEXT    NOT NULL COMMENT 'assistant message 序列化 JSON',
  `created_at`   DOUBLE        NOT NULL COMMENT 'Unix 时间戳（秒，含小数）',
  PRIMARY KEY (`cache_key`),
  KEY `idx_created_at` (`created_at`)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci
  COMMENT='DeepSeek Cursor Proxy reasoning_content 缓存';
