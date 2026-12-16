-- 2.7.1-local 启动时已自动执行完整迁移。此脚本仅保留供旧版本参考。
-- 修复代码包 schema 缺失列（幂等，可重复执行）
ALTER TABLE products ADD COLUMN IF NOT EXISTS sortcode TEXT DEFAULT '0';
ALTER TABLE products ADD COLUMN IF NOT EXISTS discont_yn INTEGER DEFAULT 0;
ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS code TEXT DEFAULT '';
ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS person TEXT DEFAULT '';
ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS phone TEXT DEFAULT '';
