# BBS 归档分享包

本包包含所选普通版面的主题、主楼、回复、引用及已下载附件，供离线阅读和数据分析。打包日期为 {{EXPORT_DATE}}；源站最后成功抓取日期见下表。

| 版面 ID | 名称 | 已保存主题 | 已保存楼层 | 最后成功抓取日期 |
| --- | --- | --- | --- | --- |
{{BOARD_STATS}}

## 下载和打开

下载整个分享目录并解压，保留目录结构。如果通过 Copyparty 分发，可选择整个分享目录，使用“打包下载”。每个版面以数字 ID 命名，双击其中的 `html/index.html` 即可离线阅读。浏览器需要启用 JavaScript；首次打开大文件时需要等待加载。

以下以 1090 版面为例，实际目录以本包收录的版面 ID 为准：

```text
README.md
1090/
  archive.sqlite3
  html/index.html
  attachments/<主题ID>/<附件文件名>
```

全部目录和文字保存在一个 HTML 文件中，图片和文档由同级附件目录提供。仅离线阅读时需要 `html/` 和 `attachments/`；数据库用于数据分析、服务浏览或重新导出。读取已保存内容无需联网，外部链接仍需网络。

页面上的 `Last updated` 使用最后成功抓取日期，与打包日期分开记录。

## 从 SQLite 读取

数据库格式版本为 1。表 `records` 有 `kind`、`key`、`value` 三列，主键是 `(kind,key)`；`value` 是 JSON 文本，保留抓取字段结构。

| kind | key | value 的内容 |
| --- | --- | --- |
| `meta` | `manifest` | 版面名称、源 URL、最后成功抓取时间和阶段状态 |
| `meta` | `index` | 当前主题目录数组 |
| `threads` | 主题 ID 字符串 | 完整主题对象，`posts` 数组含主楼和回复 |
| `meta` | `thread_failures` / `attachment_failures` | 抓取或附件失败记录（如有） |

可以使用 SQLite 工具打开数据库，也可以用 Python 标准库读取。在分享包根目录运行以下示例，将 `1090` 换为要读取的版面 ID：

```python
import json
import sqlite3
from pathlib import Path

path = Path('1090/archive.sqlite3').resolve()
with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
    for thread_id, value in db.execute(
        "SELECT key, value FROM records WHERE kind='threads' ORDER BY key"
    ):
        thread = json.loads(value)
        for position, post in enumerate(thread.get('posts', [])):
            print(thread_id, position, thread.get('title'),
                  post.get('post_time'), post.get('content', ''))
```

`post['content']` 保留 HTML 正文标签和引用。数组位置 0 是主楼，后续位置为回复。附件列表位于各楼层的 `attachments` 中，本地路径可用版面 ID、主题 ID 和 `filename` 拼接。

## CSV / JSON 版本如何迁移

早期归档使用 CSV 保存主题目录、`jsons/<主题ID>.json` 保存正文、JSON 保存元数据；部分分享包还提供 JSONL 分析导出。当前版本将目录、正文、附件元数据和抓取状态统一存入 SQLite，并用单文件 HTML 提供离线浏览。主题 ID、楼层顺序、作者、时间、引用及附件文件路径保持不变。

如果发布者提供了新版分享包，可以直接下载，无需自行迁移。希望保留本地数据的读者，可安装本项目及依赖，在项目根目录执行：

```bash
python -m scraper.migrate --output-dir /绝对路径/旧分享包
```

`--output-dir` 指向包含各版面目录的父目录。迁移器支持普通爬虫归档的 `manifest.json`、版面 CSV 和 `jsons/`，也支持研究导出包的 `source_manifest.json`、`index.csv` 和 `jsons/`。导入后核对值及数据库完整性，并保留旧文件。

迁移完成后可以直接启动服务：

```bash
python -m scraper.browser --output-dir /绝对路径/旧分享包 --port 8093
```

打开 `http://127.0.0.1:8093/` 选择版面。重新生成离线 HTML 时，可将迁移后的版面目录放入项目 `output/`，以 1090 版面为例：

```bash
python -m scraper.step_4_render --board_id 1090
```

确认数据库、正文、附件和离线 HTML 正确后，可按项目 README 的升级步骤清理旧格式文件。
