# AfterReset

**代码还没提交，就被回滚、清理脚本或编程 Agent 覆盖了？** 出事以后再下载 AfterReset 也来得及。它会检查 Git、编辑器本地历史和可选的 Agent 记录，把还能找到的完整文本列出来，让你对比、另存。

[English](README.md) · [下载单文件工具](https://github.com/Newoahil/afterreset/releases/latest/download/afterreset.pyz) · [下载离线演示](https://github.com/Newoahil/afterreset/releases/latest/download/afterreset-demo.html) · [Agent 技能](skills/afterreset/SKILL.md)

![离线报告中显示 VS Code 和 Git 保存的同一份修改](docs/report.png)

## 刚丢了代码，先做什么

先暂停 Agent 和其他写入，保留还开着的编辑器窗口。避免继续执行回滚、清理或 Git 垃圾回收。有条件的话，先把包含 `.git` 的目录另存一份。

把 [afterreset.pyz](https://github.com/Newoahil/afterreset/releases/latest/download/afterreset.pyz) 下载到项目外面，在下载目录运行以下命令。需要 Python 3.10 或以上版本，读取 Git 记录还需要本机安装 Git。将 `../my-project` 替换成项目原来的根目录，即使整个目录已经消失，也可以按原路径查编辑器记录。

```sh
python afterreset.pyz scan ../my-project --html recovery.html
```

用浏览器打开本地的 `recovery.html`，按文件名或代码片段搜索，查看和磁盘文件的差异。点击 **Save copy** 会另存一份带 `.txt` 后缀的文本。扫描全程在本机运行。报告内包含源代码，请勿上传或公开。

想先体验界面，可以运行 `python afterreset.pyz demo --html demo.html`，只会用示例数据。克隆仓库后还可以运行 `python examples/reproduce.py`，在临时仓库真实复现一次暂存、硬回滚和恢复，逐字节核对结果。

## 按来源查找

- **运行过 git add**。硬回滚后 Git 可能保留内容却丢失原文件名。工具会尝试用已有快照和相似代码找出候选路径。带问号的文件名仅供参考，导出时统一进入 `_unplaced/ID.txt`。
- **只在编辑器里保存过**。自动查找 VS Code、Insiders、Cursor、VSCodium 和 Windsurf 的本地历史。自定义目录可以用 `--history DIR` 指向 `User/History`。
- **Agent 改写过文件**。加上 `--agents` 后会读取本地 Claude Code 和 Codex 的部分记录。标记为 `recorded` 的内容只证明出现过这次操作，实际可能没有执行。
- **只记得一行代码**。用 `--contains "next_attempt"` 精确搜索。按时间加 `--before 2026-06-15T20:00:00+08:00` 会排除所有没有时间记录的副本，包括匿名 Git 对象。

## 让 Agent 辅助恢复

```sh
python afterreset.pyz scan ../my-project --agents --json
python afterreset.pyz diff ../my-project --agents --id YOUR_ID
python afterreset.pyz export ../my-project --agents --id YOUR_ID --to ./rescued
```

把 `YOUR_ID` 换成第一步返回的版本 ID。扫描 JSON 只给出元数据。每条命令都会重新扫描，请保持来源参数一致。导出目录必须位于项目外，之前未创建，父目录已存在。恢复多个文件可以重复传入 `--id`。同一个文件的多个版本请分目录导出。

只在可信的本地项目和个人配置中使用。工具会跳过 `.env` 等常见敏感路径，但匿名对象和普通代码仍可能含敏感信息。默认只处理不超过 1 MiB、无 NUL 字节的 UTF-8 文本。无处留存的内容无法找回。更多细节见[来源和限制](docs/sources.md)、[JSON 接口](docs/agent-api.md)和 [MIT 许可证](LICENSE)。
