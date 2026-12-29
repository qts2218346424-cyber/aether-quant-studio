# 交易工作台 · Linux 更新与 Gmail 推送

示例项目目录 `/opt/aether`、虚拟环境 `.venv`、Linux 运行用户 `aether`、原网站服务名 `aether-web.service`。**请换成服务器的实际值**，尤其是服务名、用户和目录。两个进程使用同一项目目录、同一非 root 用户；工作台只读推送状态，推送服务不启动交易器。

## 先确认仓位边界

- 默认实盘 AI 允许列表为空，自动交易开关关闭。手动下单、AI 分析、简报推送都不依赖开启自动交易。
- **现有仓位、普通挂单和条件单请先到交易所核对。** 重启、换账户或切换模式后，不会根据旧日志、订单前缀或策略状态认领存量仓；原有委托可能继续成交。旧实盘网格及孤单清理暂停。已持仓的止损、止盈和未成交单需人工管理，切勿将升级当作撤单。
- 如只想让 AI 看盘，保持 `AETHER_AI_SYMBOLS` 未设置。确需自动执行时，先划分永远不手动交易的专属合约，仅给**交易进程**设置环境变量（格式示例：`AETHER_AI_SYMBOLS=SOLUSDT,ETHUSDT`，不是交易建议）。systemd 可用 `sudo systemctl edit aether-web.service`，在 `[Service]` 段加 `Environment="AETHER_AI_SYMBOLS=SOLUSDT,ETHUSDT"`，重载、重启后在简洁交易下单卡检查列表。启用还需在专业版单独打开自动交易，原策略过滤依然生效。`*` 不会授权全部合约。
- 开仓前查同合约双向持仓、普通单、条件单；只凭本次进程的真实成交回执和交易所持仓核对建立归属。加减仓、平仓、替换保护单前重新核对方向、数量、开仓价、更新时间及未知订单。开启急停后锁定新开仓，可以选择仅尝试退出核验通过的 AI 仓，**不做全账户撤单或清仓**。状态异常请到交易所处理。
- 这是应用层限制，不是交易所账户隔离。请勿在币安 App 或其他客户端手动交易 AI 专属合约。同账户同合约可能合并仓位，外部成交与检查存在时间差，已挂的保护单也可能继续触发。**需要严格隔离时，把 AI 放到独立子账户，使用独立 API 密钥，手动账户保持自动执行关闭。** 不要让多个交易进程共用同一账户。
- 网站有真实交易接口。只在已限制访问且有认证的网络或 HTTPS 反向代理下使用，保护全部路径（含 `/api`、`/ws`）。不要直接公开应用端口。反向代理同机时可用 `.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8800 --workers 1`。交易器、确认票和持仓归属都要求单进程；勿开多 worker、热重载或第二个 app.py。

## 1. 更新代码，先只读预览

维护重启时若已触发通讯熔断，给这次网站进程设置 `AETHER_CARRY_BREAKER=1`，启动时继续锁定自动交易，排查完成后再由用户解除。若币安广场启用了“启动即发帖”，同时设置 `AETHER_SKIP_STARTUP_POST=1` 可跳过此次开机发帖，原有定时任务保留。两项均为交易服务的环境开关，不是 Gmail 配置；不会修改 `config.json`。

1. 关闭原自动交易，确认没有正在发送的委托。先备份当前项目代码、服务文件、`config.json` 和 `data/`，备份放在仅自己可读的目录。确认现有仓位有合适的交易所侧保护后再安排维护。
2. 将更新包上传到服务器临时目录。解压到新目录比对服务器自有改动，再同步代码。更新包不包含运行配置、账户密钥、持仓记录、日志、`.venv` 或 `data/`。若用 Git 发布，请一并带上新文件和工作区已有未跟踪的依赖，不要只传已跟踪文件的差异。
3. 以下命令由项目用户在**已上传代码后**执行，使用现有 Python 3.10/3.11 虚拟环境；若环境缺依赖，先执行 `.venv/bin/python -m pip install -r requirements.txt`。请确认项目用户对 `data/` 有读写权限。

如使用本次 `.tar.gz` 包，可先执行以下命令检查变更。示例只解压到新的临时目录并预演同步，不删除服务器文件。确认备份、停好旧服务、核对差异后，再去掉 `rsync` 的 `--dry-run` 参数执行一次。保留服务器自定义的策略预设。

```bash
stage=$(mktemp -d)
tar -xzf /tmp/aether-workbench-20261223.tar.gz -C "$stage"
rsync -ri --dry-run --exclude=config/strategy_presets.json "$stage/" /opt/aether/
```

更新后先执行：

```bash
cd /opt/aether
.venv/bin/python -m scripts.market_brief --preview
```

预览仅访问公开行情和新闻，不发信、不下单。检查新闻标题、北京时间、完整样本数和来源告警。若返回 HTTP 451 或行情限流，先核对服务器所在地服务可用性及出站网络。行情缺失时，日报可只发有时间依据的新资讯，盘中不推送该批信号；所有源都失败则暂缓。不要将“缺行情”理解成“当前没有机会”。

按原方式重启网站（systemd 示例：`sudo systemctl restart aether-web.service`），刷新页面。先用模拟模式核对：进入「市场简报」→ 选候选看 1h 图 → 核对合约与方向 → 填保证金及杠杆 → 「核对」→ 「确认模拟」。模拟只记录回执，不生成交易所持仓。`/api/market-brief` 是只读接口，页面刷新不会发信。

## 2. 设置 Gmail（仅推送服务）

发件 Google 账户需要开启两步验证并生成[应用专用密码](https://support.google.com/accounts/answer/185833?hl=zh-Hans)，不是网页登录密码。组织账户策略可能关闭此功能。服务器需允许出站到 [Gmail SMTP SSL](https://developers.google.com/workspace/gmail/imap/imap-smtp?hl=zh-cn) `smtp.gmail.com:465`。请勿把应用密码粘贴到聊天、仓库、网页设置、命令行参数或交易服务环境。

```bash
cd /opt/aether
# 只在首次安装时创建空模板，不覆盖已有配置
sudo test -f /etc/aether-brief.env || sudo install -m 600 -o root -g root deploy/brief.env.example /etc/aether-brief.env
sudoedit /etc/aether-brief.env
```

| 环境变量 | 用途 |
| --- | --- |
| `AETHER_GMAIL_USER` | 发件 Gmail 完整地址 |
| `AETHER_GMAIL_APP_PASSWORD` | 应用专用密码，去掉空格 |
| `AETHER_GMAIL_TO` | 可选，留空发给自己；只填一个邮箱 |
| `AETHER_WORKBENCH_URL` | 可选，工作台 HTTPS 根网址，例如 `https://trade.example.org/`，不含票据、查询参数或片段。留空不生成回跳链接 |

原「异动巡检」是另一套持仓风控邮件，和市场简报没有共用开关。如之前已开且只想收本简报，在原设置里关闭异动邮件；新 Gmail 密码只给下面的服务。

## 3. 先测试一封，再启动

以下测试命令会实际投递一封测试邮件，先核对收件地址。更改示例目录和运行用户后再执行。

```bash
cd /opt/aether
sudo systemd-run --wait --pipe --collect -p User=aether -p WorkingDirectory=/opt/aether \
  -p EnvironmentFile=/etc/aether-brief.env \
  /opt/aether/.venv/bin/python -m scripts.market_brief --test-email

# 收到测试邮件后再执行；若路径有变化，先编辑安装后的 unit
sudo install -m 644 deploy/aether-brief.service /etc/systemd/system/aether-brief.service
sudoedit /etc/systemd/system/aether-brief.service
sudo systemctl daemon-reload
sudo systemctl enable --now aether-brief.service
sudo systemctl status aether-brief.service --no-pager
sudo journalctl -u aether-brief.service -n 30 --no-pager
```

**直接运行 Python（与 systemd 二选一）**：用项目用户在自己的私有目录保存 `brief.env.example` 的副本为 `~/.aether-brief.env`（权限 `600`），按上表填值。只加载自己创建过的可信配置文件；密码去掉空格。用独立终端运行：

```bash
cd /opt/aether
(
  set -a
  . "$HOME/.aether-brief.env"
  set +a
  .venv/bin/python -m scripts.market_brief --test-email
)
# 单独确认邮件已收到后启动；终端退出时任务也会停止
( set -a; . "$HOME/.aether-brief.env"; set +a; exec .venv/bin/python -m scripts.market_brief --serve )
```

## 4. 验收与排查

- 进入「市场简报」点 Gmail 状态，查看心跳、上次检查、最近投递与错误。首次启动会检查本小时；若在 09:00–11:59 且当天还未送达，立即补一封。SMTP 接受后仍需检查收件箱或垃圾邮件。
- 采用北京时间 UTC+8，不依赖 Linux 本地时区。09:00 日报含 24h 事件、涨跌分布和双向观察；每个整点稍等约 5 秒取已收盘小时线，新的放量确认合并发一封。日报合并当小时信号，同合约同方向冷却 6 小时。遇故障间隔约 5 分钟重试，每小时最多 3 次。`data/market-brief-state.json` 记录去重与心跳；保留该文件，勿同时运行多份任务。SMTP 已接受但进程在落盘前中断仍存在重复可能。
- 规则基于 [USDⓈ-M 公开行情](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)：24h 成交额至少 2,000 万 USDT 的活跃标的中抽样最多 24 个，兼顾 BTC、ETH、最多 6 个自选以及涨跌与成交额两端。取最新连续 72 根已收盘的 1h K 线，近三根测试区间边缘且有结构反转、RSI 或影线证据；最近收盘与快照价格同向越过前两根高/低点，且成交量至少为此前 20 根均量的 1.2 倍，标记确认。每侧最多 4 个。候选不是顶底预测；关联新闻按关键词匹配，不代表因果关系。
- **「核对」不是提交。** 手动票 30 秒内有效，仅可提交一次。确认前重查价格、量、杠杆与模式；价格偏离超过 0.3% 或不符合预算时需重新核对。价格是估算，不含滑点、手续费与资金费率，市价成交可能不同。实盘开仓和保护单分开提交；若网络异常或止盈止损未全部受理，请先在交易所核对成交、持仓及[条件委托](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/trade)，避免重复提交。
- 停止推送：`sudo systemctl disable --now aether-brief.service`。更新密码后重启该服务即可，不需要重启交易进程。回滚网站前关闭自动交易并核对仓位、订单，恢复备份代码与原环境，保留最新运行数据，核对旧版本的管理规则后再启动。
