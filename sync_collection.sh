#!/bin/bash

# 路径中的 EXAMPLE_GROUP 为占位符，请使用目标精华区 URL 的实际 path 参数。
# 手动运行：
#   ~/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA
#   ~/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA update
#
# crontab 示例（每天 04:00 运行，覆盖当天以前的日志，并合并 stderr）：
#   0 4 * * * /path/to/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA update > /path/to/bbs_scraper/output/sync_collection_MANYATTA.log 2>&1
#
# 首次完整抓取建议在终端手动运行：
#   ~/bbs_scraper/sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA overwrite
#
# 如果项目不在 ~/bbs_scraper，请同时修改下面的 LOCAL_PATH 和调用路径。

LOCAL_PATH="$HOME/bbs_scraper"
COLLECTION_PATH="$1"
MODE="${2:-update}"

if [ -z "$COLLECTION_PATH" ]; then
    echo "Usage: $0 COLLECTION_PATH [overwrite|update]" >&2
    exit 2
fi

if [ "$MODE" != "overwrite" ] && [ "$MODE" != "update" ]; then
    echo "Invalid mode: $MODE (expected overwrite or update)" >&2
    exit 2
fi

cd "$LOCAL_PATH" || exit 1
date

./venv/bin/python3 -m scraper.collection crawl \
    --path "$COLLECTION_PATH" --mode "$MODE" || exit 1

./venv/bin/python3 -m scraper.collection attachments \
    --path "$COLLECTION_PATH" --mode "$MODE" || exit 1

./venv/bin/python3 -m scraper.collection render \
    --path "$COLLECTION_PATH" || exit 1

date
