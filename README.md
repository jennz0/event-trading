# 事件交易 MVP · 第一条纵向链路

产品路线、外部新闻接口、独立决策策略与 A/B 验收见[项目规划](docs/event-trading-plan.md)。

需要 Python 3.9+。基础回放使用标准库、SQLite 和本地 RSS 快照，无需密钥。以下命令在仓库目录执行。

```sh
python3 app.py replay
python3 -m unittest -v
python3 app.py serve --port 8080
```

| 地址 | 内容 |
|---|---|
| http://127.0.0.1:8080/audit | 内部审核，查看两条样本的去重数量和四个角色意见 |
| http://127.0.0.1:8080/inbox | 测试接收方、事件版本、裁决和结构化研判 |
| http://127.0.0.1:8080/ | subscriber dashboard，仅展示可发布事件 |
| http://127.0.0.1:8080/email | 同一批可发布事件生成的 HTML 邮件预览 |

第一份 RSS 含两个用户场景，每个场景含原输入和一条合成转载，均无独立事实证据。
预期结果是 4 个条目、2 个事件、2 个版本和 3 条内部测试投递。古巴相关说法进入军工、能源测试观察箱；涉及个人的说法进入内部审核箱。两条记录在订阅者视图中都不展示。所有收件箱消息的 executable 都为 false。

若要预览有内容的订阅者页面，在另一个数据库中加入礼来 2025-12-11 的历史公告，在第二个端口打开同一路径：

```sh
python3 app.py replay --with-control --db .local/control.sqlite3
python3 app.py serve --db .local/control.sqlite3 --port 8081
```

公告原件见 https://investor.lilly.com/node/53536/pdf 。历史样本按来源日期和此次本地抓取时间分别理解，绝不模拟实时到达速度。默认不联网采集、不发送真实邮件。服务仅监听本机；审核和订阅视图共享服务，未配置公网认证。

## 四个角色

默认规则模式依次生成事实核验、行业传导、反转评估、反方裁决，可复现、无推理费用。反转概率在缺少数据时为 null。本机若已运行 Ollama 且已安装可用聊天模型，可以开启四次本地模型复核；替换下方模型名。模型意见记录到每份报告，裁决角色同时读取前三份报告。最终投递权限由规则控制。模型请求失败会回滚该事件并报告错误。

```sh
python3 app.py replay --model YOUR_INSTALLED_MODEL --db .local/model.sqlite3
python3 app.py serve --db .local/model.sqlite3 --port 8082
```

## 范围

sources.py 负责 RSS 归一化，并为 Reuters、Benzinga、HKEX 预留未启用的 fetch 接口。样本显式提供 claim 和 origin 键，以验证同源转载归并。任意新闻文本的自动聚类、实时接入和跨源实体识别属于后续开发。app.py 按当前证据指纹进行版本去重，并将版本和测试投递一并提交；回放命令可安全重复运行。SQLite 数据保存在 .local/；另选 --db 可开始一个独立实验。

本阶段只验证从采集到测试出口的第一条链路。PostgreSQL 生产存储、宏观广播、板块日配额、真实交易程序对接、邮件发送和日历尚待接入。Ctrl+C 停止本地服务。

## 真实医药消息

在仓库目录运行以下命令。collect 每次独立轮询两个官方 RSS，一端失败仍会采另一端。成功提交后保存 HTTP 缓存验证器，遇 304 跳过；任一来源失败会打印错误并以非零状态退出。可以重复执行。

```sh
python3 app.py collect --db .local/news.db
python3 app.py serve --db .local/news.db --port 8083
```

打开 http://127.0.0.1:8083/audit 、/inbox、/ 和 /email。RSS 可访问时会直接处理标准条目，不需要 fixture 的事件键。同一 GUID 或规范化链接保持事件 ID；跨源在三天内按唯一可识别的临床试验编号和读数类型，或相同的长标题保守匹配。歧义候选单独保留。该启发式主要覆盖 TRIUMPH、SURMOUNT、NCT，并非通用语义去重。Fierce 仅作内部线索；有礼来原件后才展示来源卡。四角色默认规则模式，可指定已安装的本地模型 --model。新增报道可在审核页查到；同一原件的标题、摘要或发布日期变化触发新版本并投递到医药测试箱，邮件仅显示现行版本。

2026-12-31 验证时，当前网络对两个 RSS 返回 403。可用下列命令导入从真实网页核对的三条记录，查看两件事及其出处。这些记录有独立的 web-verified 标记。更正试验使用临时数据库，绝不修改真实新闻。
```sh
python3 app.py import-verified --records fixtures/verified-december.json --db .local/news.db
python3 -m unittest -v
```
