-- Offline only. Apply once to a freshly upgraded, isolated v27 quantity-only ledger.
-- Flag 2 records the boundary of verified pre-batch movements. No stock is booked.
BEGIN;
DO $verify$
BEGIN
    IF current_database() IN ('jxc', 'postgres', 'template0', 'template1')
       OR (SELECT max(version) FROM schema_migrations) IS DISTINCT FROM 32
       OR NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version=27 AND name='生产领料请求去重及近期单据查询')
       OR EXISTS (SELECT 1 FROM settings WHERE key='cost_method' AND value IS DISTINCT FROM 'moving')
       OR EXISTS (SELECT 1 FROM inv_batches) OR EXISTS (SELECT 1 FROM batch_moves)
       OR EXISTS (SELECT 1 FROM cost_layers) OR EXISTS (SELECT 1 FROM cost_moves)
       OR EXISTS (SELECT 1 FROM inventory_reversals)
       OR EXISTS (SELECT 1 FROM productions WHERE inventory_tracked<>0)
       OR EXISTS (SELECT 1 FROM misc_stock WHERE inventory_tracked<>0)
       OR EXISTS (SELECT 1 FROM stock WHERE cost IS DISTINCT FROM 0 OR price IS DISTINCT FROM 0
                  OR qty IS NULL OR qty<0 OR cost_amount IS NOT NULL)
       OR EXISTS (SELECT 1 FROM stock_moves WHERE price IS DISTINCT FROM 0 OR qty IS NULL OR qty<=0
                  OR COALESCE(billnum,'')='' OR legacy_opening NOT IN (0,1)
                  OR direction IS DISTINCT FROM CASE
                      WHEN btype IN ('期初库存','期初补录','其它入库','生产入库') THEN 1
                      WHEN btype IN ('生产领料','其它出库') THEN -1 END
                  OR direction IS NULL
                  OR (btype='期初库存' AND billnum<>'QC'||pid::text AND left(billnum,4)<>'QC_N')
                  OR (btype='期初补录' AND left(billnum,4)<>'ADJ_')) THEN
        RAISE EXCEPTION 'Not an eligible legacy quantity ledger';
    END IF;
    IF EXISTS (
        SELECT 1 FROM stock s FULL JOIN (
            SELECT pid,wid,sum(direction*qty::numeric) AS qty FROM stock_moves GROUP BY pid,wid
        ) m USING(pid,wid)
        WHERE s.qty IS NULL OR s.qty::numeric<>coalesce(m.qty,0)
    ) THEN RAISE EXCEPTION 'Stock and movement balances differ'; END IF;
    IF EXISTS (
        WITH source AS (
            SELECT num,pid,wid,qty,ptype FROM productions WHERE stock_applied=1 AND audit='已审核'
            UNION ALL
            SELECT h.num,i.pid,h.wid,i.qty,h.btype FROM misc_stock h JOIN misc_stock_items i ON h.num=i.num
            WHERE h.stock_applied=1 AND h.audit='已审核'
        ), movements AS (
            SELECT billnum,pid,wid,qty,btype FROM stock_moves WHERE btype NOT IN ('期初库存','期初补录')
        )
        (SELECT * FROM source EXCEPT ALL SELECT * FROM movements)
        UNION ALL
        (SELECT * FROM movements EXCEPT ALL SELECT * FROM source)
    ) THEN RAISE EXCEPTION 'Document lines and movements differ'; END IF;
    UPDATE stock_moves SET legacy_opening=2 WHERE legacy_opening=0;
END $verify$;
COMMIT;
