#!/bin/bash
cd /opt/jxc
docker exec jxc-db pg_dump -U postgres -d jxc -Fc > /opt/jxc/backups/jxc_$(date +%F).dump 2>/dev/null
find /opt/jxc/backups -name "jxc_*.dump" -mtime +30 -delete
