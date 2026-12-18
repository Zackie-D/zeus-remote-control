# Zeus Remote

**在 macOS 菜单栏管理 Ubuntu 桌面和 Linux 开发服务器。** 用闪电菜单切换主机、打开 VS Code 和 iTerm2、连接桌面、按工程交换改动。适合 Mac 写代码、Linux 运行 GPU 任务、Mac 管理 Git 远端的工作方式。

[安装](#安装) · [首次连接](#首次连接) · [操作手册](docs/使用与迁移.md) · [工程同步](docs/工程同步.md) · [开发与发布](docs/开发与发布.md) · [变更记录](CHANGELOG.md)

## 安装

适用于 macOS 14 及以上，支持 Apple Silicon 和 Intel。需要 Apple Command Line Tools 自带的 Git 和 Python 3.9+。先装好 [VS Code](https://code.visualstudio.com/) 和 [iTerm2](https://iterm2.com/)。没有 iTerm2 时会使用系统终端。桌面、容器和仿真组件按需安装。

**从仓库安装**　下载 [v1.3.0 源码](https://github.com/Zackie-D/zeus-remote-control/archive/refs/tags/v1.3.0.zip) 并解压，双击 `Install.command`。也可以在已获仓库访问权限的 Mac 上执行以下命令。

```bash
git clone --branch v1.3.0 https://github.com/Zackie-D/zeus-remote-control.git
cd zeus-remote-control
bash Install.command
```

首次缺少编译工具时，先完成 `xcode-select --install`，然后重跑安装。安装器只编译当前 Mac 的架构，验证签名并安装到 `~/Applications/Zeus Remote.app`。如已使用 GitHub SSH，也可改用 `git@github.com:Zackie-D/zeus-remote-control.git`。

**使用通用安装包**　如果拿到 `Zeus-Remote-1.4.0-macOS-universal.zip` 与配套校验文件，先执行 `shasum -a 256 -c Zeus-Remote-1.4.0-macOS-universal.zip.sha256`，解压后把应用拖到「应用程序」打开。当前版本使用本地临时签名，没有 Apple Developer ID 公证。遇到 macOS 拦截时优先审查源码并本地构建。无需关闭系统安全设置。

## 首次连接

1. 打开 **Zeus Remote**，点顶栏闪电 → **添加主机**。选择「Ubuntu 桌面」或「Linux 服务器」，在 **SSH Host** 填写连接名称（例如 `lab-gpu`），再填 IP 或域名、SSH 端口和远端用户名。
2. 选 **SSH 密钥** 或 **密码**。密钥模式下，远端需提前登记公钥，Mac 选择配对的私钥，或留空使用默认密钥和 SSH Agent。密码模式由 OpenSSH 在连接时询问。首次登录请核对主机指纹。
3. 选择 **保存并连接**。工具把 `Host lab-gpu` 直接写进 Mac 的 `~/.ssh/config`，登录后创建远端 `~/zeus`。iTerm2 中输入 `ssh lab-gpu`，VS Code 也使用 `lab-gpu`。密码不会保存。无需连接时可选择「仅保存」。
4. 按需求执行下表操作。每台主机的工作区列表、工程映射和同步记录独立保存。

| 想做什么 | 顶栏入口 | 需要什么 |
| --- | --- | --- |
| 打开远程代码 | SSH + VS Code 打开工作区 | 能通过 SSH 登录，自动检查并安装 Remote - SSH |
| 进入云服务器已有目录 | VS Code 打开远程路径 | 填写绝对路径并点「保存并打开」，以后从顶栏直接打开 |
| 打开远程 Shell | SSH 终端 | iTerm2 优先，系统终端备用 |
| 配好 Ubuntu 桌面开发机 | 一键配置 Ubuntu 并访问桌面 | Ubuntu 24.04 为验证基线，安装缺失包时需 sudo，原生共享需已登录 GNOME X11 |
| 只配置 Ubuntu 服务器 | 配置 Ubuntu 开发环境 | 使用服务器类型，跳过图形组件 |
| 带回开发机上的提交 | 工程同步 → 工程 → Ubuntu → Mac | 先预览并确认，Git 推送由自己完成 |
| 切换或关闭 | 断开当前连接、切换主机、退出 Zeus | 先结束串流、同步和配置，外部编辑器和终端独立保留 |

### 记住远程工作区

首次选择「VS Code 打开远程路径…」，填写远端已有的目录并点「保存并打开」。下次直接点「VS Code 打开 · 路径」。在「更改工作区路径…」中可以修改或恢复 `~/zeus`。每台主机独立保存。单独打开工程及工程同步仍使用原有的 `~/zeus`。

### 修改 Host 与升级

在「切换主机 → 编辑当前主机」修改 **SSH Host**。名称以英文字母或数字开头，可以包含点、短横线和下划线，最长 63 位。避免与手写 Host 重名。Zeus 只维护主配置顶部的标记区块，写入前会备份原文件。请在区块外编辑个人规则。

从旧版升级时，Zeus 会核对旧片段，迁移主机并移除自身的 Include 引用。原有工程绑定与同步历史按主机 ID 保留。已打开的窗口仍显示旧名称，下次从顶栏重新打开工程即可。详见[升级与回退](docs/使用与迁移.md#旧版迁移)。

## 自动适配开发机

新主机和升级前的主机都默认启用。保存并连接、打开远程工程时，Zeus 会检查 Linux 系统、架构和磁盘，并估算 SSH 往返时间及下行速度。只需按需授权代理和完成身份验证。

- 家目录足够快时沿用默认路径。若共享盘小文件读写较慢，Zeus 会尝试把 VS Code Server 的运行程序放到更快的私有目录。工程、模型、扩展和用户数据仍使用原位置。
- **工具与设置 → 自动适配** 可查看结果、重新检测或关闭。容器重建后请从 Zeus 打开工作区，以便先检查缓存。已有自定义安装路径优先。
- **工具与设置 → SSH 传输压缩** 默认跟随检测结果，也可手动指定。压缩在下次新建 SSH 连接时生效，旧版保存的手动选择会保留。
- 打开工作区后后台检查服务、扩展宿主和 Codex 的进程环境。自动适配不会授予代理访问权限、安装付费服务或替你登录。详见[检测与恢复](docs/使用与迁移.md#自动适配)。

## 按主机分配 Mac 代理

在顶栏「切换主机」选中目标，打开 **代理模式**。首次授权和从旧版升级的已授权主机默认使用 **仅 AI 插件**。未授权的主机保持关闭。在「工具与设置 → 编辑主机与端口」设置 Mac 的 HTTP 或混合代理端口（默认 `7897`）。同一远端主机上的其他进程也可能访问回环端口，仅对可信主机启用。

| 模式 | 使用 Mac 代理的范围 |
| --- | --- |
| 仅 AI 插件 | 远端 VS Code 启动的 Codex、Claude Code 后台程序 |
| 自定义 AI 插件 | 只选 Codex 或只选 Claude Code |
| VS Code 扩展 | 两个 AI 后台程序及遵循 VS Code HTTP 配置的远端扩展 |
| 开发会话 | 通过同一 SSH 复用连接启动的 Shell、VS Code 和支持代理变量的工具 |
| 关闭 | 撤销该主机的 Zeus 通道，保留用户自己的网络配置 |

常规代码编辑、SSH、工程同步和文件传输继续走原来的 SSH 连接。默认模式不向普通终端、VS Code Server 或扩展宿主导出代理变量。插件的子进程可能继承代理。Zeus 不控制自行配置的 VPN、应用代理或手写 SSH 跳转规则。

**生效与检查**　选择模式后，从顶栏重新打开远程工程。旧窗口可能保留上次的环境，切换前请保存工作。点「诊断 VS Code 与代理」查看各进程是否匹配当前模式以及无凭据网络测试结果。不同模式使用独立端口范围。端口连通不代表账号已登录。

**远端改动**　应用分流期间会临时调整该账号的 VS Code 远端 HTTP 设置，并原子交换所选插件的启动入口，保留原程序。常规断开时恢复。请先阅读[兼容性、备份与恢复](docs/使用与迁移.md#扩展和代理)。只希望保留插件原始目录时，可选「关闭」或「开发会话」。

**退出与恢复**　点「退出 Zeus」或按 ⌘Q 可直接关闭菜单栏应用，无需再次确认。代理和隧道在后台清理，经过这些通道的请求会中断。VS Code、iTerm2、Clash 和已有 SSH 连接继续运行。安装、同步、适配写入或 Moonlight 串流进行中时会提示先完成任务。

极简 Linux 缺少 `ss` 时会自动使用内核监听表。低带宽云服务器的排查步骤见[云端连接较慢](docs/使用与迁移.md#云端连接较慢)。

## 功能边界

- **一键配置** 会检查缺失软件包，在终端执行 Ubuntu 安装并配置 Zeus 专用 Zsh、Git、tmux、Python 和用户级工具，随后请求打开远程 VS Code。桌面模式还会安装 TigerVNC、Terminator 和无屏 Xfce 组件，再连接当前 GNOME 桌面。初次 SSH 信任、密码、sudo 和桌面口令仍由本人确认。
- **云端连接** 不需要桌面或显卡。其他 Linux 发行版使用 SSH 和 VS Code 快捷入口。远端要满足 [Remote - SSH 运行要求](https://code.visualstudio.com/docs/remote/ssh)。主机概览、文件同步及扩展同步需要远端 Python 3.9+。若仅有基础 Shell，可先用 SSH 终端。
- **桌面访问** 通过 SSH 隧道与 Mac「屏幕共享」连接。GNOME 原生共享需要 Xorg 和活动输出，未支持直接镜像 Wayland。无屏时可以使用独立 Xfce。Moonlight、Sunshine、Docker、GPU 驱动和模型环境有各自的准备步骤。
- **工程同步** 默认手动，包含 Git 历史、隐藏和被忽略文件。敏感文件也可能被传输，只对可信机器启用。请先阅读[冲突与备份规则](docs/工程同步.md)。
- **隐私** 不上传主机列表、工程或凭据。首次安装依赖和扩展时会访问相应软件源。代理通道需单独开启。

## 更新与维护

工具与设置 → 版本与更新 可打开标签列表。退出新版应用并更新源码后重跑 `bash Install.command`。如果从更早的单机工具 Zeus 迁移，参照[旧版迁移](docs/使用与迁移.md#旧版迁移)重新绑定工程。注册表和快照保存在用户目录，不随应用包替换。

本仓库以 **v1.0.0** 作为正式版本起点。贡献前可执行 `bash scripts/test.sh`。架构、构建、回归测试和发布方法见[维护指南](docs/开发与发布.md)。
