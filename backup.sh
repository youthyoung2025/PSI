#!/bin/sh
# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
# PSI 2.7.1-local 生成 PostgreSQL 自定义归档，保留所有历史备份。
set -eu
cd "$(dirname "$0")"
umask 077
mkdir -p backups
temp=$(mktemp backups/.jxc.XXXXXXXX)
trap 'rm -f "$temp"' EXIT
trap 'exit 1' HUP INT TERM
docker compose exec -T db pg_dump -U postgres -d jxc -Fc > "$temp"
test -s "$temp"
docker compose exec -T db pg_restore --list < "$temp" >/dev/null
dest="backups/jxc_$(date +%Y%m%d_%H%M%S)_${temp##*.}.dump"
mv "$temp" "$dest"
printf '备份已生成，归档目录可读。请异机保存并在独立库验证恢复。\n%s\n' "$dest"
