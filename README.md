# YNU 电费自动查询

本项目会自动登录云南大学一卡通系统并查询宿舍剩余电量，内置**现代风格可视化控制面板**，支持**定时自动监测**、**独立后台静默运行**、**桌面低电量提醒**与**SMTP 邮件提醒**。

> **使用前提：需在 YNU 校园网下使用**
>
> 云南大学一卡通平台（`ecard.ynu.edu.cn`）在非校园网环境下可能会返回 `401 拒绝访问`。若本机开启了代理软件（如 Clash），请关闭 TUN 模式或将 `*.ynu.edu.cn` 设为直连。

## 1. 安装依赖

程序支持**首次启动自动安装依赖**，以及运行时因缺失依赖报错时自动补装（失败时自动切换国内镜像源重试，连续失败 3 次即停止并提示手动安装）。

直接运行下一步即可，如需手动安装也可执行：

```bash
pip install -r requirements.txt
```

## 2. 启动可视化控制面板（推荐）

```bash
python main.py
```

或直接双击根目录下的 `start_ui.bat`（也可运行 `python ui_server.py`）。

启动后会自动在浏览器打开 `http://127.0.0.1:18765/`，提供以下功能区与快捷操作：

- **顶部快捷按钮**：一键「立即查询电费」与一键「设置查询服务自启」（即时写入 Windows 开机自启并拉起独立后台静默进程）
- **概览与趋势**：弧形电量仪表盘、历史电量折线图（含告警阈值参考线）、最近查询记录
- **宿舍与定时**：配置一卡通账号密码与宿舍定位（支持「在线读取宿舍列表」从一卡通逐级选择校区→园区→楼栋→楼层→房间），可视化添加/删除每日定时查询时间点、告警阈值，并可查看/启停独立后台静默监测进程（关闭网页和终端窗口后仍持续按时查询）
- **邮件提醒**：一键切换常用邮箱 SMTP 预设（QQ 邮箱、网易 163/126、Gmail、Outlook、自定义），支持多收件人、冷却防重复提醒、常规查询日报，以及「发送测试邮件」实时连通诊断
- **运行日志**：按级别筛选查看 `query.log` 最新运行日志

## 3. 命令行模式

除可视化界面外，仍完整保留命令行与后台静默模式：

```bash
python main.py --cli             # 进入经典终端交互菜单
python main.py --once            # 立即查询一次并触发阈值告警（桌面 + 邮件）
python main.py --auto --silent   # 无窗口静默定时监测（Windows 开机自启使用此命令）
python main.py --ui --no-browser # 仅启动 Web 服务，不自动弹出浏览器
```

## 4. 配置文件说明

首次使用可在界面中直接填写并保存，或复制示例文件后手动修改：

```bash
copy query_config.example.json query_config.json
```

`query_config.json` 包含四个配置段：

- `account`：`name`（学号）、`password`（一卡通密码）
- `query`：宿舍关键字定位（`campusName`、`districtKeyword`、`buildingKeyword`、`floorName`、`roomName`）
- `autoQuery`：`enabled`（是否开启定时）、`times`（每日 `HH:MM` 时间点数组）、`warningThreshold`（告警阈值，单位：度）
- `email`：邮件提醒配置：

```json
"email": {
  "enabled": true,
  "smtpHost": "smtp.qq.com",
  "smtpPort": 465,
  "useSsl": true,
  "sender": "your_email@qq.com",
  "authCode": "your_smtp_auth_code",
  "recipients": ["your_email@qq.com", "roommate@163.com"],
  "notifyOnEveryQuery": false,
  "cooldownMinutes": 360
}
```

> 提示：QQ 邮箱、网易 163/126、Gmail 等需在邮箱网页设置中开启 SMTP 服务并填写**授权码 / 应用专用密码**（而非邮箱登录密码）。

## 5. 常见问题

- **访问一卡通返回 `401 拒绝访问`**：请确认已连接 **YNU 校园网**，并关闭代理软件的 TUN 模式或将 `*.ynu.edu.cn` 加入直连规则
- **登录失败（账号密码问题）**：检查 `account.name` / `account.password`
- **登录失败（验证码问题）**：程序会自动 OCR 重试，偶发连续失败可重新点击查询
- **电费查询失败（匹配项找不到）**：在「宿舍与定时」中使用「在线读取宿舍列表」重新选择房间
- **邮件发送提示认证失败**：确认 `authCode` 填的是邮箱授权码；端口 465 开启 SSL，端口 587（如 Outlook）关闭 SSL（自动走 STARTTLS）
