# 北大未名 BBS 爬虫

抓取北京大学未名 BBS 的普通版面主题帖和精华区（collection），保存正文、元数据及附件，提供网页浏览和离线阅读。

每个版面或精华区使用一个 `archive.sqlite3` 数据库保存目录、正文、附件元数据及抓取状态，附件文件保存在同级 `attachments/` 中。支持两种浏览方式：

| 方式 | 适用场景 | 读者如何打开 | 更新内容如何生效 |
| --- | --- | --- | --- |
| 服务版 | 日常浏览、服务器提供网站 | 在浏览器中访问服务地址 | 服务按请求读取 SQLite，抓取完成后无需重建 HTML |
| 离线版 | 下载保存、打包分享 | 解压后双击 `html/index.html` | 从 SQLite 重新导出单文件 HTML，再分发更新后的文件 |

两种方式使用相同的页面模板，均支持浏览目录、进入帖子、查看回复和附件。离线版把一个版面或精华区的全部目录和文字合并进一个 HTML，附件仍为独立文件。

## 如何浏览

### 服务版：启动服务后访问网页

在存有数据库和附件的机器上安装本项目及依赖（见下文“安装与配置”），然后在项目根目录运行：

```bash
python -m scraper.browser --output-dir output --port 8093
```

在这台机器的浏览器中打开 <http://127.0.0.1:8093/>，选择版面或精华区即可浏览。服务运行期间保持终端打开，按 `Ctrl+C` 停止服务。此方式从数据库生成所访问的页面，不依赖磁盘上的 `html/index.html`。

`--output-dir` 指向存放各归档目录的父目录，默认为 `output`。例如，数据库位于 `output/1090/archive.sqlite3` 时，对应入口是 `http://127.0.0.1:8093/1090/html/index.html`。

默认只允许本机访问。若要让其他机器访问，可用 `--host 0.0.0.0` 监听网络接口，或通过 Nginx 反向代理；读者只需访问管理员提供的网址。长期运行时，可自行配置 systemd 服务和 Nginx 反向代理。

### 离线版：双击单文件 HTML

如果拿到的是已经生成好的离线包，无需安装 Python 或启动服务：解压后，双击所需版面或精华区下的 `html/index.html`。浏览器需要启用 JavaScript；较大的 HTML 首次打开时需要等待加载。

文件应保持以下相对位置：

```text
某个版面或精华区/
├── archive.sqlite3       # 用于服务浏览、后续更新和重新导出
├── attachments/         # 图片、文档等附件
└── html/
    └── index.html       # 包含全部目录和文字的离线入口
```

离线阅读只需要 `html/` 和 `attachments/`，读取已保存的正文和附件不需要数据库、网络或后台进程；指向 BBS 或其他网站的外部链接仍需联网。若要保留服务浏览、数据处理或重新导出的能力，也应保存 `archive.sqlite3`。

抓取更新后，离线 HTML 不会自行变化。使用以下命令重新导出，命令只读取本地数据库，不访问 BBS：

```bash
# 普通版面：以版面 ID 1090 为例
python -m scraper.step_4_render --board_id 1090

# 精华区：将路径替换为目标 URL 中实际的 path 参数
python -m scraper.collection render --path groups/EXAMPLE_GROUP/MANYATTA
```

普通版面的文件生成在 `output/1090/html/index.html`；精华区的文件生成在 `output/collections/<路径转为下划线的目录名>/html/index.html`。每次导出会重建该归档的全部目录和文字，并替换 `index.html`。离线版的帖子地址使用 `index.html#…`。

页面上的 `Last updated` 表示最后一次成功抓取的时间，重新导出 HTML 不会把它改为导出时间。

## 安装与配置

以下命令均在项目根目录运行。

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

抓取前应确认当前网络可以访问目标 BBS 页面；部分版面可能需要校园网或 VPN。服务浏览和离线导出使用本地数据，无需登录 BBS。

如需登录抓取，在项目根目录创建 `.env`：

```bash
BBS_USERNAME=你的未名用户名
BBS_PASSWORD=你的未名密码
BBS_KEEPALIVE=1
```

登录 cookie 缓存在 `.bbs_cookies`。`.env` 和 `.bbs_cookies` 均已被 `.gitignore` 忽略。

[`config.py`](config.py) 中的主要配置如下：

| 参数 | 用途 |
| --- | --- |
| `BOARD_ID` | 默认普通版面 ID；例如 `thread.php?bid=1090` 对应 `1090` |
| `RUN_MODE` | `update` 按更新判断补抓，`overwrite` 从头重新抓取 |
| `OUTPUT_DIR` | 抓取及导出的根目录，默认 `output` |
| `THREAD_PAGE_TIMEOUT` | 单个主题页面请求的超时秒数 |
| `PAGE_RETRY_DELAYS` | 索引、主题及精华区页面的请求重试间隔 |
| `ATTACHMENT_RETRY_DELAYS` | 附件请求的重试间隔 |
| `THREAD_PAGE_RETRY_DELAYS` | 主题页面的重试间隔，未单独配置时复用 `PAGE_RETRY_DELAYS` |

下文命令使用默认的 `output/`。抓取、渲染普通版面及修复工具使用 `config.py` 中的 `OUTPUT_DIR`；浏览、迁移、清理和分享工具的 `--output-dir` 需与实际路径一致。精华区的 `--output_dir` 则用于指定存放各精华区目录的父目录，默认是 `output/collections`。

## 抓取与更新

### 普通版面

以版面 ID `1090` 为例，依次抓取主题目录、正文和附件：

```bash
python -m scraper.step_1_index --board_id 1090 --mode update
python -m scraper.step_2_thread --board_id 1090 --mode update
python -m scraper.step_3_download_attachments --board_id 1090 --mode update
```

结果保存在 `output/1090/`。首次运行也可使用 `update`；需要从头重新抓取时，将 `--mode update` 改为 `--mode overwrite`。

- 步骤 1 完整抓取主题目录后写入数据库。
- 步骤 2 根据 URL、回复数量和最后回复日期判断是否需要抓取主题；抓取失败时保留数据库中已保存的正文，供下次补抓。
- 步骤 3 在 `update` 模式下跳过已下载的附件，补抓缺失文件。

服务版直接读取更新后的数据库。需要离线版时，再执行：

```bash
python -m scraper.step_4_render --board_id 1090
```

[`sync.sh`](sync.sh) 顺序运行上述四步，适合每日抓取并同时生成离线版：

```bash
bash sync.sh 1090
```

使用前检查脚本中的 `LOCAL_PATH`，默认项目位于 `~/bbs_scraper`，Python 位于项目的 `venv/bin/`。设置定时任务时使用脚本的绝对路径。

### 精华区（collection）

精华区按源站目录树递归抓取，入口是 `collection.php` URL 中的 `path` 参数，与普通版面 ID 分开指定。例如，URL 为：

```text
https://bbs.pku.edu.cn/v2/collection.php?path=groups/EXAMPLE_GROUP/MANYATTA
```

则命令中的 `--path` 为 `groups/EXAMPLE_GROUP/MANYATTA`。这是路径格式示例；实际使用时请复制目标精华区 URL 中的值。

一次完成目录及正文抓取、附件下载和离线 HTML 导出：

```bash
python -m scraper.collection all --path groups/EXAMPLE_GROUP/MANYATTA --mode update
```

也可以分阶段运行；仅使用服务版时，完成前两步即可：

```bash
python -m scraper.collection crawl --path groups/EXAMPLE_GROUP/MANYATTA --mode update
python -m scraper.collection attachments --path groups/EXAMPLE_GROUP/MANYATTA --mode update
python -m scraper.collection render --path groups/EXAMPLE_GROUP/MANYATTA
```

结果默认保存在 `output/collections/groups_EXAMPLE_GROUP_MANYATTA/`，其中包含数据库、附件目录及导出的 `html/index.html`。数据库保存目录树、父子关系、空目录、正文、附件信息和失败记录。

`update` 会重新读取目录树，发现新增、删除或移动的条目；列表时间未变的文章复用本地正文，时间变化时重新抓取。`overwrite` 用于从头重新抓取。

更新时可加 `--fast`，根据第一层子目录的时间复用未变化的本地子树。由于父目录时间可能早于深层内容，快速模式可能漏掉深层变化，建议定期运行不带 `--fast` 的完整更新。`--delay` 可调整请求间隔秒数。

[`sync_collection.sh`](sync_collection.sh) 依次抓取、下载附件并生成离线版。使用前同样检查脚本中的 `LOCAL_PATH` 和虚拟环境路径：

```bash
# 默认快速更新
bash sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA update

# 完整递归检查
bash sync_collection.sh groups/EXAMPLE_GROUP/MANYATTA update full
```

精华区页面遇到临时网络错误时最多尝试 3 次，附件最多尝试 4 次。单项失败会记录到数据库，供后续更新补抓；附件失败不会阻止精华区离线 HTML 的生成。

## 建立分享包

对普通版面，可以一次生成包含数据库、附件和离线 HTML 的固定快照。例如，将 1090 版面打包到一个新目录：

```bash
python -m scraper.share --output-dir output --destination ~/bbs-share --boards 1090
```

目标目录必须尚不存在。每个版面目录包含 `archive.sqlite3`、`attachments/` 和 `html/index.html`，包根目录附带说明文件。数据库通过 SQLite Backup API 复制，HTML 从复制后的数据库生成。同一文件系统上的附件使用普通硬链接，跨文件系统时复制；包内没有附件符号链接，可通过 Copyparty 打包下载。

此命令目前用于普通版面。分享精华区时，先执行 `collection render`，再将对应精华区的数据库、`attachments/` 和 `html/` 一起打包。只需离线阅读的分享包也可省略数据库。

## 从 CSV / JSON 和多文件 HTML 版本升级

### 先判断手中的数据格式

本项目此前使用以下存储和浏览方式：

- **普通版面**：主题目录保存在 CSV，主题正文保存在 `jsons/<主题ID>.json`，抓取状态等保存在 `manifest.json` 和失败记录 JSON 中。
- **精华区**：文章保存在 `entries/*.json`，目录树和抓取状态保存在 `manifest.json` 中。
- **网页浏览**：渲染命令读取这些 CSV / JSON，在 `html/` 下生成首页、年份或文件夹页，以及每个帖子一个 HTML 文件。读者打开这些静态文件浏览；抓取更新后需要重新渲染网页。

当前版本统一用 `archive.sqlite3` 保存数据，附件目录及文件路径保持不变。服务版按请求读取数据库；离线版仍由渲染命令生成，但全部目录和文字合并为 `html/index.html`，不再生成每帖一个 HTML。

如果每个归档目录已经有 `archive.sqlite3`，可直接使用本 README 中的浏览和更新命令。如果只有上述 CSV / JSON 文件，需要先迁移。仅有 HTML、没有 CSV / JSON 或数据库的副本不能通过迁移脚本恢复为数据库。

### 1. 备份并迁移数据

暂停抓取定时任务，备份待迁移目录。在项目根目录运行：

```bash
python -m scraper.migrate --output-dir output > sqlite-migration-report.jsonl
```

`--output-dir` 指向包含普通版面目录和 `collections/` 的父目录。迁移器自动发现各归档，导入后核对值及数据库完整性，并保留 CSV、JSON 和附件文件。已存在的数据库只校验、不覆盖；迁移失败的归档会在报告中标记 `failed`，需要先处理再继续。

此前研究分享包使用的 `index.csv`、`source_manifest.json` 和 `jsons/` 也支持迁移；将 `--output-dir` 指向包含各版面目录的包根目录即可。如果分享包发布者已提供包含 SQLite 和单文件 HTML 的新版包，且不需要保留旧包的本地修改，也可以直接下载新版，省去自行迁移。

### 2. 检查服务版并重建离线版

启动 `scraper.browser` 检查目录、正文、回复和附件，再按“离线版”中的命令，为每个普通版面及精华区重新导出 HTML。迁移命令只转换数据，不负责重建页面。

服务版兼容多文件 HTML 版本中的归档内路径，例如 `/<版面ID>/html/index.html`、其年份页和帖子页，以及 `/collections/<目录名>/html/` 下的页面路径。若网站还使用自定义域名或路径别名，应在反向代理中保留对应映射。离线版统一使用新的 `index.html#…` 地址，旧的独立帖子 HTML 路径不再作为离线入口。

### 3. 清理旧文件，再恢复抓取

确认迁移和浏览正确后，在恢复抓取前清理旧文件，避免后续更新使数据库内容与待核对的旧 JSON 不再一致。先查看计划：

```bash
python -m scraper.cleanup --output-dir output --purge-index-history
```

核对后执行删除：

```bash
python -m scraper.cleanup --output-dir output --purge-index-history --apply
```

清理工具要求已生成单文件 HTML，并逐项核对待删除的 CSV / JSON 与数据库。它会删除已核对的旧数据文件及 `html/posts/`、`html/years/`、`html/folders/` 下的分页 HTML，保留当前数据库、单文件 HTML、附件和最后成功抓取时间。出现内容冲突时会报错，须先核对处理。

`--purge-index-history` 还会删除迁移到数据库中的每日历史 CSV 副本；当前完整主题目录仍保存在数据库中。若需要研究主题目录随日期变化的情况，应另行保留这些历史 CSV。

完成后恢复定时任务。普通版面继续使用三个抓取步骤或 `sync.sh`，精华区继续使用 `collection` 命令或 `sync_collection.sh`；服务版无需重建页面，离线版按需重新导出。

## 数据修复

对于已使用 SQLite 的普通版面，若正文中仍有早期抓取留下的 base64 内嵌图片，或主题目录与正文 URL 不一致，可运行：

```bash
# 只检查，不修改
python -m scraper.repair_outputs --dry_run

# 修复 output/ 下的普通版面
python -m scraper.repair_outputs

# 只修复指定版面，多个 ID 用逗号分隔
python -m scraper.repair_outputs --board_ids 1090
```

工具将内嵌图片分离为附件；正文缺失或 URL 不一致时会定向重抓对应主题，因此这部分修复需要能访问 BBS。发生变更后会重新导出该版面的离线 HTML。CSV / JSON 格式的数据应先完成迁移，再运行修复工具。

## 可能存在的问题

- 在`update`模式下，如果一个此前存在的帖子内部的正文或评论被编辑过，可能无法被检测到，因为目前的实现仅通过帖子列表中的回复数量和最后回复（的发表）时间来判断帖子是否有更新。

- 如果在程序运行步骤1抓取索引的过程中，恰好有人发新帖，或挖旧坟，导致每页的内容有错位，可能导致帖子遗漏或重复。

- 少量指向BBS内部的链接，可能没法直接在HTML中点击打开，需要复制链接内容到浏览器地址栏中访问。
