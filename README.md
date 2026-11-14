# 宙邦转债价格监控 → 钉钉推送

私有仓库。GitHub Actions 在深交所交易时段每 5 分钟检查一次 **宙邦转债（sz123158）** 价格，
触及 **上限 210 / 下限 170**（元/张）时推送到钉钉群。

## 文件

| 文件 | 作用 |
|---|---|
| `stock_monitor.py` | 主脚本，纯 Python 3 标准库，无需 pip install |
| `.github/workflows/stock-alert.yml` | 定时任务 + 手动运行入口 |

## 首次配置（只需一次）

仓库 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**，添加 3 条：

| Secret 名称 | 值 |
|---|---|
| `DINGTALK_WEBHOOK` | 钉钉机器人 Webhook 完整地址 |
| `DINGTALK_SECRET` | 机器人的加签密钥（SEC 开头） |
| `DINGTALK_KEYWORD` | `股价预警` |

> **不要创建 `STOCK_RULES`**：留空时脚本使用内置的 `sz123158,宙邦转债,210,170`。
> 以后想改价位或加标的，再建 `STOCK_RULES` 覆盖即可，不必改代码。
>
> 如果机器人启用了「加签」，`DINGTALK_SECRET` 必须填，否则推送会报 `310000 签名不匹配`。

## 验证运行

**Actions** → 左侧「宙邦转债价格监控」→ **Run workflow** → `force_run` 选 **true**。
日志应出现：

```
行情源：腾讯，成功获取 1/1 只
宙邦转债(sz123158)：现价 177.1
本轮无触发条件
```

当前价在 170–210 之间，「无触发」就是预期结果。推送代码也会自动触发一次常规检查（非盘中会直接跳过），
所以验证一律用上面的 `force_run=true`。

想让钉钉也收到一条测试消息，临时建 `STOCK_RULES`：

```json
[{"code":"sz123158","name":"宙邦转债","high":1,"low":99999}]
```

跑完确认收到消息后**删掉这个 Secret**，恢复内置的 210 / 170。

## 定时逻辑

cron `*/5 1-3,5-7 * * 1-5` 用 UTC，覆盖 09:15–11:32 / 13:00–15:05（UTC+8），
跳过午休。精确的交易时段判断在 `stock_monitor.py` 内完成，非盘中轮次立即退出。
同一目标价每个交易日只提醒一次（状态通过 Actions 缓存跨轮次保存）。

> 仅供个人价格提醒使用，不构成投资建议。市场有风险，投资需谨慎。
