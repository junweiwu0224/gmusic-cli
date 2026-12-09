# gmusic-cli (`gmusic`)

[![Tests](https://img.shields.io/badge/tests-35%20passed-brightgreen.svg)](./tests)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent_Skill-Antigravity_%7C_Claude_Code_%7C_.agents-8A2BE2)](./skills/flow-music/SKILL.md)

**[English](./README.md)** | **简体中文**

面向 **[Google Flow Music](https://www.flowmusic.app)**（**Lyria 3.5** 音乐大模型）的开源命令行工具与 AI Agent Skill：支持精细作曲（含隐藏 `Advanced Dynamics` 节拍/时长/随机种子/模型切换）、Producer 联合制作人（`Ghostwriter Pro` 深度思考作词与参考音频/图片上传）、全模式二创精修（`Cover` 翻唱、`Extend` 续写、`Replace` 局部补洞重唱、`Trim` 无损裁切）、4 轨无损分轨提取（`vocals` / `drums` / `bass` / `other`）、社交短视频与完整 MV 生成（`gmusic video`），以及无损 `WAV` / `MP3` / `M4A` 直链落盘。

---

## 核心特性与设计亮点

1. **系统真 Google Chrome 持久化登录（告别 Google OAuth 拦截）**：
   - `gmusic auth login` 直接唤起本机安装的 Google Chrome（不注入 `--enable-automation` 自动化标记），彻底规避 Google 账号登录风控；后续命令通过独立 Profile 文件锁与 `0600` 权限的 `/__api/` 鉴权缓存实现无头秒级调用。
2. **同源 `/__api/` 二进制字节流直拉（100% 绕开沙箱 Webview `blob:` 下载丢包）**：
   - 直接通过带鉴权的 `/__api/download/audio/<clip_id>?format=wav|mp3|m4a` 流式写入本地磁盘并校验音频文件头，不再受限于内嵌浏览器的 `blob:` 下载限制。
3. **严格对齐 Google 官方 `gemini-api-cli` 工程契约**：
   - **纯净管道输出**：默认文本模式下，`stdout` **只输出落盘文件绝对路径**（运行日志走 `stderr`），可直接用 `BGM=$(gmusic generate ...)` 喂给 `gflow` 或 `ffmpeg`。
   - **统一结构化输出（`-o json` / `--json`）**：返回包含 `clip_id`、`duration_s`、`song_url`、`path`、`credits_before`、`credits_after` 的标准 JSON。
   - **`--dry-run` 零积分离线预检与防呆护栏**：离线拦截 `Lyria 3.5` 非零曲长 `< 60s`、`--instrumental` 与 `--lyrics` 冲突，以及 Flow Music 网页端无确认弹窗直接扣费的 `Variation`（CLI 强制要求显式传入 `--yes`）。
4. **内置 Google 官方《Lyria 3.5 提示词指南》Agent Skill**：
   - 一行命令将官方 6 段式编曲语序、高响应乐器/调性/人声词表、箭头段落结构与视频秒级卡点规范安装至 **Google Antigravity（反重力）**、**Claude Code** 或 `.agents`。

---

## 快速安装

### 使用 `uv` 全局安装（推荐）

```bash
uv tool install git+https://github.com/junweiwu0224/gmusic-cli.git
```

或从本地源码安装：

```bash
git clone https://github.com/junweiwu0224/gmusic-cli.git
cd gmusic-cli
uv tool install .
```

### 一键安装 AI Agent Skill（反重力 / Claude Code）

```bash
# 安装到 Google Antigravity 全局技能目录 (~/.gemini/config/skills/flow-music/SKILL.md)
gmusic skill install --target antigravity --force

# 或同时安装到 Antigravity + Claude Code + ~/.agents
gmusic skill install --target all --force
```

---

## 三步上手

### 第一步：首次扫码/账号登录（仅需一次）

```bash
gmusic auth login
```

在弹出的 Chrome 窗口中登录 `https://www.flowmusic.app`，看到工作台加载完成后关闭该窗口即可。随后可随时无头秒查余额（`1 credit = 12 tokens`，Ultra 会员每月独立享有 `30,000` 积分）：

```bash
gmusic auth status
gmusic credits --subscription --social-quota -o json
```

### 第二步：精细生成一首录音室级中文歌曲（`gmusic generate`）

```bash
gmusic generate \
  --title "凌晨三点的霓虹渡口" \
  --sound "Late-1980s Mandarin City Pop fused with modern Neo-Soul, Fender Rhodes electric piano, slap Precision Bass, warm Juno-106 analog synth pads, tight gated snare, 102 BPM in F# minor, nostalgic midnight harbor rain atmosphere, Male Baritone warm velvety vocal. Structure: [Intro] -> [Verse 1] -> [Pre-Chorus] -> [Chorus] -> [Outro]." \
  --lyrics-file ./lyrics.txt \
  --bpm 102 \
  --length 1:45 \
  --seed 42 \
  --format wav \
  --out ./neon-ferry.wav
```

### 第三步：人声伴奏 4 轨分轨、局部重唱、生成免费社交视频与历史曲库无损下载

```bash
# 1. 0 积分把曲库中已有的歌曲（如 fe109db6-749c-4be1-b9cb-6f9c1a4c49cf）拉回本地无损 WAV
gmusic download fe109db6-749c-4be1-b9cb-6f9c1a4c49cf --format wav --out ./凌晨三点的霓虹渡口.wav

# 2. 一键拆出 vocals / drums / bass / other 四条独立无损音轨（口播短视频可单独取纯伴奏轨）
gmusic stems fe109db6-749c-4be1-b9cb-6f9c1a4c49cf --format wav --out-dir ./stems

# 3. 局部补洞重唱（例如单独替换 1:09 到 1:39 的副歌咬字或配器）
gmusic remix fe109db6-749c-4be1-b9cb-6f9c1a4c49cf --mode replace \
  --region 1:09-1:39 \
  --instruction "Deliver chorus with soaring harmony and lush string ensemble"

# 4. 生成 15 秒动态歌词社交视频（Flow Music 每日免费赠送 10 条额度！）
gmusic video social fe109db6-749c-4be1-b9cb-6f9c1a4c49cf --length 15 --template modern --out ./social.mp4
```

---

## 全量子命令速查表

| 子命令 | 核心功能覆盖 |
| :--- | :--- |
| `gmusic auth login\|status\|logout` | 系统真 Chrome 登录持久化、无头健康检查、缓存清理 |
| `gmusic config list\|get\|set\|unset\|path` | 管理默认 Profile、输出目录、默认模型/格式、代理与单次积分硬上限 |
| `gmusic credits` | 秒查精确剩余积分、底层 tokens、订阅档位与每日免费社交视频额度 |
| `gmusic generate` | 完整映射 `Compose` + 隐藏 `Advanced Dynamics`（`--sound`、`--lyrics` / `--lyrics-file` / `--stdin`、`--instrumental`、`--bpm`、`--length`、`--seed`、`--model`、`--title`、`--cover-image` / `--cover-prompt`） |
| `gmusic producer` | 对话式联合制作人、三层大脑切换（`--instrument`、`--ghostwriter pro`、`--thinking`、`--instructions`）及参考音频（`<=40MB`）/图片（`<=5MB`）上传 |
| `gmusic remix` | 覆盖 `cover`（`--strength 0..1`）、`extend`、`replace`（多区间 `--region`）、`trim`（0 积分裁切循环）、`use-prompt`（0 积分提取原曲提示词）与带 `--yes` 护栏的 `variation` |
| `gmusic stems` | 触发 `audio__split_stems` 并批量下载 `vocals`、`drums`、`bass`、`other` 四轨文件 |
| `gmusic video social\|music-video\|list\|download` | 生成 8s/15s 社交短视频（`modern\|player\|simple` 模板，每日免费 10 条）、导演完整 AI MV、列表查询与 `.mp4` 下载 |
| `gmusic songs list\|get\|edit-details\|privacy` | 0 积分查询个人曲库、查看完整歌词与提示词、修改标题/封面、设置公开或私密权限 |
| `gmusic download` | 支持单曲无损 `WAV`/`MP3`/`M4A` 直链下载与多曲 `--batch` 打包下载（0 积分） |
| `gmusic sessions\|playlists\|projects\|spaces\|turntable` | 查看历史对话、歌单、多轨工程、Vibe-coded 交互音频空间 / VST 插件库与 Turntable 盲测进度 |
| `gmusic skill show\|install` | 查看或一键部署内置 `flow-music` v2 官方规范 Agent Skill |

---

## 进阶文档

- **[CLI 完整参数、退出码与 JSON 输出规范](./docs/USAGE.md)**
- **[Google 官方 Lyria 3.5 提示词工程与音视频混流指南](./docs/LYRIA_PROMPTING.md)**
- **[内置 Agent Skill 源码 (`SKILL.md`)](./skills/flow-music/SKILL.md)**
- **[贡献指南](./CONTRIBUTING.md)** 与 **[更新日志](./CHANGELOG.md)**

---

## 免责声明与开源协议

本项目为社区独立开源工具，与 Google LLC 无官方隶属关系。使用请遵守 Google Flow Music 服务条款。基于 [MIT License](./LICENSE) 开源。
