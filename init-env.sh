#!/bin/sh
# PSI 2.7.1-local 仅用于全新安装。升级时保留原 .env 与数据卷。
set -eu
cd "$(dirname "$0")"
umask 077
if [ -e .env ] || [ -L .env ]; then
    echo "已存在 .env，保留原配置并退出。升级请阅读 DOCKER.md。" >&2
    exit 1
fi
command -v openssl >/dev/null 2>&1 || {
    echo "缺少 openssl，请按 DOCKER.md 手动创建 .env。" >&2
    exit 1
}
pg=$(openssl rand -hex 24)
redis=$(openssl rand -hex 24)
admin=$(openssl rand -hex 24)
[ "${#pg}" = 48 ] && [ "${#redis}" = 48 ] && [ "${#admin}" = 48 ] &&
    [ "$pg" != "$redis" ] && [ "$pg" != "$admin" ] && [ "$redis" != "$admin" ] || exit 1
temp=$(mktemp ./.env.XXXXXXXX)
trap 'rm -f "$temp"' EXIT
trap 'exit 1' HUP INT TERM
{
    printf 'PG_PASSWORD=%s\nREDIS_PASSWORD=%s\nJXC_ADMIN_PASSWORD=%s\n' "$pg" "$redis" "$admin"
    printf 'APP_PORT=8899\nWEB_PORT=8080\nWORKERS=1\n'
} > "$temp"
ln "$temp" .env
echo "已生成 .env。首次使用 admin 登录，初始密码见其中的 JXC_ADMIN_PASSWORD。请妥善保管。"
