#!/bin/bash

# 路径中的 EXAMPLE_GROUP 为占位符，请使用目标精华区 URL 的实际 path 参数。
# 手动运行：
#   ~/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA
#   ~/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA update fast
#   ~/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA update full
#
# crontab 示例（每天 04:00 快速更新，覆盖原日志，并合并 stderr）：
#   0 4 * * * /path/to/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA update > /path/to/bbs_scraper/output/sync_collection_MANYATTA.log 2>&1
#
# 首次完整抓取建议在终端手动运行：
#   ~/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA overwrite
#
# 如果项目不在 ~/bbs_scraper，请同时修改下面的 LOCAL_PATH 和调用路径。

LOCAL_PATH="$HOME/bbs_scraper"
COLLECTION_PATH="$1"
MODE="${2:-update}"
SCAN_MODE="${3:-fast}"

if [ -z "$COLLECTION_PATH" ]; then
    echo "Usage: $0 COLLECTION_PATH [overwrite|update] [fast|full]" >&2
    exit 2
fi

if [ "$MODE" != "overwrite" ] && [ "$MODE" != "update" ]; then
    echo "Invalid mode: $MODE (expected overwrite or update)" >&2
    exit 2
fi

if [ "$SCAN_MODE" != "fast" ] && [ "$SCAN_MODE" != "full" ]; then
    echo "Invalid scan mode: $SCAN_MODE (expected fast or full)" >&2
    exit 2
fi

cd "$LOCAL_PATH" || exit 1
date

CRAWL_OPTIONS=()
if [ "$MODE" = "update" ] && [ "$SCAN_MODE" = "fast" ]; then
    CRAWL_OPTIONS+=(--fast)
fi

./venv/bin/python3 -m scraper.collection crawl \
    --path "$COLLECTION_PATH" --mode "$MODE" "${CRAWL_OPTIONS[@]}" || exit 1

# 附件缺失不应阻止已经抓到的正文生成 HTML。保留失败状态，渲染完成后
# 再以非零状态退出，让 cron 日志/监控仍能发现附件问题。
ATTACHMENT_STATUS=0
./venv/bin/python3 -m scraper.collection attachments \
    --path "$COLLECTION_PATH" --mode "$MODE" || ATTACHMENT_STATUS=$?

./venv/bin/python3 -m scraper.collection render \
    --path "$COLLECTION_PATH" || exit 1

date
exit "$ATTACHMENT_STATUS"
