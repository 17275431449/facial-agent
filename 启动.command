#!/bin/sh
# 本机快捷启动，使用当前环境中的 Node 解释器。
cd "$(dirname "$0")" || exit 1
exec node scripts/start.mjs
