# 矿山巡检多 Agent 共享记忆

**ContextCon 参赛主题 · Best Auditability / Agentic Support**

巡检 Agent 记录模拟输送机的振动异常。维修 Agent 从共享上下文读取本次异常和历史工单，复用同设备、同异常类型的 `WO-042`，并记录另一台设备的 `WO-099` 为何被排除。本次异常保留待人工复核状态。汇报 Agent 读回记录生成班报。最后，程序从同一后端重读记录，核对五条日志并打印决策依据和引用。

## 一键运行

需要 Python 3.11 或更高版本。离线运行只用标准库，零现金、无需联网。三个 Agent 由 Python 规则驱动。所有工单、设备编号和读数均为合成数据，运行无需 LLM、设备接入或客户接触。

```sh
python3 demo.py --local
```

日志依次显示异常 `OBS-101`、维修决策 `DEC-101`、班报 `RPT-101` 和五条可追溯记录。省略 `--store` 时，本地共享记忆只在当前进程内有效。

## 两个本地会话共享记忆

在项目目录运行以下命令。两次启动各自使用独立的 Python 进程。

```sh
store_dir="$(mktemp -d)"
python3 demo.py --local --store "$store_dir/mine-demo.sqlite3"
python3 demo.py --local --store "$store_dir/mine-demo.sqlite3"
```

第一次打印 `Session 1 | Wrote historical work orders` 并保存 101 号案例。第二次打印 `Session 2 | Read back historical work orders`，直接读回两条历史工单，然后写入 102 号案例。维修继续复用 `WO-042`，说明排除 `WO-099` 的原因，并回读验证本次班报的引用。

要清空模拟记录并从会话 1 重跑，使用 `python3 demo.py --local --store "$store_dir/mine-demo.sqlite3" --reset-store`。若把存储文件放在仓库内，请用 `.sqlite3` 后缀，Git 会自动忽略。可用 `--asset`、`--reading`、`--threshold` 和 `--id-prefix` 改变演示输入。以下示例会复用 `WO-099` 并生成 `FIELD-OBS-101`。

```sh
python3 demo.py --local --asset CV-SIM-09 --reading 8.5 --threshold 8 --id-prefix FIELD
```

## 切换到 Meko Cloud

直接运行云端 CLI 需要 `MEKO_API_KEY` 和已有合成数据专用 datapack 的 `MEKO_DATAPACK_ID`，以及该 datapack 的读写权限和到 Meko MCP 服务的网络连接。通过安全输入或密钥管理器将密钥注入进程环境，避免写入聊天、源码、命令历史、日志或 Git。云端零现金演示使用已有免费额度。

```sh
python3 -m pip install -r requirements-meko.txt
unset MEKO_CONVERSATION_ID
python3 demo.py
MEKO_CONVERSATION_ID='<上一步打印的会话 ID>' python3 demo.py
```

第一次云端运行创建会话并打印 ID。第二次在同一个 datapack 中，以同一会话所有者 `contextcon:mine-inspection` 打开该会话，读回历史并追加新案例。每条记录保留实际执行角色的身份。未配置密钥或指定 `--local` 时使用离线模式。云端调用失败会显示脱敏后的服务端诊断信息。

**2026-12-27，通过独立 MCP 客户端验证了 Meko Cloud 会话写入与跨会话回读。** 联调使用 datapack `meko_default_datapack` 和 conversation `dd7687610f384c6ea14f5a53614f3dc8`。Session 1 写入 `OBS-101`、`DEC-101` 和 `RPT-101`。Session 2 读回这三条记录且未重写，仅追加 `RPT-102`。最终会话返回 `message_count=4`。联调全程使用合成数据，现金支出为零。

SQLite 跨进程复用已跑通。CLI 适配层的离线 MCP 协议模拟测试覆盖会话复用、分页读取和错误传递。实现时使用了 Yugabyte 的 Meko MCP Tools skill。 [GitHub skill](https://github.com/yugabyte/meko-skills/blob/main/skills/meko-mcp-tools/SKILL.md) · [Meko MCP 参考](https://docs.mekodata.ai/reference/mcp-server/)

## 自检

```sh
python3 -m unittest -v
```

[演示视频](demo-video.mp4)已完成，时长 3 分 22 秒。 [English README](README.md)
